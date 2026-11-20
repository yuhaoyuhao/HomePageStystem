"""合同写入互斥锁：一把 MySQL 命名锁，串行化所有写合同的入口（ADR-0004 补充）。

状态推进、出账、签约、续约、取消、退租结算、合同导入、补开电费押金、水电写入、账单改额
都在这把锁里整体串行。入口是 `run_lease_write`（命名锁 + 1213 / 1205 有限次重试）；
`lease_write_lock` 是它里面的上下文管理器，状态推进直接用；`write_lock_held` 让
`locks.new_round` 确认批量路径整批串行。

本模块只依赖 `core/errors` 与 SQLAlchemy，不 import 任何 service：行锁（`locks`）、
状态机（`lease_lifecycle`）和各路由都可以依赖它，不会成环。以前这些代码住在
`lease_lifecycle` 里，`locks` 只能在函数体内延迟导入它。

---- 为什么需要这把锁（U-10）----
并发出账曾死锁 1213 → 500：出账 `SELECT lease … ORDER BY id FOR UPDATE` 与另一请求的
状态推进批量 `UPDATE lease SET status=…`（按索引扫描顺序加锁）互相等对方持有的行锁。
两条路径的加锁顺序天生不同（一个按主键、一个按状态索引），对齐不了，所以在它们外面
再套一把**应用级命名锁**（MySQL GET_LOCK），状态推进与出账整体串行：后到者等前者
提交后再进，结果是幂等的（出账 created_count=0），而不是 500。

命名锁属于**连接**而不是事务：Session 每次 commit 都会把连接还回池子，下一句可能换了
连接，锁就放不掉了。所以锁单独占一条连接，用完在 finally 里释放并归还。
同一请求里嵌套（出账路由里先强制推进状态）用 ContextVar 记「已持有」，不重复加锁——
第二条连接去抢自己第一条连接持有的锁会把自己等到超时。

G2（BUG-NEW-01）：签约 / 续约 / 取消 / 退租结算 / 合同导入 / 补开电费押金也进这把锁
（`run_lease_write`）。签约事务里 `find_overlaps` 的加锁读在 `ix_lease_tenant_id` 上拿 S 间隙锁、
`next_no` 拿 `sys_sequence` 行 X 锁、插 lease 要插入意向锁，两个互不相干的签约各持一把
等对方 → 1213 → 500。靠调整三张表 / 索引的加锁顺序来消除，要求签约、续约、导入、退租各处
永远保持同一顺序，后续改动很容易无意打破；所以写合同的入口整体串行——房东手工签约的并发量
很小，排队几十毫秒换「永不 500」。
"""
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable, TypeVar

from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from ..core.errors import AppError, BILL_GENERATE_BUSY, LEASE_WRITE_BUSY

T = TypeVar("T")

LOCK_TIMEOUT_SECONDS = 30
READ_PATH_LOCK_TIMEOUT_SECONDS = 3
# 锁外兜底重试的 MySQL 错误码：1213 死锁（被选为牺牲者）、1205 行锁等待超时。
# 合同写入口之间已由命名锁串行，剩下的是与锁外写路径（收款、手工开单等）的偶发交错
LOCK_CONFLICT_CODES = (1213, 1205)
WRITE_ATTEMPTS = 3
_lock_held: ContextVar[bool] = ContextVar("lease_write_lock_held", default=False)


class _ProcessLockGate:
    """每个进程/数据库只允许一个线程持有或等待命名锁连接。

    MySQL ``GET_LOCK`` 是连接级锁。没有这层门时，同一 worker 的并发写请求会
    各自先从连接池借一条连接，再在 MySQL 里排队，连接池很快被一群等待者占满。
    门只保护「额外的命名锁连接」，不会改变跨 worker 的 MySQL 锁语义。
    """

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._held = False

    def acquire(self, timeout: float) -> bool:
        deadline = time.monotonic() + max(timeout, 0.0)
        with self._condition:
            while self._held:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            self._held = True
            return True

    def release(self) -> None:
        with self._condition:
            if not self._held:
                return
            self._held = False
            self._condition.notify()


_process_lock_gates: dict[str, _ProcessLockGate] = {}
_process_lock_gates_guard = threading.Lock()
_lock_engines = {}


