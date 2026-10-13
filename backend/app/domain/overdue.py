"""逾期判定：一条谓词，两种求值形态。

两个 adapter 都是真实需要的：单张账单在 Python 里判（`is_overdue`），列表与统计必须
下推到 SQL（`overdue_filter`）。

改造前这个谓词在 5 个地方各写一遍（bills.py、dashboard.py、bill_service.py…）。抽出来
之后又长出第二个坑：「已退租合同不再追缴」这一段需要 join Lease，而 join 的要求只写在
那段 clause 自己的 docstring 里，四个调用点各抄一遍 `.join(Lease, …)`，漏掉不报错、
只静默少算。所以 join 收进了 `overdue_filter()`，由它保证。

`days_overdue` 是逾期天数的唯一算法。曾经工作台的逾期天数在列表里算一套、在账龄分桶里
算另一套（前者漏减宽限天数），同一个响应里同一张单显示两个数。
"""
from datetime import date, timedelta

from sqlalchemy import func, or_

from ..models.models import Bill, Lease
from . import bill_kind

UNSETTLED = ("unpaid", "partial")


def cutoff(today: date, grace_days: int = 0) -> date:
    """逾期分界日：应缴日早于它才算逾期。"""
    return today - timedelta(days=max(grace_days, 0))


def is_chased(bill: Bill, lease: Lease | None = None) -> bool:
    """Python 侧：这张单还追不追缴——`not_chased_clause` 的 Python 形态，两者同一条规则。

    只有「出账生成的周期单（租金）」在合同退租账期之后才不追缴；
    手工开的赔偿、其他费用等照常追缴（见 `bill_kind.BILLING_CYCLE_CODES`）。
    lease 不传就取 `bill.lease`（ORM 关系），调用方已经 joinedload 过就不会多查。
    """
    lease = lease if lease is not None else getattr(bill, "lease", None)
    if lease is None or lease.status != "terminated" or lease.checkout_date is None:
        return True
    if bill.period is None or bill.type not in bill_kind.BILLING_CYCLE_CODES:
        return True
    return str(bill.period)[:7] <= lease.checkout_date.strftime("%Y-%m")


def is_overdue(bill: Bill, limit: date, lease: Lease | None = None) -> bool:
    """Python 侧求值（单张账单），与 `overdue_filter` 是同一个谓词。

    以前这里只有第一段（未结清、非退款、过期），缺了「已退租不再追缴」：退租后保留的
    未来账期预收单在列表/详情/导出里显示「逾期」，逾期 Tab、计数与工作台却不算它。
    """
    return (
        bill.status in UNSETTLED
        and not bill_kind.is_refund(bill.type)  # 退款单是房东欠租客，不存在「逾期」
        and bill.due_date < limit
        and is_chased(bill, lease)
    )


def sql_clause(limit: date) -> list:
    """SQL 侧求值的第一段：未结清、非退款单、已过应缴日加宽限。

    只这一段**不需要** join Lease。要连「已退租合同不再追缴」一起用，请走
    `overdue_filter()`——它自带所需的 join。
    """
    return [
        Bill.status.in_(UNSETTLED),
        Bill.type.notin_(bill_kind.REFUND_CODES),
        Bill.due_date < limit,
    ]


def _within_or_before_checkout():
    """账单账期不在合同退租账期之后。

    只比年月（`substr(...,1,7)`）而不是日期：退租当期（哪怕退租日是 15 号）仍算可追缴，
    当期按天折算后的欠额要交给押金结算，不该被排除掉。
    """
    return func.substr(Bill.period, 1, 7) <= func.substr(Lease.checkout_date, 1, 7)


def after_checkout_clause() -> list:
    """「出账周期单且账期在合同退租账期之后」——`not_chased_clause` 里那段的**补集**。

    自检第 7 项（已退租合同不该再有未收的周期单）用的就是这一段。两边共用同一个定义，
    免得「可追缴」与「已退租残留」在某次改动后不再是严格的互补。
    """
    return [Bill.type.in_(bill_kind.BILLING_CYCLE_CODES), ~_within_or_before_checkout()]


def not_chased_clause() -> list:
    """SQL 侧求值的第二段：已退租合同退租账期之后的**出账周期单**不再追缴。**需先 join Lease**。

    预收了一部分又退租的单会保留在库里等人处理（退租不自动退预收款，只提示），
    账本身是对的——把它算进逾期金额或欠款合计，等于向一笔不存在的债务追缴。
    无账期的手工单不排除：宁可算进来，也不能让欠款漏出押金。
    退租后补开的赔偿/其他等手工单（应缴日落在下个账期）照常追缴：那是真实债务，
    以前被这条规则一并排除，结果既不进逾期、自检又把它报成「退租残留」。
    Python 形态见 `is_chased`。
    """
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
    """把「逾期且仍可追缴」的口径一次性套到以 Bill 为主表的查询上。

    **join 在这里，不在调用方。** 以前是两段 clause 加一句手写的
    `.join(Lease, Bill.lease_id == Lease.id)`，四个调用点各抄一遍；漏掉 join 不会报错，
    只会静默少算（`Lease` 列退化成 NULL，`not_chased_clause` 恒真，什么都不排除）。

    用法：`db.query(Bill).options(...).pipe(overdue.overdue_filter, limit)` 或直接
    `overdue.overdue_filter(db.query(Bill), limit).order_by(...)`。
    """
    return query.join(Lease, Bill.lease_id == Lease.id).filter(*sql_clause(limit), *not_chased_clause())


def days_overdue(bill: Bill, today: date, grace_days: int = 0) -> int:
    """逾期天数。宽限期只在这里参与一次计算，不再在调用点重复扣减。"""
    return (today - bill.due_date).days - max(grace_days, 0)


# 账龄分桶（工作台）：(标签, 最小逾期天数, 最大逾期天数)，闭区间
AGING_BUCKETS: tuple[tuple[str, int, int], ...] = (
    ("1-30天", 1, 30),
    ("31-60天", 31, 60),
    ("61-90天", 61, 90),
    ("90天以上", 91, 10**9),
)


def aging(bills, today: date, grace_days: int = 0) -> list[dict]:
    """逾期账单按账龄分桶：[{label, min, max, count, amount}]。逾期天数走 `days_overdue`。"""
    buckets = [{"label": label, "min": lo, "max": hi, "count": 0, "amount": 0.0} for label, lo, hi in AGING_BUCKETS]
    for b in bills:
        days = days_overdue(b, today, grace_days)
        if days <= 0:
            continue
        remaining = float(b.amount_due - b.amount_received)
        for bucket in buckets:
            if bucket["min"] <= days <= bucket["max"]:
                bucket["count"] += 1
                bucket["amount"] = round(bucket["amount"] + remaining, 2)
                break
    return buckets
