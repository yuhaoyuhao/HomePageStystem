"""电子收据的生命周期：签发、撤销、重签、公开读取，以及签发时冻结的快照。

为什么归我管：收据码一旦发出去就是对外的凭证，「同一目标只有一个有效码」
「撤销后必须由管理员重签」「重签幂等返回同一替代码」这几条规则要在一个地方守住。
路由只负责鉴权、参数和 commit，不在路由里查 Receipt、不在路由里拼快照。

- 短码用 secrets 随机生成(不可枚举)；同一账单/收款重复签发返回同一码；
- 快照在签发时冻结，公开端点只回快照，刻意脱敏：不含电话、证件号、账单备注；
- 所有写入口先按账单行锁（`locks.lock_bill`），签发/撤销/重签不会交错；
- 本模块不 commit，调用方在成功后提交。
"""
import secrets

from sqlalchemy.orm import Session, aliased

from ..core.errors import (
    AppError,
    PAYMENT_NOT_FOUND,
    RECEIPT_PAYMENT_REVERSED,
    RECEIPT_CODE_FAILED,
    RECEIPT_NOT_FOUND,
    RECEIPT_REISSUE_REQUIRED,
    RECEIPT_VOIDED_BILL,
)
from ..domain import bill_kind, enums
from ..domain.charges import q2
from ..models.models import Bill, PaymentRecord, Receipt, SysConfig
from ..utils.timez import now
from . import ledger
from .audit import log_op
from .bill_presentation import charge_lines, status_label
from .locks import lock_bill

DEFAULT_REVOKE_REASON = "管理员撤销收据"
DEFAULT_REISSUE_REASON = "管理员重新签发收据"


def _new_code(db: Session) -> str:
    for _ in range(5):
        code = secrets.token_hex(8)  # 16 位随机十六进制,不可枚举
        if not db.query(Receipt.id).filter(Receipt.code == code).first():
            return code
    raise AppError(500, "收据码生成失败,请重试", RECEIPT_CODE_FAILED)


def _get_receipt(db: Session, code: str, *, active_only: bool = True) -> Receipt:
    query = db.query(Receipt).filter(Receipt.code == code)
    if active_only:
        query = query.filter(Receipt.revoked_at.is_(None))
    receipt = query.first()
    if receipt is None:
        raise AppError(404, "收据不存在或已失效", RECEIPT_NOT_FOUND)
    return receipt


def _lock_receipt(db: Session, code: str) -> Receipt:
    """按账单行锁顺序锁住收据目标，避免签发/撤销/重签交错。"""
    found = _get_receipt(db, code, active_only=False)
    lock_bill(db, found.bill_id)
    receipt = (
        db.query(Receipt)
        .filter(Receipt.id == found.id)
        .populate_existing()
        .first()
    )
    if receipt is None:
        raise AppError(404, "收据不存在或已失效", RECEIPT_NOT_FOUND)
    return receipt


def _lock_issuable_bill(db: Session, bill_id: int) -> Bill:
    bill = lock_bill(db, bill_id)
    if bill.status == "voided":
        raise AppError(400, "已作废账单不可生成收据", RECEIPT_VOIDED_BILL)
    return bill


def _reversed_payments(db: Session):
    """一次全额冲回且恢复待收即撤销原收款，部分退款和同步减免保留快照。"""
    refund = aliased(PaymentRecord)
    return db.query(PaymentRecord.id, PaymentRecord.voucher_no).join(
        refund, refund.refund_of_payment_id == PaymentRecord.id,
    ).filter(refund.refund_effect == "restore_due", refund.amount == -PaymentRecord.amount)


def reversed_receipts(db: Session, bills: list[Bill]) -> dict[int, list[dict]]:
    """供管理员补作废历史上已撤销收款但仍有效的单笔链接。"""
    if not bills:
        return {}
    rows = (_reversed_payments(db).join(Receipt, Receipt.payment_id == PaymentRecord.id)
            .filter(Receipt.bill_id.in_([b.id for b in bills]), Receipt.revoked_at.is_(None))
            .add_columns(Receipt.bill_id, Receipt.code).order_by(Receipt.id))
    result = {}
    for _, voucher, bill_id, code in rows:
        result.setdefault(bill_id, []).append({"code": code, "voucher_no": voucher})
    return result


def revoke_reversed_payment(db: Session, record: PaymentRecord, *, operator_id: int, ip: str | None):
    """付款服务已锁定账单并写入退款，提交前按原流水找当前有效码（可能已重签）。"""
    source_id = record.refund_of_payment_id
    if not _reversed_payments(db).filter(PaymentRecord.id == source_id).first():
        return
    receipts = db.query(Receipt).filter(
        Receipt.bill_id == record.bill_id, Receipt.payment_id == source_id, Receipt.revoked_at.is_(None),
    ).all()
    for receipt in receipts:
        _revoke_locked(db, receipt, "原收款已撤销", operator_id=operator_id, ip=ip)


