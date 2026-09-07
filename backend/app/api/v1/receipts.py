"""电子收据:生成防伪短码 + 免登录只读收据页数据。

- 短码用 secrets 随机生成(不可枚举);同一账单/收款重复请求返回同一码;
- 公开端点刻意脱敏:不含电话、证件号等敏感字段;
- 收据页走 /receipt/{code}(前端路由),数据走 /api/v1/public/receipts/{code}。
"""
import secrets

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.deps import get_current_user
from ...models.models import Bill, Lease, Receipt, Room, SysConfig
from ...services.common import ok
from ...utils.timez import now, today

router = APIRouter(tags=["收据"])

BILL_STATUS_LABELS = {
    "unpaid": "待收",
    "partial": "部分已收",
    "paid": "已收",
    "overdue": "逾期",
    "voided": "已作废",
}


class ReceiptCreateIn(BaseModel):
    payment_id: int | None = None


def _new_code(db: Session) -> str:
    for _ in range(5):
        code = secrets.token_hex(8)  # 16 位随机十六进制,不可枚举
        if not db.query(Receipt.id).filter(Receipt.code == code).first():
            return code
    raise HTTPException(status_code=500, detail="收据码生成失败,请重试")


def _type_label(bill: Bill) -> str:
    detail = bill.detail if isinstance(bill.detail, dict) else None
    has_utility = bool(detail) and any(float(detail.get(k) or 0) > 0 for k in ("water", "electric", "gas"))
    labels = {"rent": "租金", "utility": "水电杂费", "water": "水费", "electric": "电费", "gas": "燃气费",
              "network": "网费", "other": "其他", "deposit": "押金", "deposit_refund": "押金退还",
              "compensation": "赔偿"}
    if bill.type == "rent" and has_utility:
        return "租金+水电"
    return labels.get(bill.type, bill.type)


def _get_receipt(db: Session, code: str) -> Receipt:
    receipt = db.query(Receipt).filter(Receipt.code == code).first()
    if receipt is None:
        raise HTTPException(status_code=404, detail="收据不存在或已失效")
    return receipt


@router.post("/bills/{bill_id}/receipt")
def create_receipt(bill_id: int, body: ReceiptCreateIn | None = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """为账单(可指定某笔收款)生成/获取分享短码;重复请求返回同一短码。"""
    bill = db.get(Bill, bill_id)
    if bill is None:
        raise HTTPException(status_code=404, detail="账单不存在")
    if bill.status == "voided":
        raise HTTPException(status_code=400, detail="已作废账单不可生成收据")
    payment_id = body.payment_id if body else None
    if payment_id is not None:
        from ...models.models import PaymentRecord
        if not db.query(PaymentRecord.id).filter(PaymentRecord.id == payment_id, PaymentRecord.bill_id == bill_id).first():
            raise HTTPException(status_code=404, detail="收款记录不存在")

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
        raise HTTPException(status_code=404, detail="收据不存在或已失效")

    lease = bill.lease
    tenant = lease.tenant if lease else None
    room = bill.room
    detail = bill.detail if isinstance(bill.detail, dict) else {}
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
            "type_label": _type_label(bill),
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
