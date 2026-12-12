"""合同状态机：待生效 → 履行中 → 即将到期 → 已到期，以及随之联动的房态。

读接口都会调用 sync_lease_status（见 api/router.py 的路由级依赖），因此这里做了每日一次
的收敛：完成标记与状态更新同事务提交，其余请求直接返回，避免每次翻页都在读路径
上写库。推进日期由 clock 给出，测试可以换成 FrozenClock 而不必去数据库改数据。
"""
import logging
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, timedelta
from typing import Callable, TypeVar

from sqlalchemy import and_, create_engine, or_, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool
from sqlalchemy.orm import Session

from ..core.errors import AppError, BILL_GENERATE_BUSY, LEASE_WRITE_BUSY

from ..domain import clock as clock_module
from . import succession, payment_service
from ..domain.clock import Clock
from ..models.models import Lease, SysState
from ..utils.text import append_remark
from .overstay import reprice_expiry_month
from .locks import lock_rooms
from .occupancy import sync_rooms
from .settings import reminder_days

logger = logging.getLogger(__name__)

# 状态最近一次推进的日期。存在 sys_state 而不是 sys_config：
# 它是系统内部状态，不是房东能改的业务参数。
SYNC_KEY = "last_lease_sync"

T = TypeVar("T")

# ---- 合同写入互斥锁（U-10）----
# 并发出账曾死锁 1213 → 500：出账 `SELECT lease … ORDER BY id FOR UPDATE` 与另一请求的
# 状态推进批量 `UPDATE lease SET status=…`（按索引扫描顺序加锁）互相等对方持有的行锁。
# 两条路径的加锁顺序天生不同（一个按主键、一个按状态索引），对齐不了，所以在它们外面
# 再套一把**应用级命名锁**（MySQL GET_LOCK），状态推进与出账整体串行：后到者等前者
# 提交后再进，结果是幂等的（出账 created_count=0），而不是 500。
#
# 命名锁属于**连接**而不是事务：Session 每次 commit 都会把连接还回池子，下一句可能换了
# 连接，锁就放不掉了。所以锁单独占一条连接，用完在 finally 里释放并归还。
# 同一请求里嵌套（出账路由里先强制推进状态）用 ContextVar 记「已持有」，不重复加锁——
# 第二条连接去抢自己第一条连接持有的锁会把自己等到超时。
#
# G2（BUG-NEW-01）：签约 / 续约 / 取消 / 退租结算 / 合同导入 / 补开电费押金也进这把锁
# （`run_lease_write`）。签约事务里 `find_overlaps` 的加锁读在 `ix_lease_tenant_id` 上拿 S 间隙锁、
# `next_no` 拿 `sys_sequence` 行 X 锁、插 lease 要插入意向锁，两个互不相干的签约各持一把
# 等对方 → 1213 → 500。靠调整三张表 / 索引的加锁顺序来消除，要求签约、续约、导入、退租各处
# 永远保持同一顺序，后续改动很容易无意打破；所以写合同的入口整体串行——房东手工签约的并发量
# 很小，排队几十毫秒换「永不 500」。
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