def _check_payment_of_bill(db: Session, bill_id: int, payment_id: int | None) -> None:
    if payment_id is None:
        return
    if _reversed_payments(db).filter(PaymentRecord.id == payment_id).first():
        raise AppError(409, "已撤销的收款不能签发收据", RECEIPT_PAYMENT_REVERSED)
    if not db.query(PaymentRecord.id).filter(
        PaymentRecord.id == payment_id, PaymentRecord.bill_id == bill_id,
    ).first():
        raise AppError(404, "收款记录不存在", PAYMENT_NOT_FOUND)


def _issue_locked(
    db: Session,
    bill: Bill,
    payment_id: int | None,
    *,
    operator_id: int,
    ip: str | None,
    reason: str | None = None,
) -> Receipt:
    """在已锁账单内签发一个当前有效收据。"""
    existing = (
        db.query(Receipt)
        .filter(
            Receipt.bill_id == bill.id,
            Receipt.payment_id == payment_id,
            Receipt.revoked_at.is_(None),
        )
        .first()
    )
    if existing is not None:
        return existing
    if reason is None and db.query(Receipt.id).filter(
        Receipt.bill_id == bill.id, Receipt.payment_id == payment_id, Receipt.revoked_at.isnot(None)
    ).first() is not None:
        raise AppError(409, "收据已撤销，请由管理员重新签发", RECEIPT_REISSUE_REQUIRED)
    issued_at = now()
    snapshot = snapshot_of(db, bill, payment_id)
    snapshot.update({
        "snapshot_status": "issued",
        "generated_at": issued_at.strftime("%Y-%m-%d %H:%M:%S"),
        "today": issued_at.strftime("%Y-%m-%d"),
    })
    receipt = Receipt(
        code=_new_code(db),
        bill_id=bill.id,
        payment_id=payment_id,
        snapshot=snapshot,
    )
    db.add(receipt)
    db.flush()
    detail = {"bill_no": bill.bill_no, "payment_id": payment_id}
    if reason:
        detail["reason"] = reason
    log_op(db, operator_id, "账单", "生成收据链接", detail, ip=ip)
    return receipt


def issue(
    db: Session, bill_id: int, payment_id: int | None, *, operator_id: int, ip: str | None,
) -> Receipt:
    """为账单(可指定某笔收款)签发或取回当前有效收据；撤销过的目标要走重签。"""
    bill = _lock_issuable_bill(db, bill_id)
    _check_payment_of_bill(db, bill_id, payment_id)
    return _issue_locked(db, bill, payment_id, operator_id=operator_id, ip=ip)


def revoke(
    db: Session, code: str, reason: str | None, *, operator_id: int, ip: str | None,
) -> Receipt:
    """撤销收据码；已撤销的重复请求幂等返回。"""
    return _revoke_locked(db, _lock_receipt(db, code), reason, operator_id=operator_id, ip=ip)


def _revoke_locked(db, receipt, reason, *, operator_id, ip):
    if receipt.revoked_at is None:
        receipt.revoked_at = now()
        receipt.revoked_by = operator_id
        receipt.revoke_reason = (reason or DEFAULT_REVOKE_REASON).strip()[:255]
        db.flush()
        log_op(
            db, operator_id, "账单", "撤销收据链接",
            {"code": receipt.code, "reason": receipt.revoke_reason}, ip=ip,
        )
    return receipt


def reissue(
    db: Session,
    bill_id: int,
    *,
    code: str | None,
    payment_id: int | None,
    reason: str | None,
    operator_id: int,
    ip: str | None,
) -> tuple[Receipt, Receipt]:
    """撤销旧收据并签发替代码，返回 (旧收据, 替代收据)。

    指定旧码时幂等：旧码已被替代且替代码仍有效，直接返回同一替代码。
    不指定旧码时只能重签已撤销的目标；有效收据必须带码重签，防止误撤。
    """
    bill = _lock_issuable_bill(db, bill_id)
    old = None
    if code:
        old = (
            db.query(Receipt)
            .filter(Receipt.code == code)
            .populate_existing()
            .first()
        )
        if old is None or old.bill_id != bill_id:
            raise AppError(404, "当前收据不存在", RECEIPT_NOT_FOUND)
        if payment_id is not None and payment_id != old.payment_id:
            raise AppError(400, "收据目标流水与账单不一致", RECEIPT_NOT_FOUND)
        payment_id = old.payment_id
        if old.revoked_at is not None and old.replacement_id is not None:
            replacement = db.query(Receipt).filter(Receipt.id == old.replacement_id).first()
            if replacement is not None and replacement.revoked_at is None:
                return old, replacement
            raise AppError(409, "替代收据已撤销，请刷新后选择要重签的收据", RECEIPT_REISSUE_REQUIRED)
    _check_payment_of_bill(db, bill_id, payment_id)
    if old is None:
        old = (
            db.query(Receipt)
            .filter(
                Receipt.bill_id == bill_id,
                Receipt.payment_id == payment_id,
            )
            .order_by(Receipt.id.desc())
            .populate_existing()
            .first()
        )
        if old is not None and old.revoked_at is None:
            raise AppError(409, "重签有效收据时请指定当前收据码", RECEIPT_REISSUE_REQUIRED)
    if old is None:
        raise AppError(404, "当前有效收据不存在", RECEIPT_NOT_FOUND)
    reason = (reason or DEFAULT_REISSUE_REASON).strip()[:255] or DEFAULT_REISSUE_REASON
    if old.revoked_at is None:
        old.revoked_at = now()
        old.revoked_by = operator_id
        old.revoke_reason = reason
    db.flush()
    replacement = _issue_locked(
        db, bill, payment_id, operator_id=operator_id, ip=ip, reason=reason,
    )
    old.replacement_id = replacement.id
    db.flush()
    log_op(
        db, operator_id, "账单", "重新签发收据链接",
        {"old_code": old.code, "new_code": replacement.code, "payment_id": payment_id},
        ip=ip,
    )
    return old, replacement


