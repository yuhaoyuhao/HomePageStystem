"""账单收付状态推进：应收或已收变了之后，`status` 与 `paid_at` 怎么跟着走。

这是唯一所有者（ADR-0008）。收款、退款、撤销、退租截断、超期重算、续约承接、水电增删、
退还单改额、合同取消都在改完金额后调这里，不在流程里自己给 `bill.status` 赋值。

- `settle`：按已收与应收推进 paid / partial / unpaid，结清时间随状态走。
- `reprice_keeping_overpaid`：应收改到公平值，已收高出的部分记成这张单的多缴
  （`detail.overpaid_out`，ADR-0005「不 floor」）。
- `cancel_remaining`：取消未收的部分（应收调到已收）。有收款或收退款流水的单保留为结清，
  没有的作废。
- `has_payment_history`：账单上有没有任何收退款流水。

「新应收低于已收」时拒绝修改的流程（抄表改读数、退还单改额）在各自入口校验，
它们的错误文案不同；校验通过后照样用 `settle` 推进状态。
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from ..domain.charges import Charges, q2
from ..models.models import Bill, PaymentRecord
from ..utils.timez import now


def _stamp(at: datetime | date | None) -> datetime | date:
    # 缺省取当前业务时间并截断微秒：DATETIME 存秒，进位可能跨到次日（同 payment_service.normalize_paid_at）
    return at if at is not None else now().replace(microsecond=0)


def settle(bill: Bill, at: datetime | date | None = None, *, restamp: bool = False) -> None:
    """按已收与当前应收推进状态。

    - 已收 ≥ 应收即结清（D2「等于已收即结清」）；应收 0 且已收 0 也算结清
      （押金退还单改到 0 = 全部扣下，没有要退的钱，决定 B）。
    - 结清时 `paid_at` 保留原值，没有才取 `at`；`restamp=True` 时一律改成 `at`
      （登记的这笔收款把单收齐，结清时间就是这笔收款的时间）。
    - 部分收款与待收清掉 `paid_at`（A-15）。
    """
    received = q2(bill.amount_received or 0)
    due = q2(bill.amount_due or 0)
    if received >= due and (received > 0 or due <= 0):
        bill.status = "paid"
        bill.paid_at = _stamp(at) if restamp or bill.paid_at is None else bill.paid_at
    elif received > 0:
        bill.status = "partial"
        bill.paid_at = None
    else:
        bill.status = "unpaid"
        bill.paid_at = None


def reprice_keeping_overpaid(bill: Bill, charges: Charges, at: datetime | date | None = None) -> Decimal:
    """把应收改成 `charges`，返回已收高出新应收的多缴（≥ 0），并推进状态。

    不把应收 floor 到已收（ADR-0005 / U-04）：多缴记在这张单自己的 `detail.overpaid_out`，
    随押金退还单退回或挪去抵欠。
    """
    received = q2(bill.amount_received or 0)
    out = q2(max(received - charges.total(), Decimal("0")))
    if out > 0:
        charges.set_meta(overpaid_out=out)
    charges.apply_to(bill)
    settle(bill, at)
    return out


def has_payment_history(db: Session, bill_id: int) -> bool:
    return db.query(PaymentRecord.id).filter(PaymentRecord.bill_id == bill_id).first() is not None


def cancel_remaining(
    db: Session, bill: Bill, at: datetime | date | None = None, *, has_history: bool | None = None,
) -> bool:
    """取消账单还没收的部分：应收调到已收。

    已收 > 0 或有过收退款流水（哪怕已退完）：保留原单与资金记录，状态结清，返回 True。
    否则作废，返回 False。`has_history` 由调用方批量查好时可直接传入，省一次查询。
    """
    received = q2(bill.amount_received or 0)
    if has_history is None:
        has_history = received > 0 or has_payment_history(db, bill.id)
    if received > 0 or has_history:
        Charges.of(bill).adjust_total_to(received).apply_to(bill)
        settle(bill, at)
        return True
    bill.status = "voided"
    return False