def _advance(db: Session, today_: date, expiring_days: int) -> None:
    expiring_limit = today_ + timedelta(days=expiring_days)

    touched: set[int] = set()
    # 到期重算会改账单，最后还要同步房态；先锁房间，避免与水电的 Room → Lease → Bill 互等。
    room_ids = (
        db.query(Lease.room_id)
        .filter(or_(
            and_(Lease.status == "pending", Lease.start_date <= today_),
            and_(Lease.status.in_(("active", "expiring")), Lease.end_date < today_),
        ))
        .distinct().order_by(Lease.room_id)
    )
    lock_rooms(db, [room_id for (room_id,) in room_ids])

    # 1. 待生效 → 履行中
    starting = db.query(Lease).filter(Lease.status == "pending", Lease.start_date <= today_).all()
    for lease in starting:
        lease.status = "active"
        touched.add(lease.room_id)
    # 会话 autoflush=False：不刷出去的话，下面第 2 步的查询和第 3 步的批量 UPDATE 都看不到
    # 刚激活的合同，当天起租又临近到期的要晚一天才进「即将到期」（A-11）
    db.flush()

    # 2. 自然到期：有「次日接续」的续约合同就收口为 terminated（checkout=原结束日），
    #    否则落 expired（到期待退租）。房间不自动释放：合同到期不等于人已搬走，
    #    必须走退租结算（抄表、押金、按日折算）才释放，否则会出现「房间空置但仍有人住」的错账。
    expiring_now = db.query(Lease).filter(
        Lease.status.in_(["active", "expiring"]), Lease.end_date < today_
    ).all()
    for lease in expiring_now:
        # 接续合同的口径只在 domain/succession（A-09：这里以前手写一份，状态集合少了 expired）
        successor = succession.successor_of(db, lease)
        if successor is not None:
            lease.status = "terminated"
            lease.checkout_date = lease.end_date
            lease.remark = append_remark(lease.remark, f"已由 {successor.lease_no} 续约接续")
            payment_service.mark_renewal_cash(db, lease.id)
        else:
            lease.status = "expired"
            # 人还住着：到期月剩下的天数是超期占用，按住到月底重算月初就出好的到期月租金单（A-01）
            reprice_expiry_month(db, lease)
        touched.add(lease.room_id)
    db.flush()

    # 3. 履行中 → 即将到期（提前 N 天，N 取系统参数）
    db.query(Lease).filter(
        Lease.status == "active", Lease.end_date <= expiring_limit, Lease.end_date >= today_
    ).update({"status": "expiring"}, synchronize_session=False)

    # 4. 提前提醒天数被调小的情况：把已不在窗口内的 expiring 退回 active
    db.query(Lease).filter(
        Lease.status == "expiring", Lease.end_date > expiring_limit
    ).update({"status": "active"}, synchronize_session=False)

    # 房态由合同派生，统一在这里对齐一次（此前是就地改 Room.status，漏了分支就长期错）
    sync_rooms(db, touched)


def advance_lease_status(db: Session, today_: date, expiring_days: int | None = None, lock_timeout: int | None = None) -> None:
    """无条件推进一次。给定日期即可，不读取任何全局时间——可以直接单测。

    在合同写入互斥锁内执行（见 `lease_write_lock`），与出账不交叉加锁。
    """
    with lease_write_lock(db, timeout=lock_timeout):
        _advance(db, today_, expiring_days if expiring_days is not None else reminder_days(db))
        db.commit()


def sync_lease_status(db: Session, clock: Clock | None = None, force: bool = False, *, commit: bool = True) -> None:
    """按 clock 给出的日期推进；每天只真正执行一次。写操作用 force=True 强制先推进。"""
    clock = clock or clock_module.current()
    today_ = clock.today()
    stamp = today_.isoformat()
    if not commit and not write_lock_held():
        raise ValueError("延迟提交状态推进时必须持有合同写锁")

    if not force:
        row = db.get(SysState, SYNC_KEY)
        if row is not None and row.value == stamp:
            return

    try:
        # 读路径只短等一会儿锁，拿不到就让路（见下）；写操作照常等满 LOCK_TIMEOUT_SECONDS
        with lease_write_lock(db, timeout=None if force else READ_PATH_LOCK_TIMEOUT_SECONDS):
            row = db.get(SysState, SYNC_KEY, populate_existing=True)
            if not force and row is not None and row.value == stamp:
                return
            _advance(db, today_, reminder_days(db))
            if row is None:
                db.add(SysState(key=SYNC_KEY, value=stamp))
            else:
                row.value = stamp
            if commit:
                db.commit()
    except Exception as exc:
        db.rollback()
        if force:
            db.query(SysState).filter(SysState.key == SYNC_KEY).update({SysState.value: ""}, synchronize_session=False)
            db.commit()
        if not force and isinstance(exc, AppError) and exc.error == BILL_GENERATE_BUSY:
            # 读路径顺带推进：写入锁被长任务（导入、整批出账）占着时跳过这次，下一个请求再推进。
            # 以前直接把 409「出账进行中」抛给打开房态看板的人（A-16）。写操作走 force=True，仍然报 409
            logger.warning("合同状态推进让路：写入锁正忙，本次跳过（%s）", stamp)
            return
        raise