def reissue_by_code(
    db: Session,
    code: str,
    *,
    payment_id: int | None,
    reason: str | None,
    operator_id: int,
    ip: str | None,
) -> tuple[Receipt, Receipt]:
    """用旧收据码重签；重复调用返回同一替代码，不重新生成链接。"""
    old = _get_receipt(db, code, active_only=False)
    return reissue(
        db, old.bill_id, code=code, payment_id=payment_id, reason=reason,
        operator_id=operator_id, ip=ip,
    )


def list_for_bill(db: Session, bill_id: int, payment_id: int | None) -> list[Receipt]:
    """只读查询某账单的收据（新的在前），不签发、不产生公开链接副作用。"""
    if db.query(Bill.id).filter(Bill.id == bill_id).first() is None:
        raise AppError(404, "账单不存在", RECEIPT_NOT_FOUND)
    query = db.query(Receipt).filter(Receipt.bill_id == bill_id)
    if payment_id is not None:
        query = query.filter(Receipt.payment_id == payment_id)
    return query.order_by(Receipt.id.desc()).all()


def public_snapshot(db: Session, code: str) -> dict:
    """免登录读取：只认有效码，且账单已作废时连已签发的快照也失效。"""
    # 收据同时读取收据有效性与账单状态。将这一读请求固定在同一 MySQL
    # REPEATABLE READ 快照内，避免撤销恰好夹在两次普通 SELECT 之间时，
    # 返回一份自相矛盾的「旧码有效 + 账单已作废」响应。
    if hasattr(db, "connection"):
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    receipt = _get_receipt(db, code)
    bill = db.query(Bill.status).filter(Bill.id == receipt.bill_id).first()
    if bill is None or bill.status == "voided":
        raise AppError(404, "收据不存在或已失效", RECEIPT_NOT_FOUND)
    return receipt.snapshot


def snapshot_of(db: Session, bill: Bill, payment_id: int | None) -> dict:
    """签发时冻结的公开快照（已脱敏）。"""
    lease = bill.lease
    tenant = lease.tenant if lease else None
    room = bill.room
    # 带符号：负数表示账单已多收（退租截断后押金里有结余）。压成 0 会让租客在
    # 收据上看到「已结清」，而账上他还有钱可拿——如实给符号，由展示层决定怎么写。
    remaining = float(q2(bill.amount_due - bill.amount_received))

    payments = []
    if bill.payments:
        vouchers = {payment.id: payment.voucher_no for payment in bill.payments}
        rows = bill.payments
        if payment_id is not None:
            rows = [p for p in rows if p.id == payment_id]
        for p in rows:
            payments.append({
                "voucher_no": p.voucher_no,
                "amount": float(p.amount),
                "direction": p.direction or "in",
                "method": "结算结转" if p.flow_kind == ledger.RELEASE else enums.PAY_METHOD.get(p.pay_method, p.pay_method),
                "paid_at": p.paid_at.strftime("%Y-%m-%d %H:%M") if p.paid_at else "",
                "source_voucher_no": vouchers.get(p.refund_of_payment_id),
            })

    company_name = (
        db.query(SysConfig).filter(SysConfig.key == "company_name").first()
    )
    return {
        "company_name": company_name.value if company_name else "平房租房管理系统",
        "bill": {
            "bill_no": bill.bill_no,
            "type_label": bill_kind.label_of(bill),
            "charge_lines": charge_lines(bill),
            "direction": bill_kind.of(bill.type).direction,
            "is_refund": bill_kind.is_refund(bill.type),
            "period": bill.period,
            "courtyard_name": room.courtyard.name if room and room.courtyard else None,
            "room_no": room.room_no if room else None,
            "tenant_name": tenant.name if tenant else None,
            "amount_due": float(bill.amount_due),
            "amount_received": float(bill.amount_received),
            "remaining": remaining,
            "status_code": bill.status,
            "status": status_label(bill),
            "due_date": str(bill.due_date),
            # 不下发 remark：自由文本里有房管员手记、工单标题和流程记录，拿到链接的人都能看到
        },
        "payments": payments,
        "is_payment_receipt": payment_id is not None,
    }
