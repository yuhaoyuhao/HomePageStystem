"""SQL adapters for the overdue predicates.

Pure bill/lease predicates remain in ``domain.overdue``. Query construction lives
here because it depends on ORM columns, joins, and SQL functions.
"""
from datetime import date, timedelta
from decimal import Decimal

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


def outstanding_by_room(db, today_: date, grace_days: int = 0) -> dict[int, dict]:
    """各房间「到本月底该交而没交」的钱：{房间: {amount, overdue, max_days}}。

    就是把逾期判定的分界日挪到下月 1 日——本月还没到缴费日的单也算「没收齐」，
    其余条件（未结清、不是退款单、退租后不再追缴）与逾期同一份。
    overdue / max_days 仍按真实分界日（宽限期后）算，是这笔钱里已经逾期的部分。
    """
    month_end = (today_.replace(day=1) + timedelta(days=32)).replace(day=1)
    limit = rules.cutoff(today_, grace_days)
    result: dict[int, dict] = {}
    for bill in overdue_filter(db.query(Bill), month_end).all():
        entry = result.setdefault(bill.room_id, {"amount": Decimal("0"), "overdue": 0, "max_days": 0})
        entry["amount"] += bill.amount_due - bill.amount_received
        if bill.due_date < limit:
            entry["overdue"] += 1
            entry["max_days"] = max(entry["max_days"], rules.days_overdue(bill, today_, grace_days))
    return result
