"""行锁：锁什么、按什么顺序锁。一条规则，一个所有者（ADR-0008、ADR-0004 补充）。

同一个事务里要锁多张表时，顺序固定为

    房间（Room） → 租客（Tenant） → 合同（Lease） → 账单（Bill）

同一张表内按 id 升序。两个写路径按同一顺序取锁，才不会互相等对方手里的锁（死锁）。
以前取锁的入口散在 `meter_chain`（房间）、`lease_creation`（签约的房 + 客）、
`deposit_settlement`（结算账单）、`payment_service`（单张账单）和若干路由里的裸
`with_for_update()`，顺序只写在各自的注释里。现在入口都在这里，顺序也只在这里。

合同写入另有一把应用级命名锁（`lease_lifecycle.run_lease_write`），它串行化「状态推进 /
出账 / 签约 / 退租」这几条批量路径；本模块管的是它里面（以及它之外）的行锁顺序。

**锁序自检**：设了环境变量 `LOCK_ORDER_STRICT=1`（测试默认开启，见 tests/conftest.py）时，
同一事务里先锁了后面的层级再回头锁前面的层级会抛 `LockOrderError`。层级按根事务计，
savepoint 不重置。业务代码不直接写 `with_for_update()`：固定形态的锁用下面的 `lock_*`，
其余查询经 `for_update()` 加锁（tests/test_lock_order.py 扫描源码守这条）。

本模块只 import 模型与错误码，不 import 任何 service，所有 service 都可以依赖它。
"""
import os
from typing import Iterable

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session, selectinload

from ..core.errors import AppError, BILL_NOT_FOUND
from ..models.models import Bill, Lease, Room, SysUser, Tenant

ROOM, TENANT, LEASE, BILL = 10, 20, 30, 40
_LEVEL_NAMES = {ROOM: "房间", TENANT: "租客", LEASE: "合同", BILL: "账单"}
_INFO_KEY = "lock_order_level"
_HELD_KEY = "lock_order_held"


class LockOrderError(RuntimeError):
    """同一事务里违反「房间 → 租客 → 合同 → 账单」的取锁顺序（只在 LOCK_ORDER_STRICT 下抛）。"""


def _strict() -> bool:
    return os.environ.get("LOCK_ORDER_STRICT") == "1"


def _begin(db: Session) -> None:
    """层级挂在根事务上，根事务结束时清零；还没开事务就先开（取锁的查询本来也会开）。

    savepoint 不单独计：回滚到 savepoint 不释放 InnoDB 行锁，锁一直持有到根事务结束。
    """
    if db.get_transaction() is None:
        db.connection()


def _covered_by_held_rooms(db: Session, level: int, ids: Iterable[int] | None, held: set) -> bool:
    """倒退锁的合同全部属于本事务已持有的房间：不算倒退。

    同房的写入都要先拿房间锁，房间锁下再锁这间房的合同 / 账单不会与别人交叉等待
    （抄表联动的下一段：同房另一份合同的 合同 → 账单）。只认合同；锁新房间、锁租客没有这层保护。
    """
    if level != LEASE or not ids:
        return False
    room_ids = {rid for (rid,) in db.query(Lease.room_id).filter(Lease.id.in_(list(ids)))}
    return bool(room_ids) and all((ROOM, rid) in held for rid in room_ids)


def note(db: Session, level: int, ids: Iterable[int] | None = None) -> None:
    """登记本事务已经锁到 `level` 这一层；倒退时（严格模式下）抛 `LockOrderError`。

    `ids` 是这次要锁的行：

    - 全部是本事务已经持有的行时不算倒退（再锁一次不会产生新的等待，如抄表页先按
      房间 → 合同 锁好，再进水费模块又锁同一对）
    - 合同倒退但全部属于已持有的房间时不算倒退（见 `_covered_by_held_rooms`）
    """
    _begin(db)
    held = db.info.setdefault(_HELD_KEY, set())
    keys = {(level, int(i)) for i in ids} if ids is not None else None
    if keys and keys <= held:
        return
    current = db.info.get(_INFO_KEY, 0)
    if level < current and _strict() and not _covered_by_held_rooms(db, level, ids, held):
        raise LockOrderError(
            f"锁序倒退：已锁{_LEVEL_NAMES[current]}后又锁{_LEVEL_NAMES[level]}"
            "（应为 房间 → 租客 → 合同 → 账单）"
        )
    if keys:
        held |= keys
    db.info[_INFO_KEY] = max(current, level)