def _process_lock_gate(bind) -> _ProcessLockGate:
    """按数据库连接目标复用进程内门；不同测试库之间互不排队。"""
    url = bind.url
    key = "|".join(
        (
            str(getattr(url, "drivername", "")),
            str(getattr(url, "host", "")),
            str(getattr(url, "port", "")),
            str(getattr(url, "database", "")),
        )
    )
    with _process_lock_gates_guard:
        return _process_lock_gates.setdefault(key, _ProcessLockGate())


def _lock_engine(bind):
    """返回命名锁专用 Engine，避免等待者占满应用 Engine 的连接池。

    NullPool 每次只开一条短生命周期连接；进程门保证同一数据库同一时刻至多
    有一条命名锁连接。URL 原样复用，包含 Unix socket 等连接参数。
    """
    url = bind.url
    key = "|".join(
        (
            str(getattr(url, "drivername", "")),
            str(getattr(url, "host", "")),
            str(getattr(url, "port", "")),
            str(getattr(url, "database", "")),
            str(getattr(url, "query", "")),
        )
    )
    with _process_lock_gates_guard:
        engine = _lock_engines.get(key)
        if engine is None:
            engine = create_engine(url, poolclass=NullPool, pool_pre_ping=True)
            _lock_engines[key] = engine
        return engine


def write_lock_held() -> bool:
    """当前请求是否已在合同写锁里（`locks.new_round` 用它确认批量路径整批串行）。"""
    return _lock_held.get()


@contextmanager
def lease_write_lock(
    db: Session,
    timeout: int | None = None,
    busy_message: str = "另一项出账或合同状态更新正在进行，请稍后重试",
    busy_code: str = BILL_GENERATE_BUSY,
):
    """合同写入互斥区（出账、状态推进、签约、续约、取消、退租、合同导入）。

    等锁超时抛 409，而不是让请求挂死或 500。同一请求内嵌套直接放行（ContextVar 判重入）。
    """
    if _lock_held.get():
        yield
        return
    bind = db.get_bind()
    # 锁名是整个 MySQL 实例共享的：带上库名，多个库（各代理的测试库）互不干扰
    name = f"rental:{bind.url.database}:lease_write"[:64]
    wait = LOCK_TIMEOUT_SECONDS if timeout is None else max(timeout, 0)
    gate = _process_lock_gate(bind)
    started = time.monotonic()
    if not gate.acquire(wait):
        raise AppError(409, busy_message, busy_code)
    gate_held = True
    conn = None
    try:
        # 只有拿到进程门才借连接；把门上排队消耗的时间从 GET_LOCK 等待预算中扣掉。
        conn = _lock_engine(bind).connect()
        remaining = max(0.0, wait - (time.monotonic() - started))
        got = conn.execute(text("SELECT GET_LOCK(:n, :t)"), {"n": name, "t": remaining}).scalar()
        if got != 1:
            raise AppError(409, busy_message, busy_code)
        token = _lock_held.set(True)
        try:
            yield
        finally:
            _lock_held.reset(token)
            conn.execute(text("SELECT RELEASE_LOCK(:n)"), {"n": name})
    finally:
        try:
            if conn is not None:
                conn.close()
        finally:
            if gate_held:
                gate.release()


def is_lock_conflict(exc: OperationalError) -> bool:
    """死锁牺牲者（1213）或行锁等待超时（1205）：事务已被 InnoDB 回滚，整段重来是安全的。"""
    args = getattr(getattr(exc, "orig", None), "args", None) or (None,)
    return args[0] in LOCK_CONFLICT_CODES


def run_lease_write(
    db: Session,
    work: Callable[[], T],
    *,
    attempts: int = WRITE_ATTEMPTS,
    busy_message: str = "另一项账务或合同操作正在进行，请稍后重试",
    busy_code: str = LEASE_WRITE_BUSY,
) -> T:
    """合同写入口的统一外壳：命名锁串行化 + 1213 / 1205 有限次重试。

    `work` 是整段业务（含 commit）：在锁内提交，下一个排队者进来时看到的是已提交数据、
    不会撞上本请求未释放的行锁。任何异常先 rollback 再放锁，同理。

    重试只在**最外层**做：已在锁内（嵌套调用）时外层事务的状态由外层负责，这里直接执行。
    """
    if _lock_held.get():
        return work()
    for attempt in range(attempts):
        try:
            with lease_write_lock(db, busy_message=busy_message, busy_code=busy_code):
                try:
                    return work()
                except Exception:
                    db.rollback()
                    raise
        except OperationalError as exc:
            if attempt == attempts - 1 or not is_lock_conflict(exc):
                raise
    raise AssertionError("unreachable")  # pragma: no cover
