"""Database adapters for contract succession.

The domain layer owns the vocabulary and date shape of a successor. This module
owns SQLAlchemy aliases and ORM queries so domain modules remain persistence-free.
"""
from sqlalchemy import exists, func
from sqlalchemy.orm import Session, aliased

from ..domain.enums import OCCUPYING_LEASE_STATUSES
from ..domain.succession import SUCCESSOR_GAP_DAYS, successor_start
from ..models.models import Lease
from . import locks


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


def successor_of(db: Session, lease: Lease, *, lock: bool = False) -> Lease | None:
    """Return the live/pending successor for one lease, if present."""
    query = db.query(Lease).filter(
        Lease.id != lease.id,
        Lease.room_id == lease.room_id,
        Lease.tenant_id == lease.tenant_id,
        Lease.start_date == successor_start(lease.end_date),
        Lease.status.in_(OCCUPYING_LEASE_STATUSES),
    )
    if lock:
        # 写入检查要看到等待合同写入锁期间已提交的接续合同。
        query = locks.for_update(db, query, locks.LEASE, read=True).populate_existing()
    return query.first()
