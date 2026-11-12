"""SQL adapters for the overdue predicates.

Pure bill/lease predicates remain in ``domain.overdue``. Query construction lives
here because it depends on ORM columns, joins, and SQL functions.
"""
from datetime import date

from sqlalchemy import func, or_

from ..domain import bill_kind, overdue as rules
from ..models.models import Bill, Lease

UNSETTLED = rules.UNSETTLED
AGING_BUCKETS = rules.AGING_BUCKETS


def sql_clause(limit: date) -> list:
    return [
        Bill.status.in_(UNSETTLED),
        Bill.type.notin_(bill_kind.REFUND_CODES),
        Bill.due_date < limit,
    ]


def _within_or_before_checkout():
    return func.substr(Bill.period, 1, 7) <= func.substr(Lease.checkout_date, 1, 7)


def after_checkout_clause() -> list:
    return [Bill.type.in_(bill_kind.BILLING_CYCLE_CODES), ~_within_or_before_checkout()]


def not_chased_clause() -> list:
    return [
        or_(
            Lease.status != "terminated",
            Lease.checkout_date.is_(None),
            Bill.period.is_(None),
            Bill.type.notin_(bill_kind.BILLING_CYCLE_CODES),
            _within_or_before_checkout(),
        )
    ]


def overdue_filter(query, limit: date):
    return query.join(Lease, Bill.lease_id == Lease.id).filter(*sql_clause(limit), *not_chased_clause())
