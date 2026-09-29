"""资金流水：收款与押金退款是同一件事的两个方向，规则在这里单点维护。

以前两条流程在 API 层各写一份约 80 行的副本（幂等、行锁、校验、入账、状态推进），
改一处很容易漏另一处——比如退款路径就漏了幂等键并发撞车的兜底。现在统一走
register_payment：

- 幂等键先查后撞：查询命中直接返回既有流水；并发撞唯一约束时回退再查
- FOR UPDATE 行锁：并发收款时后到者等前一笔提交后读到新的 amount_received，
  被「不超过剩余应缴」挡下
- 方向规则：in 只能收非退款单，out 只能登记押金退还单——押金是负债不是收入，
  口径由 bill_kind 判定，这里不写死类型清单

权限边界（ADR 0007）：收款是房管员的日常业务；退款（钱出）只允许管理员。
权限判断属于路由层，这里只管账务规则本身。
"""
from datetime import datetime
from decimal import Decimal

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.errors import (
    AppError,
    BILL_ALREADY_VOIDED,
    BILL_NOT_FOUND,
    BILL_SETTLED,
    IDEMPOTENCY_KEY_CONFLICT,
    NOT_A_REFUND_BILL,
    PAY_AMOUNT_INVALID,
    PAY_OVER_REMAINING,
    PAYMENT_USE_REFUND,
)
from ..domain import bill_kind
from ..domain.charges import q2
from ..models.models import Bill, PaymentRecord
from ..utils.seq import next_no
from ..utils.timez import now

# 方向 → (流水编号前缀, 校验文案前缀)
DIRECTION_RULES = {
    "in": {"voucher_prefix": "SJ", "settled": "该账单已结清", "amount_invalid": "收款金额必须大于 0", "over": "收款金额不能超过剩余应缴 {}"},
    "out": {"voucher_prefix": "TK", "settled": "该押金已退还完毕", "amount_invalid": "退款金额必须大于 0", "over": "退款金额不能超过待退 {}"},
}


def _idempotent_hit(db: Session, key: str, bill_id: int) -> PaymentRecord | None:
    """查幂等键命中。键的语义是「这次对这张账单的收款意图」——
    跨账单复用同一键是客户端缺陷，直接返回既有流水会把 A 账单的结果发给 B 的请求、
    让 B 分文未入账还显示成功，所以命中其他账单时按冲突拒绝，而不是重放。
    """
    record = db.query(PaymentRecord).filter(PaymentRecord.idempotency_key == key).first()
    if record is not None and record.bill_id != bill_id:
        raise AppError(409, "幂等键已被其他账单使用，请更换幂等键后重试", IDEMPOTENCY_KEY_CONFLICT)
    return record


def _lock_bill(db: Session, bill_id: int) -> Bill:
    """取账单并加行锁：并发收退款时先到先得，避免两笔同时通过「不超过剩余应缴」的校验。"""
    bill = db.query(Bill).filter(Bill.id == bill_id).with_for_update().first()
    if bill is None:
        raise AppError(404, "账单不存在", BILL_NOT_FOUND)
    return bill


def register_payment(
    db: Session,
    *,
    bill_id: int,
    amount: Decimal | float | None,
    pay_method: str,
    paid_at: datetime | None,
    operator_id: int,
    direction: str,
    idempotency_key: str | None,
) -> tuple[Bill, PaymentRecord, bool]:
    """登记一笔资金流水并推进账单状态，返回 (账单, 流水, 是否幂等命中)。

    退款（direction="out"）的 amount 传 None 表示按待退金额全额退还。
    """
    rules = DIRECTION_RULES[direction]

    if idempotency_key:
        existing = _idempotent_hit(db, idempotency_key, bill_id)
        if existing:
            return db.get(Bill, existing.bill_id), existing, True

    bill = _lock_bill(db, bill_id)
    if direction == "in":
        if bill.status == "voided":
            raise AppError(400, "已作废账单不能收款", BILL_ALREADY_VOIDED)
        if bill_kind.is_refund(bill.type):
            raise AppError(400, "押金退还请使用「登记退款」", PAYMENT_USE_REFUND)
    else:
        if not bill_kind.is_refund(bill.type):
            raise AppError(400, "只有押金退还单可以登记退款", NOT_A_REFUND_BILL)
        if bill.status == "voided":
            raise AppError(400, "该退款单已作废", BILL_ALREADY_VOIDED)

    remaining = Decimal(bill.amount_due) - Decimal(bill.amount_received)
    if remaining <= 0:
        # 并发窗口：拿行锁前对方可能刚好入账（我们的快照里还没有那笔流水）。
        # 带幂等键的请求做一次当前读重查——命中就按幂等重放返回，而不是误报「已结清」
        if idempotency_key:
            fresh = _idempotent_hit(db, idempotency_key, bill_id)
            if fresh is not None:
                return db.get(Bill, bill_id), fresh, True
        raise AppError(400, rules["settled"], BILL_SETTLED)

    final_amount = q2(amount) if amount is not None else q2(remaining)
    if final_amount <= 0:
        raise AppError(400, rules["amount_invalid"], PAY_AMOUNT_INVALID)
    if final_amount > remaining:
        raise AppError(400, rules["over"].format(remaining), PAY_OVER_REMAINING)

    paid_at = paid_at or now()
    record = PaymentRecord(
        bill_id=bill.id,
        amount=final_amount,
        pay_method=pay_method,
        direction=direction,
        paid_at=paid_at,
        operator_id=operator_id,
        voucher_no=next_no(db, rules["voucher_prefix"]),
        idempotency_key=idempotency_key,
    )
    db.add(record)
    bill.amount_received = Decimal(bill.amount_received) + final_amount
    if bill.amount_received >= bill.amount_due:
        bill.status = "paid"
        bill.paid_at = paid_at
    else:
        bill.status = "partial"
    try:
        db.commit()
    except IntegrityError:
        # 幂等键并发撞车：另一个请求已入账，返回既有结果而不是报错。
        # 以前只有收款路径有这段兜底，退款路径漏了。
        db.rollback()
        existing = _idempotent_hit(db, idempotency_key, bill_id) if idempotency_key else None
        if existing is None:
            raise
        return db.get(Bill, bill_id), existing, True
    db.refresh(bill)
    return bill, record, False
