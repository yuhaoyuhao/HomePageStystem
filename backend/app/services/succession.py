"""Database adapters for contract succession.

The domain layer owns the vocabulary and date shape of a successor. This module
owns SQLAlchemy aliases and ORM queries so domain modules remain persistence-free.
"""
from datetime import date, timedelta

from sqlalchemy import exists, func
from sqlalchemy.orm import Session, aliased

from ..domain import occupancy
from ..domain.enums import OCCUPYING_LEASE_STATUSES
from ..domain.succession import SUCCESSOR_GAP_DAYS, predecessor_end, successor_start
from ..models.models import Lease


def has_successor_clause():
    """SQL predicate for a successor in a Lease-rooted query."""
    nxt = aliased(Lease)
    return exists().where(
        nxt.id != Lease.id,
        nxt.room_id == Lease.room_id,
        nxt.tenant_id == Lease.tenant_id,
        nxt.start_date == func.adddate(Lease.end_date, SUCCESSOR_GAP_DAYS),
        nxt.status.in_(OCCUPYING_LEASE_STATUSES),
    )


def needs_renewal_follow_up(today_: date, days: int) -> tuple:
    """SQL：还在履行、结束日落在今天起 `days` 天内、还没续约的合同（Lease-rooted 查询的过滤条件）。

    已续约（有接续合同）的人不会走，不算「即将到期」。工作台的到期提醒数、
    合同列表的「到期范围」筛选与到期时间轴都用它，三处数得上。
    """
    return (
        Lease.status.in_(["active", "expiring"]),
        Lease.end_date >= today_,
        Lease.end_date <= today_ + timedelta(days=days),
        ~has_successor_clause(),
    )


def successors_of(db: Session, leases: list[Lease]) -> dict[int, Lease]:
    """一批合同各自续约出的那份（同房同客、到期日次日起租），一条查询。

    状态不限：接续合同后来也退租了，原合同照样是「续约接续」结束的，页面照样能点过去看。
    被取消的（从没入住，occupancy.never_occupied）不算——那份续约没有成立，原合同还能再续。
    同一天起租有几份时取 id 最大的（与 deposit_settlement 找前驱同一取法）。
    与 `successor_of` 的区别：那个只认还占着房的接续，给状态推进和「该不该提醒续约」用。
    """
    wanted: dict[tuple, list[int]] = {}
    for lease in leases:
        try:
            key = (lease.room_id, lease.tenant_id, successor_start(lease.end_date))
        except OverflowError:  # 结束日是 date.max 的脏数据不可能有接续
            continue
        wanted.setdefault(key, []).append(lease.id)
    if not wanted:
        return {}
    candidates = db.query(Lease).filter(
        Lease.room_id.in_({key[0] for key in wanted}),
        Lease.tenant_id.in_({key[1] for key in wanted}),
        Lease.start_date.in_({key[2] for key in wanted}),
    ).all()
    result: dict[int, Lease] = {}
    for cand in candidates:
        if occupancy.never_occupied(cand):
            continue
        for lease_id in wanted.get((cand.room_id, cand.tenant_id, cand.start_date), []):
            if cand.id != lease_id and (lease_id not in result or cand.id > result[lease_id].id):
                result[lease_id] = cand
    return result


def predecessor_of(db: Session, lease: Lease) -> Lease | None:
    """这份合同是从哪份续约接过来的：同房同客、到期日 + 1 = 本合同起租日；几份取 id 最大的。

    日期口径只在 domain/succession（`predecessor_end`，押金索引找前驱用的也是它）。
    """
    end = predecessor_end(lease.start_date)
    if end is None:
        return None
    candidates = (
        db.query(Lease)
        .filter(
            Lease.id != lease.id,
            Lease.room_id == lease.room_id,
            Lease.tenant_id == lease.tenant_id,
            Lease.end_date == end,
        )
        .order_by(Lease.id.desc())
        .all()
    )
    # 取消合同的 checkout_date 记在起租日前一天。沿用 occupancy.never_occupied
    # 的唯一判定，避免在查询层复制「是否实际入住」规则。
    return next((candidate for candidate in candidates if not occupancy.never_occupied(candidate)), None)


def end_reason(lease: Lease, successor: Lease | None) -> str | None:
    """已退租的合同是怎么结束的（标签在 domain/enums.LEASE_END_REASON）。

    取消 = 从没入住（occupancy.never_occupied）；续约接续 = 收口在到期日、且有成立的接续合同
    （`successors_of`，接续合同后来退租了也算）；其余是真正办了退租结算。
    仍有一个已知的边：到期当天办了退租结算、接续合同还没取消时，会先显示「已续约」，
    取消接续合同后就回到「已退租」（取消的接续不算接续）。
    """
    if lease.status != "terminated":
        return None
    if occupancy.never_occupied(lease):
        return "cancelled"
    if successor is not None and lease.checkout_date == lease.end_date:
        return "renewed"
    return "checked_out"


def successor_of(db: Session, lease: Lease) -> Lease | None:
    """Return the live/pending successor for one lease, if present."""
    return (
        db.query(Lease)
        .filter(
            Lease.id != lease.id,
            Lease.room_id == lease.room_id,
            Lease.tenant_id == lease.tenant_id,
            Lease.start_date == successor_start(lease.end_date),
            Lease.status.in_(OCCUPYING_LEASE_STATUSES),
        )
        .first()
    )