def new_round(db: Session) -> None:
    """批量路径（抄表 / 水费批量录入、Excel 合同导入）在同一事务里处理下一条之前调用：锁序从头计。

    **只有**整批都在合同写锁（`lease_lifecycle.run_lease_write`）里的路径可以用——那把命名锁
    让整批与其他签约 / 出账串行，条与条之间按不同顺序取锁也不会与别人交叉等待。
    严格模式下没持有命名锁就调用会抛 `LockOrderError`。
    """
    from .lease_lifecycle import write_lock_held  # lease_lifecycle 依赖本模块，这里延迟导入

    if _strict() and not write_lock_held():
        raise LockOrderError("new_round 只能在合同写锁（run_lease_write）里调用")
    _begin(db)
    db.info[_INFO_KEY] = 0


def for_update(db: Session, query, level: int, ids: Iterable[int] | None = None, *, read: bool = False, of=None):
    """给查询加行锁（`read=True` 为共享锁）并登记层级。本模块之外取 房间 / 租客 / 合同 / 账单
    行锁的唯一入口；查询自己的排序、刷新等选项保持不变。`ids` 已知时传入，见 `note`。"""
    note(db, level, ids)
    return query.with_for_update(read=read, of=of)


@event.listens_for(Session, "after_transaction_end")
def _reset_level(session: Session, transaction) -> None:
    if transaction.parent is None:
        session.info.pop(_INFO_KEY, None)
        session.info.pop(_HELD_KEY, None)


def lock_user(db: Session, user_id: int) -> SysUser | None:
    return db.query(SysUser).filter(SysUser.id == user_id).with_for_update().populate_existing().first()


def lock_admins_and_user(db: Session, user_id: int) -> tuple[SysUser | None, list[SysUser]]:
    users = (
        db.query(SysUser)
        .filter((SysUser.id == user_id) | ((SysUser.role == "admin") & (SysUser.status == 1)))
        .order_by(SysUser.id)
        .with_for_update()
        .populate_existing()
        .all()
    )
    return next((user for user in users if user.id == user_id), None), users


# ---------------------------------------------------------------- 房间
def lock_rooms(db: Session, room_ids: Iterable[int], *, with_courtyard: bool = False) -> list[Room]:
    """按房间 id 排序一次性加行锁并刷新对象。

    电表链跨月份、合同段，改一条读数还会级联下一条；只锁当前记录不够。
    批量出账 / 状态推进应一次锁住涉及的全部房间，避免逐间 `SELECT FOR UPDATE`
    造成 N+1；排序后取锁也让多个批量写入遵循同一顺序。
    """
    ids = sorted({int(room_id) for room_id in room_ids})
    if not ids:
        return []
    note(db, ROOM, ids)
    query = db.query(Room)
    if with_courtyard:
        # 抄表用院落默认价。另发一条普通查询，避免 JOIN FOR UPDATE 也锁住院落。
        query = query.options(selectinload(Room.courtyard))
    return (
        query.filter(Room.id.in_(ids))
        .order_by(Room.id)
        .with_for_update()
        .populate_existing()
        .all()
    )


def lock_room(db: Session, room_id: int) -> Room | None:
    """锁定并刷新一个房间；单房写入口复用批量锁实现。"""
    rooms = lock_rooms(db, [room_id])
    return rooms[0] if rooms else None


