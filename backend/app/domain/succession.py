"""合同接续：同一房间、同一租客，新合同的起租日正好是旧合同结束日的次日。

续约与手工接续都长这个形状（见 CONTEXT.md「接续」）。这里回答「这份合同后面有没有
还在生效链路上的接续合同」——有的话，旧合同到期不是「即将到期、要跟进」，人不会走。

「未取消」按状态判断：接续合同必须仍占着或将占着房间（OCCUPYING_LEASE_STATUSES）。
取消的待生效合同会被置为 terminated，不再算接续。

押金沿接续链继承的查找在 `services/deposit_settlement.DepositIndex`（它要的是「前驱」，
且刻意包含所有状态，口径不同，不共用）。
"""
from datetime import timedelta

from sqlalchemy import exists, func
from sqlalchemy.orm import Session, aliased

from ..models.models import Lease
from .enums import OCCUPYING_LEASE_STATUSES


def has_successor_clause():
    """SQL：以 Lease 为主表的查询里，「这份合同已有接续合同」。"""
    nxt = aliased(Lease)
    return exists().where(
        nxt.id != Lease.id,
        nxt.room_id == Lease.room_id,
        nxt.tenant_id == Lease.tenant_id,
        nxt.start_date == func.adddate(Lease.end_date, 1),
        nxt.status.in_(OCCUPYING_LEASE_STATUSES),
    )


def successor_of(db: Session, lease: Lease) -> Lease | None:
    """这份合同的接续合同（仍占着或将占着房间的那一份）；没有返回 None。口径同 `has_successor_clause`。"""
    return (
        db.query(Lease)
        .filter(
            Lease.id != lease.id,
            Lease.room_id == lease.room_id,
            Lease.tenant_id == lease.tenant_id,
            Lease.start_date == lease.end_date + timedelta(days=1),
            Lease.status.in_(OCCUPYING_LEASE_STATUSES),
        )
        .first()
    )
