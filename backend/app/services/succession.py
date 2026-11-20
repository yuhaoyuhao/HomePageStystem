"""Database adapters for contract succession.

The domain layer owns the vocabulary and date shape of a successor. This module
owns SQLAlchemy aliases and ORM queries so domain modules remain persistence-free.
"""
from datetime import date, timedelta

from sqlalchemy import exists, func
from sqlalchemy.orm import Session, aliased

from ..domain.enums import OCCUPYING_LEASE_STATUSES
from ..domain.succession import SUCCESSOR_GAP_DAYS, successor_start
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
