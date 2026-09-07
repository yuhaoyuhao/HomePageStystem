"""逾期判定：一条谓词，两种求值形态。

改造前这个谓词在 5 个地方各写一遍（bills.py 两处、dashboard.py 两处、bill_service.py 一处）。
三个条件——未结清、不是退款单、已过应缴日加宽限——目前碰巧都写全了，没有任何机制保证
下一处也写全。原来的 overdue_before() 只抽走了其中最简单的一条（日期），是 shallow 的。

两个 adapter 都是真实需要的：单张账单在 Python 里判，列表与统计必须下推到 SQL。
"""
from datetime import date, timedelta

from ..models.models import Bill

UNSETTLED = ("unpaid", "partial")


def cutoff(today: date, grace_days: int = 0) -> date:
    """逾期分界日：应缴日早于它才算逾期。"""
    return today - timedelta(days=max(grace_days, 0))


def is_overdue(bill: Bill, limit: date) -> bool:
    """Python 侧求值（单张账单）。"""
    return (
        bill.status in UNSETTLED
        and bill.type != "deposit_refund"  # 退款单是房东欠租客，不存在「逾期」
        and bill.due_date < limit
    )


def sql_clause(limit: date) -> list:
    """SQL 侧求值（列表筛选、聚合统计）。展开进 .filter(*clause) 使用。"""
    return [
        Bill.status.in_(UNSETTLED),
        Bill.type != "deposit_refund",
        Bill.due_date < limit,
    ]


def days_overdue(bill: Bill, today: date, grace_days: int = 0) -> int:
    """逾期天数。宽限期只在这里参与一次计算，不再在调用点重复扣减。"""
    return (today - bill.due_date).days - max(grace_days, 0)
