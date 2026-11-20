"""住户明白账：房间详情展示的「这户本期应交 / 已交 / 还差多少、押金收了多少」。

这是读模型，不是规则：每一项都取自所有者——

- 哪些单计入、实收怎么封顶：`income.income_bill_clause` / `income.capped_received`
- 续约链前驱与它们的欠费范围：`deposit_settlement.settlement_chain` / `settlement_bill_scope`
- 实收押金：`deposit_settlement.breakdown`

它以前住在 `services/income` 里，`income` 因此要 import `deposit_settlement`，而押金结算
经 `payment_service` 记流水、`payment_service` 又要 `income` 的分桶，三个模块成环。
"""
from decimal import Decimal

from sqlalchemy.orm import Session

from ..domain.charges import q2
from ..models.models import Bill, Lease
from . import deposit_settlement
from .income import capped_received, income_bill_clause


def lease_account(db: Session, lease_id: int, period: str, *, bill_scope: tuple = ()) -> dict:
    """一份合同的经营账单汇总，按单封顶实收并按单计算未收。

    房间详情只拿最近 30 条账单展示，不能从那份截断列表推导当前租客还差多少。
    这里集中复用账期收入口径：押金/退款排除，作废单排除，每张单的实收最多计到该单
    应收，多张单一张有多缴也不会掩盖另一张的欠费。`bill_scope` 只用于调用方已经由
    领域服务确定合同边界（例如续约前驱的 `deposit_settlement.arrears_clause`）时
    复用同一套按单口径，不在这里重推接续规则。
    """
    # 直接复用账期口径的 SQL 表达式。这样同一张单的多缴只会在该单封顶后被排除，
    # 不会由路由或另一个 Python 汇总函数再实现一套「实收」规则。
    rows = db.query(Bill.period, Bill.amount_due, capped_received()).filter(
        Bill.lease_id == lease_id, *income_bill_clause(), *bill_scope
    ).all()
    zero = Decimal("0")
    period_due = period_received = period_remaining = remaining_total = zero
    period_has_bill = False
    outstanding_bill_count = 0
    for bill_period, amount_due, capped in rows:
        due = q2(amount_due or 0)
        received = q2(capped or 0)
        remaining = q2(max(due - received, zero))
        remaining_total = q2(remaining_total + remaining)
        if remaining > zero:
            outstanding_bill_count += 1
        if bill_period == period:
            period_has_bill = True
            period_due = q2(period_due + due)
            period_received = q2(period_received + received)
            period_remaining = q2(period_remaining + remaining)
    return {
        "period": period,
        "period_has_bill": period_has_bill,
        "period_due": float(period_due),
        "period_received": float(period_received),
        "period_remaining": float(period_remaining),
        "remaining_total": float(remaining_total),
        "outstanding_bill_count": outstanding_bill_count,
    }


def household_account(db: Session, lease: Lease, period: str) -> dict:
    """当前住户的本合同账目、有效续约前欠费和实收押金，供房间详情展示。"""
    summary = lease_account(db, lease.id, period)
    summary["current_remaining_total"] = summary["remaining_total"]
    predecessor_arrears = []
    for predecessor, up_to_period in deposit_settlement.settlement_chain(db, lease):
        previous = lease_account(
            db, predecessor.id, period,
            bill_scope=(deposit_settlement.settlement_bill_scope(up_to_period),),
        )
        # 同月续约的前半段仍属于这户本月账目，已结清单也必须计入应交和已交。
        for key in ("period_due", "period_received", "period_remaining"):
            summary[key] = float(q2(q2(summary[key]) + q2(previous[key])))
        summary["period_has_bill"] = summary["period_has_bill"] or previous["period_has_bill"]
        summary["outstanding_bill_count"] += previous["outstanding_bill_count"]
        if previous["remaining_total"] > 0:
            predecessor_arrears.append({
                "lease_id": predecessor.id,
                "lease_no": predecessor.lease_no,
                "remaining": previous["remaining_total"],
            })
    summary["predecessor_arrears"] = predecessor_arrears
    summary["remaining_total"] = float(q2(
        q2(summary["current_remaining_total"])
        + sum((q2(item["remaining"]) for item in predecessor_arrears), Decimal("0"))
    ))
    deposits = deposit_settlement.breakdown(db, lease)
    house_deposit = deposits.get("deposit", Decimal("0"))
    electric_deposit = deposits.get("electric_deposit", Decimal("0"))
    summary.update({
        "deposit_received": float(house_deposit + electric_deposit),
        "house_deposit_received": float(house_deposit),
        "electric_deposit_received": float(electric_deposit),
    })
    return summary
