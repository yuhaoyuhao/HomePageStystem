"""电子收据:生成防伪短码 + 免登录只读收据页数据。

- 短码用 secrets 随机生成(不可枚举);同一账单/收款重复请求返回同一码;
- 公开端点刻意脱敏:不含电话、证件号等敏感字段;
- 收据页走 /receipt/{code}(前端路由),数据走 /api/v1/public/receipts/{code}。
"""
import secrets

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.errors import (
    AppError,
    BILL_NOT_FOUND,
    PAYMENT_NOT_FOUND,
    RECEIPT_CODE_FAILED,
    RECEIPT_NOT_FOUND,
    RECEIPT_VOIDED_BILL,
)
from ...core.deps import get_current_user
from ...domain import bill_kind
from ...models.models import Bill, Lease, Receipt, Room, SysConfig
from ...core.response import ok
from ...utils.timez import now, today

router = APIRouter(tags=["收据"])

# 状态标签与账单接口共用一份，避免又长出一个会漂移的副本
from .bills import BILL_STATUS_LABELS  # noqa: E402


class ReceiptCreateIn(BaseModel):
    payment_id: int | None = None


def _new_code(db: Session) -> str:
    for _ in range(5):
        code = secrets.token_hex(8)  # 16 位随机十六进制,不可枚举
        if not db.query(Receipt.id).filter(Receipt.code == code).first():
            return code
    raise AppError(500, "收据码生成失败,请重试", RECEIPT_CODE_FAILED)


def _get_receipt(db: Session, code: str) -> Receipt:
    receipt = db.query(Receipt).filter(Receipt.code == code).first()
    if receipt is None:
        raise AppError(404, "收据不存在或已失效", RECEIPT_NOT_FOUND)
    return receipt


@router.post("/bills/{bill_id}/receipt")
def create_receipt(bill_id: int, body: ReceiptCreateIn | None = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """为账单(可指定某笔收款)生成/获取分享短码;重复请求返回同一短码。"""
    bill = db.get(Bill, bill_id)
    if bill is None:
        raise AppError(404, "账单不存在", BILL_NOT_FOUND)
    if bill.status == "voided":
        raise AppError(400, "已作废账单不可生成收据", RECEIPT_VOIDED_BILL)
    payment_id = body.payment_id if body else None
    if payment_id is not None:
        from ...models.models import PaymentRecord
        if not db.query(PaymentRecord.id).filter(PaymentRecord.id == payment_id, PaymentRecord.bill_id == bill_id).first():
            raise AppError(404, "收款记录不存在", PAYMENT_NOT_FOUND)

    existing = (
        db.query(Receipt)
        .filter(Receipt.bill_id == bill_id, Receipt.payment_id == payment_id)
        .first()
    )
    if existing:
        return ok({"code": existing.code})

    receipt = Receipt(code=_new_code(db), bill_id=bill_id, payment_id=payment_id)
    db.add(receipt)
    db.commit()
    return ok({"code": receipt.code})


@router.get("/public/receipts/{code}")
def public_receipt(code: str, db: Session = Depends(get_db)):
    """免登录只读收据数据(已脱敏:不含电话/证件号)。"""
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

    lease = bill.lease
    tenant = lease.tenant if lease else None
    room = bill.room
    remaining = max(float(bill.amount_due - bill.amount_received), 0.0)

    payments = []
    if bill.payments:
        method_labels = {"cash": "现金", "wechat": "微信", "alipay": "支付宝", "bank": "银行转账"}
        rows = bill.payments
        if receipt.payment_id:
            rows = [p for p in rows if p.id == receipt.payment_id]
        for p in rows:
            payments.append({
                "voucher_no": p.voucher_no,
                "amount": float(p.amount),
                "method": method_labels.get(p.pay_method, p.pay_method),
                "paid_at": p.paid_at.strftime("%Y-%m-%d %H:%M") if p.paid_at else "",
            })

    company_name = (
        db.query(SysConfig).filter(SysConfig.key == "company_name").first()
    )
    return ok({
        "company_name": company_name.value if company_name else "平房租房管理系统",
        "generated_at": now().strftime("%Y-%m-%d %H:%M"),
        "bill": {
            "bill_no": bill.bill_no,
            "type_label": bill_kind.label_of(bill),
            "period": bill.period,
            "courtyard_name": room.courtyard.name if room and room.courtyard else None,
            "room_no": room.room_no if room else None,
            "tenant_name": tenant.name if tenant else None,
            "amount_due": float(bill.amount_due),
            "amount_received": float(bill.amount_received),
            "remaining": remaining,
            "status": BILL_STATUS_LABELS.get(bill.status, bill.status),
            "due_date": str(bill.due_date),
            "remark": bill.remark,
        },
        "payments": payments,
        "is_payment_receipt": receipt.payment_id is not None,
        "today": today().strftime("%Y-%m-%d"),
    })
