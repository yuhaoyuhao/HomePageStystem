"""普通账单退款的金额计划；持锁、流水与事务由调用方负责。"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal

from ..domain.charges import Charges, q2
from ..domain.limits import MONEY_MAX

RefundEffect = Literal["restore_due", "discount"]
REFUND_BUCKETS = ("rent", "utility", "other")


def allocate_refund_buckets(remaining: dict[str, Decimal], amount: Decimal) -> dict[str, Decimal]:
    """按可核实的原收款剩余分桶分配本次退款，余分按余额比例和固定顺序分配。"""
    if set(remaining) != set(REFUND_BUCKETS):
        raise ValueError("退款分桶不完整")

    def cents(value: Decimal) -> int:
        try:
            value = Decimal(value)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValueError("退款分桶金额无效") from exc
        if not value.is_finite() or value < 0 or value > MONEY_MAX:
            raise ValueError("退款分桶金额必须是非负的整分")
        if value.is_zero():
            return 0
        _, digits, exponent = value.as_tuple()
        shift = exponent + 2
        if shift < 0:
            fractional_digits = -shift
            if fractional_digits >= len(digits) or any(digits[-fractional_digits:]):
                raise ValueError("退款分桶金额必须是非负的整分")
            digits = digits[:-fractional_digits]
            shift = 0
        return int("".join(map(str, digits))) * (10 ** shift)

    available = {bucket: cents(remaining[bucket]) for bucket in REFUND_BUCKETS}
    refund = cents(amount)
    total = sum(available.values())
    if not refund or refund > total:
        raise ValueError("退款金额超过可核实的分桶余额")
    shares = {bucket: divmod(refund * available[bucket], total) for bucket in REFUND_BUCKETS}
    allocated = {bucket: shares[bucket][0] for bucket in REFUND_BUCKETS}
    remainder = refund - sum(allocated.values())
    for bucket in sorted(REFUND_BUCKETS, key=lambda item: -shares[item][1])[:remainder]:
        allocated[bucket] += 1
    return {bucket: Decimal((0, tuple(map(int, str(allocated[bucket]))), -2)) for bucket in REFUND_BUCKETS}


@dataclass(frozen=True)
class RefundPlan:
    amount: Decimal
    received: Decimal
    charges: Charges
    effect: RefundEffect
    overpayment_reduction: Decimal
    receivable_increase: Decimal


def plan_refund(
    charges: Charges,
    *,
    received: Decimal,
    original_amount: Decimal,
    already_refunded: Decimal,
    amount: Decimal,
    effect: RefundEffect,
) -> RefundPlan:
    """按原收款剩余额计划退款，返回独立费用构成，不修改输入。"""
    received = q2(received)
    original_amount = q2(original_amount)
    already_refunded = q2(already_refunded)
    amount = q2(amount)
    if effect not in ("restore_due", "discount"):
        raise ValueError("必须选择恢复欠款或同步减免")
    if original_amount <= 0 or already_refunded < 0 or already_refunded > original_amount:
        raise ValueError("原收款或已退金额无效")
    if amount <= 0 or amount > original_amount - already_refunded or amount > received:
        raise ValueError("退款金额超过可退余额")
    result = Charges(charges.items(), charges.meta)
    if effect == "discount":
        if amount > result.total():
            raise ValueError("减免金额不能超过应收")
        result.add("refund_discount", -amount)
    remaining_received = q2(received - amount)
    zero = Decimal("0")
    old_overpayment = max(received - charges.total(), zero)
    new_overpayment = max(remaining_received - result.total(), zero)
    old_receivable = max(charges.total() - received, zero)
    new_receivable = max(result.total() - remaining_received, zero)
    return RefundPlan(
        amount=amount,
        received=remaining_received,
        charges=result,
        effect=effect,
        overpayment_reduction=q2(old_overpayment - new_overpayment),
        receivable_increase=q2(new_receivable - old_receivable),
    )
