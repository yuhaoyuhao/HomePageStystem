"""Pure overdue predicates and bucket definitions.

SQLAlchemy query adapters live in ``services.overdue``. This module only answers
business questions about already-loaded bill and lease-shaped objects.
"""
from datetime import date, timedelta
from . import bill_kind

UNSETTLED = ("unpaid", "partial")


def cutoff(today: date, grace_days: int = 0) -> date:
    """逾期分界日：应缴日早于它才算逾期。"""
    return today - timedelta(days=max(grace_days, 0))


def is_chased(bill, lease=None) -> bool:
    """这张单还追不追缴。纯 Python 形态，SQL 补集见 services.overdue。"""
    lease = lease if lease is not None else getattr(bill, "lease", None)
    if lease is None or lease.status != "terminated" or lease.checkout_date is None:
        return True
    if bill.period is None or bill.type not in bill_kind.BILLING_CYCLE_CODES:
        return True
    return str(bill.period)[:7] <= lease.checkout_date.strftime("%Y-%m")


def is_overdue(bill, limit: date, lease=None) -> bool:
    """单张账单的逾期判定，与 services.overdue.overdue_filter 等价。"""
    return (
        bill.status in UNSETTLED
        and not bill_kind.is_refund(bill.type)
        and bill.due_date < limit
        and is_chased(bill, lease)
    )


def days_overdue(bill, today: date, grace_days: int = 0) -> int:
    """逾期天数。宽限期只在这里参与一次计算。"""
    return (today - bill.due_date).days - max(grace_days, 0)


AGING_BUCKETS: tuple[tuple[str, int, int], ...] = (
    ("1-30天", 1, 30),
    ("31-60天", 31, 60),
    ("61-90天", 61, 90),
    ("90天以上", 91, 10**9),
)


def aging(bills, today: date, grace_days: int = 0) -> list[dict]:
    """账单按账龄分桶：[{label, min, max, count, amount}]。"""
    buckets = [{"label": label, "min": lo, "max": hi, "count": 0, "amount": 0.0} for label, lo, hi in AGING_BUCKETS]
    for bill in bills:
        days = days_overdue(bill, today, grace_days)
        if days <= 0:
            continue
        remaining = float(bill.amount_due - bill.amount_received)
        for bucket in buckets:
            if bucket["min"] <= days <= bucket["max"]:
                bucket["count"] += 1
                bucket["amount"] = round(bucket["amount"] + remaining, 2)
                break
    return buckets