# ---------------------------------------------------------------- 租客
def lock_for_signing(db: Session, room_id: int, tenant_id: int) -> tuple[Room | None, Tenant | None]:
    """行锁串行化同房 / 同客的并发签约：把 check-then-insert 变成临界区，杜绝并发双订。

    先房后客；页面签约、续约与批量导入都调这里。
    """
    room = lock_room(db, room_id)
    note(db, TENANT, [tenant_id])
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).with_for_update().populate_existing().first()
    return room, tenant


# ---------------------------------------------------------------- 合同
def lock_leases(db: Session, lease_ids: Iterable[int]) -> list[Lease]:
    """按 id 升序锁一批合同并刷新（FOR UPDATE 是当前读；populate_existing 覆盖会话里的旧快照）。"""
    ids = sorted({int(lease_id) for lease_id in lease_ids})
    if not ids:
        return []
    note(db, LEASE, ids)
    return (
        db.query(Lease)
        .filter(Lease.id.in_(ids))
        .order_by(Lease.id)
        .with_for_update()
        .populate_existing()
        .all()
    )


def lock_lease(db: Session, lease_id: int) -> Lease | None:
    """锁一份合同并刷新；不存在返回 None。只锁合同，不锁房间（调用方已锁或不需要）。"""
    leases = lock_leases(db, [lease_id])
    return leases[0] if leases else None


def lock_lease_room(db: Session, lease_id: int) -> Lease | None:
    """按 房间 → 合同 的顺序加锁并刷新合同。"""
    lease = db.query(Lease).filter(Lease.id == lease_id).populate_existing().first()
    if lease is None:
        return None
    if lock_room(db, lease.room_id) is None:
        return None
    return lock_lease(db, lease_id)


# ---------------------------------------------------------------- 账单
def lock_lease_bills(db: Session, lease_ids: Iterable[int]) -> list[Bill]:
    """锁这些合同名下的全部账单（按账单 id 升序）并刷新。退租结算在计算前用它锁整条续约链。"""
    ids = sorted({int(lease_id) for lease_id in lease_ids})
    if not ids:
        return []
    note(db, BILL)
    return (
        db.query(Bill)
        .filter(Bill.lease_id.in_(ids))
        .order_by(Bill.id)
        .with_for_update()
        .populate_existing()
        .all()
    )


def lock_bill(db: Session, bill_id: int) -> Bill:
    """取账单并加行锁：并发收退款时先到先得，避免两笔同时通过「不超过剩余应缴」的校验。

    改额、作废这些「要求还没收过钱」的写操作也用这一把锁（api/v1/bills.py），
    锁内看到的 amount_received 才是判断依据——否则可能作废一张刚收到钱的账单。

    若调用方已经在会话里准备了账单字段，先定向 flush 该 Bill 再刷新；调用方应只在锁前
    准备 amount_due/detail，amount_received/status 由拿锁后的资金服务推进。
    """
    # 长会话可能在另一请求提交收款前已经读过账单，需用 ``populate_existing`` 刷新。
    # 若调用方已准备 amount_due/detail，先只 flush 这个已加载对象：这样合法修改先落库并
    # 取得行锁，随后刷新能拿到最新 amount_received/status，也不会把本地修改覆盖掉。
    identity = db.identity_map.get((Bill, (bill_id,), None))
    if identity is not None and inspect(identity).modified:
        # 所有现有调用方都在拿锁后改 amount_received/status；锁前 dirty 只允许调用方
        # 准备自身账单字段（尤其 amount_due/detail），因此 flush 不会覆盖并发收款。
        db.flush([identity])

    note(db, BILL, [bill_id])
    with db.no_autoflush:
        bill = (
            db.query(Bill)
            .filter(Bill.id == bill_id)
            .with_for_update()
            .populate_existing()
            .first()
        )
    if bill is None:
        raise AppError(404, "账单不存在", BILL_NOT_FOUND)
    return bill
