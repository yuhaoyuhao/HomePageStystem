"""电子收据:生成防伪短码 + 免登录只读收据页数据。

- 短码用 secrets 随机生成(不可枚举);同一账单/收款重复请求返回同一码;
- 公开端点刻意脱敏:不含电话、证件号等敏感字段;
- 收据页走 /receipt/{code}(前端路由),数据走 /api/v1/public/receipts/{code}。
"""
import secrets

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.errors import (
    AppError,
    PAYMENT_NOT_FOUND,
    RECEIPT_CODE_FAILED,
    RECEIPT_NOT_FOUND,
    RECEIPT_REISSUE_REQUIRED,
    RECEIPT_VOIDED_BILL,
)
from ...core.deps import get_current_user, require_admin
from ...domain import bill_kind, enums
from ...domain.charges import q2
from ...models.models import Bill, Lease, Receipt, Room, SysConfig
from ...core.response import ok
from ...services.audit import client_ip, log_op
from ...services.bill_presentation import charge_lines, status_label
from ...services.locks import lock_bill
from ...utils.timez import now

router = APIRouter(tags=["收据"])

class ReceiptCreateIn(BaseModel):
    payment_id: int | None = None


class ReceiptRevokeIn(BaseModel):
    reason: str | None = None


class ReceiptReissueIn(BaseModel):
    code: str | None = None
    payment_id: int | None = None
    reason: str | None = None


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


def _lock_receipt(db: Session, code: str) -> tuple[Receipt, Bill]:
    """按账单行锁顺序锁住收据目标，避免签发/撤销/重签交错。"""
    found = _get_receipt(db, code, active_only=False)
    bill = lock_bill(db, found.bill_id)
    receipt = (
        db.query(Receipt)
        .filter(Receipt.id == found.id)
        .populate_existing()
        .first()
    )
    if receipt is None:
        raise AppError(404, "收据不存在或已失效", RECEIPT_NOT_FOUND)
    return receipt, bill


def _issue_receipt_locked(
    db: Session,
    bill: Bill,
    payment_id: int | None,
    *,
    operator_id: int,
    request: Request,
    reason: str | None = None,
) -> Receipt:
    """在已锁账单内签发一个当前有效收据，不提交事务。"""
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
    snapshot = _receipt_data(db, bill, payment_id)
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
    log_op(db, operator_id, "账单", "生成收据链接", detail, ip=client_ip(request))
    return receipt


