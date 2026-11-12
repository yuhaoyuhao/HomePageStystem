"""把房间状态与合同对齐。所有改动合同的流程改完后调它一次，不再各自推导房态。"""
from collections.abc import Iterable

from sqlalchemy import and_
from sqlalchemy.orm import Session

from ..domain.enums import OCCUPYING_LEASE_STATUSES
from ..domain.occupancy import MANUAL_STATUSES, derive, pick_current
from ..models.models import Lease, Room


def checked_out_clause(lease_model):
    """数据库侧的 `domain.occupancy.checked_out`。"""
    return and_(lease_model.checkout_date.isnot(None), lease_model.checkout_date >= lease_model.start_date)


def current_leases(db: Session, by: str, ids: Iterable[int], *options) -> dict[int, Lease]:
    """{房间 id 或租客 id: 当前合同}（by = "room_id" / "tenant_id"），挑法见 `domain.occupancy.pick_current`。

    options 是 joinedload 之类的加载选项，调用方按需传。
    """
    keys = {key for key in ids if key}
    if not keys:
        return {}
    column = getattr(Lease, by)
    rows = db.query(Lease).options(*options).filter(column.in_(keys), Lease.status.in_(OCCUPYING_LEASE_STATUSES)).all()
    grouped: dict[int, list[Lease]] = {}
    for lease in rows:
        grouped.setdefault(getattr(lease, by), []).append(lease)
    return {key: pick_current(group) for key, group in grouped.items()}


def sync_rooms(db: Session, room_ids: Iterable[int]) -> None:
    """按合同重算这些房间的占用状态。

    维修中 / 停用是人工意图，这里不覆盖——房东手工标记的维修不该因为签了合同就消失。
    调用前不需要自己 flush：本函数会把当前事务里刚改的合同状态刷进去再查。
    """
    ids = {r for r in room_ids if r}
    if not ids:
        return
    db.flush()  # 让本次事务里刚写的合同状态对下面的查询可见

    rows = db.query(Lease.room_id, Lease.status).filter(Lease.room_id.in_(ids)).all()
    by_room: dict[int, list[str]] = {}
    for room_id, status in rows:
        by_room.setdefault(room_id, []).append(status)

    for room in db.query(Room).filter(Room.id.in_(ids)).all():
        if room.status in MANUAL_STATUSES:
            continue
        wanted = derive(by_room.get(room.id, []))
        if room.status != wanted:
            room.status = wanted