@router.post("/bills/{bill_id}/receipt")
def create_receipt(bill_id: int, request: Request, body: ReceiptCreateIn | None = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """为账单(可指定某笔收款)生成/获取分享短码;重复请求返回同一短码。"""
    bill = lock_bill(db, bill_id)
    if bill.status == "voided":
        raise AppError(400, "已作废账单不可生成收据", RECEIPT_VOIDED_BILL)
    payment_id = body.payment_id if body else None
    if payment_id is not None:
        from ...models.models import PaymentRecord
        if not db.query(PaymentRecord.id).filter(PaymentRecord.id == payment_id, PaymentRecord.bill_id == bill_id).first():
            raise AppError(404, "收款记录不存在", PAYMENT_NOT_FOUND)

    receipt = _issue_receipt_locked(
        db, bill, payment_id, operator_id=user.id, request=request,
    )
    db.commit()
    return ok({"code": receipt.code})


def _revoke_receipt(
    code: str,
    body: ReceiptRevokeIn,
    request: Request,
    db: Session,
    user,
):
    receipt, _bill = _lock_receipt(db, code)
    if receipt.revoked_at is None:
        receipt.revoked_at = now()
        receipt.revoked_by = user.id
        receipt.revoke_reason = (body.reason or "管理员撤销收据").strip()[:255]
        db.flush()
        log_op(
            db,
            user.id,
            "账单",
            "撤销收据链接",
            {"code": receipt.code, "reason": receipt.revoke_reason},
            ip=client_ip(request),
        )
    db.commit()
    return ok({"code": receipt.code, "revoked": True, "replacement_id": receipt.replacement_id})


@router.post("/receipts/{code}/revoke")
def revoke_receipt(
    code: str,
    body: ReceiptRevokeIn | None = None,
    request: Request = None,
    db: Session = Depends(get_db),
    user=Depends(require_admin),
):
    """管理员撤销收据分享码；已撤销重复请求幂等返回。"""
    payload = body or ReceiptRevokeIn()
    return _revoke_receipt(code, payload, request, db, user)


def _reissue_receipt(
    bill_id: int,
    body: ReceiptReissueIn,
    request: Request,
    db: Session,
    user,
):
    bill = lock_bill(db, bill_id)
    if bill.status == "voided":
        raise AppError(400, "已作废账单不可生成收据", RECEIPT_VOIDED_BILL)
    payment_id = body.payment_id
    old = None
    if body.code:
        old = (
            db.query(Receipt)
            .filter(Receipt.code == body.code)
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
                db.commit()
                return ok({"old_code": old.code, "code": replacement.code, "revoked": True})
            raise AppError(409, "替代收据已撤销，请刷新后选择要重签的收据", RECEIPT_REISSUE_REQUIRED)
    if payment_id is not None:
        from ...models.models import PaymentRecord
        if not db.query(PaymentRecord.id).filter(
            PaymentRecord.id == payment_id, PaymentRecord.bill_id == bill_id,
        ).first():
            raise AppError(404, "收款记录不存在", PAYMENT_NOT_FOUND)
    # 重签整单或指定某笔收款。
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
    reason = (body.reason or "管理员重新签发收据").strip()[:255] or "管理员重新签发收据"
    if old.revoked_at is None:
        old.revoked_at = now()
        old.revoked_by = user.id
        old.revoke_reason = reason
    db.flush()
    replacement = _issue_receipt_locked(
        db,
        bill,
        payment_id,
        operator_id=user.id,
        request=request,
        reason=reason,
    )
    old.replacement_id = replacement.id
    db.flush()
    log_op(
        db,
        user.id,
        "账单",
        "重新签发收据链接",
        {"old_code": old.code, "new_code": replacement.code, "payment_id": payment_id},
        ip=client_ip(request),
    )
    db.commit()
    return ok({"old_code": old.code, "code": replacement.code, "revoked": True})


@router.post("/bills/{bill_id}/receipt/reissue")
def reissue_receipt(
    bill_id: int,
    body: ReceiptReissueIn | None = None,
    request: Request = None,
    db: Session = Depends(get_db),
    user=Depends(require_admin),
):
    """管理员撤销当前整单收据并签发新码。"""
    return _reissue_receipt(bill_id, body or ReceiptReissueIn(), request, db, user)


@router.post("/receipts/{code}/reissue")
def reissue_receipt_by_code(
    code: str,
    body: ReceiptReissueIn | None = None,
    request: Request = None,
    db: Session = Depends(get_db),
    user=Depends(require_admin),
):
    """用旧收据码重签；重复调用返回同一替代码，不重新生成链接。"""
    old = _get_receipt(db, code, active_only=False)
    return _reissue_receipt(
        old.bill_id,
        ReceiptReissueIn(code=code, payment_id=body.payment_id if body else None, reason=body.reason if body else None),
        request, db, user,
    )


@router.get("/bills/{bill_id}/receipts")
def list_receipts(
    bill_id: int,
    payment_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    """认证查询收据状态，不签发、不刷新、不产生公开链接副作用。"""
    bill = db.query(Bill.id).filter(Bill.id == bill_id).first()
    if bill is None:
        raise AppError(404, "账单不存在", RECEIPT_NOT_FOUND)
    query = db.query(Receipt).filter(Receipt.bill_id == bill_id)
    if payment_id is not None:
        query = query.filter(Receipt.payment_id == payment_id)
    rows = query.order_by(Receipt.id.desc()).all()
    return ok([
        {
            "id": receipt.id,
            "code": receipt.code,
            "payment_id": receipt.payment_id,
            "active": receipt.revoked_at is None,
            "revoked_at": str(receipt.revoked_at) if receipt.revoked_at else None,
            "replacement_id": receipt.replacement_id,
            "snapshot_status": (receipt.snapshot or {}).get("snapshot_status") if receipt.snapshot else "legacy_live",
        }
        for receipt in rows
    ])


@router.get("/public/receipts/{code}")
def public_receipt(code: str, response: Response, db: Session = Depends(get_db)):
    """免登录只读收据数据(已脱敏:不含电话/证件号)。"""
    response.headers["Cache-Control"] = "no-store"
    # 收据同时读取收据有效性、账单和流水。将这一读请求固定在同一 MySQL
    # REPEATABLE READ 快照内，避免撤销恰好夹在两次普通 SELECT 之间时，
    # 返回一份自相矛盾的「旧码有效 + 新账单内容」响应。
    if hasattr(db, "connection"):
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    receipt = _get_receipt(db, code)
    bill = (
        db.query(Bill)
        .options(
            joinedload(Bill.room).joinedload(Room.courtyard),
            joinedload(Bill.lease).joinedload(Lease.tenant),
        )
        .filter(Bill.id == receipt.bill_id)
        .first()
    )
    if bill is None or bill.status == "voided":
        raise AppError(404, "收据不存在或已失效", RECEIPT_NOT_FOUND)

    if receipt.snapshot is not None:
        return ok(receipt.snapshot)
    data = _receipt_data(db, bill, receipt.payment_id)
    data.update({"snapshot_status": "legacy_live", "generated_at": None, "today": None})
    return ok(data)


def _receipt_data(db: Session, bill: Bill, payment_id: int | None) -> dict:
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
                "method": "结算结转" if p.flow_kind == "settlement_release" else enums.PAY_METHOD.get(p.pay_method, p.pay_method),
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
