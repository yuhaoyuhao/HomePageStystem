import io
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from sqlalchemy import case, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.deps import get_current_user, require_admin
from ...models.models import Bill, Lease, PaymentRecord, Room, Tenant
from ...schemas.schemas import BillCreateIn, BillGenerateIn, BillUpdateIn, PayIn, RefundIn
from ...services.bill_service import create_bill, generate_bills, q2
from ...services.common import client_ip, log_op, ok, overdue_before, paginate, sync_lease_status
from ...utils.seq import next_no
from ...utils.timez import now, today

router = APIRouter(prefix="/bills", tags=["账单"])

BILL_TYPE_LABELS = {
    "rent": "租金",
    "utility": "水电杂费",
    "water": "水费",
    "electric": "电费",
    "gas": "燃气费",
    "network": "网费",
    "other": "其他",
    "deposit": "押金",
    "deposit_refund": "押金退还",
    "compensation": "赔偿",
}
PAY_METHOD_LABELS = {"cash": "现金", "wechat": "微信", "alipay": "支付宝", "bank": "银行转账"}
BILL_STATUS_LABELS = {"unpaid": "待收", "partial": "部分已收", "paid": "已收", "overdue": "逾期", "voided": "已作废"}


def _type_label(bill: Bill) -> str:
    detail = bill.detail if isinstance(bill.detail, dict) else None
    has_utility = bool(detail) and any(float(detail.get(k) or 0) > 0 for k in ("water", "electric", "gas"))
    if bill.type == "rent" and has_utility:
        return "租金+水电"
    if bill.type == "rent" and detail and detail.get("cycle_months"):
        return "周期租金"
    return BILL_TYPE_LABELS.get(bill.type, bill.type)


def _effective_status(bill: Bill, limit: date) -> str:
    """limit 为逾期分界日（今天减去宽限天数）。"""
    if bill.status in ("unpaid", "partial") and bill.type != "deposit_refund" and bill.due_date < limit:
        return "overdue"
    return bill.status


def _serialize(bill: Bill, limit: date | None = None) -> dict:
    limit = limit or today()
    room = bill.room
    courtyard = room.courtyard if room else None
    lease = bill.lease
    tenant = lease.tenant if lease else None
    detail = bill.detail if isinstance(bill.detail, dict) else None
    return {
        "id": bill.id,
        "bill_no": bill.bill_no,
        "lease_id": bill.lease_id,
        "room_id": bill.room_id,
        "type": bill.type,
        "type_label": _type_label(bill),
        "detail": detail,
        "period": bill.period,
        "amount_due": float(bill.amount_due),
        "amount_received": float(bill.amount_received),
        "due_date": str(bill.due_date),
        "paid_at": str(bill.paid_at) if bill.paid_at else None,
        "status": bill.status,
        "effective_status": _effective_status(bill, limit),
        "is_refund": bill.type == "deposit_refund",
        "remark": bill.remark,
        "created_at": str(bill.created_at or ""),
        "room_no": room.room_no if room else None,
        "courtyard_id": room.courtyard_id if room else None,
        "courtyard_name": courtyard.name if courtyard else None,
        "tenant_name": tenant.name if tenant else None,
        "tenant_phone": tenant.phone if tenant else None,
        "lease_no": lease.lease_no if lease else None,
    }


def _filtered_query(
    db: Session,
    period: str | None,
    status: str | None,
    bill_type: str | None,
    courtyard_id: int | None,
    room_id: int | None,
    lease_id: int | None,
    keyword: str | None,
    limit: date | None = None,
):
    limit = limit or today()
    query = (
        db.query(Bill)
        .options(
            joinedload(Bill.room),
            joinedload(Bill.room).joinedload(Room.courtyard),
            joinedload(Bill.lease).joinedload(Lease.tenant),
        )
    )
    if period:
        query = query.filter(Bill.period == period)
    if bill_type:
        query = query.filter(Bill.type == bill_type)
    if lease_id:
        query = query.filter(Bill.lease_id == lease_id)
    if room_id:
        query = query.filter(Bill.room_id == room_id)
    if courtyard_id:
        query = query.filter(Bill.room.has(Room.courtyard_id == courtyard_id))
    if status == "overdue":
        query = query.filter(
            Bill.status.in_(["unpaid", "partial"]), Bill.due_date < limit, Bill.type != "deposit_refund"
        )
    elif status == "unpaid":
        query = query.filter(Bill.status.in_(["unpaid", "partial"]))
    elif status == "partial":
        query = query.filter(Bill.status == "partial")
    elif status == "paid":
        query = query.filter(Bill.status == "paid")
    elif status == "voided":
        query = query.filter(Bill.status == "voided")
    elif status == "refund":
        query = query.filter(Bill.type == "deposit_refund")
    if keyword:
        like = f"%{keyword.strip()}%"
        query = (
            query.outerjoin(Room, Room.id == Bill.room_id)
            .outerjoin(Lease, Lease.id == Bill.lease_id)
            .outerjoin(Tenant, Tenant.id == Lease.tenant_id)
            .filter(
                or_(
                    Bill.bill_no.like(like),
                    Room.room_no.like(like),
                    Tenant.name.like(like),
                    Tenant.phone.like(like),
                )
            )
        )
    return query


@router.get("")
def list_bills(
    page: int = 1,
    page_size: int = 20,
    period: str | None = None,
    status: str | None = None,
    type: str | None = None,
    courtyard_id: int | None = None,
    room_id: int | None = None,
    lease_id: int | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    limit = overdue_before(db)
    args = (period, status, type, courtyard_id, room_id, lease_id, keyword)
    query = _filtered_query(db, *args, limit=limit)

    # 汇总与状态计数合并成一条聚合查询（原来是 3 条各带 join 的重复扫描）
    live = Bill.status != "voided"
    agg = (
        _filtered_query(db, period, None, type, courtyard_id, room_id, lease_id, keyword, limit=limit)
        .with_entities(
            func.count(Bill.id),
            func.coalesce(func.sum(case((live, Bill.amount_due), else_=0)), 0),
            func.coalesce(func.sum(case((live, Bill.amount_received), else_=0)), 0),
            Bill.status,
        )
        .group_by(Bill.status)
        .all()
    )
    status_counts = {"": 0, "unpaid": 0, "overdue": 0, "partial": 0, "paid": 0, "voided": 0}
    all_due = all_received = 0.0
    for count, due_sum, received_sum, st in agg:
        count = int(count)
        status_counts[""] += count
        all_due += float(due_sum or 0)
        all_received += float(received_sum or 0)
        if st == "partial":
            status_counts["partial"] = count
            status_counts["unpaid"] += count  # 「待收」Tab 的过滤含部分已收，徽标口径一致
        elif st == "unpaid":
            status_counts["unpaid"] += count
        elif st in status_counts:
            status_counts[st] = count
    status_counts["overdue"] = int(
        _filtered_query(db, period, "overdue", type, courtyard_id, room_id, lease_id, keyword, limit=limit)
        .with_entities(func.count(Bill.id))
        .scalar()
        or 0
    )

    # 当前筛选下的应收/已收（作废不计入财务汇总）
    if status:
        srow = (
            query.filter(Bill.status != "voided")
            .with_entities(
                func.coalesce(func.sum(Bill.amount_due), 0),
                func.coalesce(func.sum(Bill.amount_received), 0),
                func.count(Bill.id),
            )
            .first()
        )
        total_due, total_received, total_count = float(srow[0]), float(srow[1]), int(srow[2])
    else:
        total_due, total_received = all_due, all_received
        total_count = status_counts[""] - status_counts["voided"]

    result = paginate(query.order_by(Bill.due_date.desc(), Bill.id.desc()), page, page_size)
    result["items"] = [_serialize(b, limit) for b in result["items"]]
    result["summary"] = {
        "total_due": total_due,
        "total_received": total_received,
        "count": total_count,
        "status_counts": status_counts,
    }
    return ok(result)


@router.post("/generate")
def generate(body: BillGenerateIn, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    sync_lease_status(db, force=True)
    try:
        summary = generate_bills(db, body.period)
    except IntegrityError:
        # 并发生成同账期的兜底：唯一约束冲突视为幂等（已生成），与单线程二次生成行为一致
        db.rollback()
        summary = {"period": body.period, "created_count": 0, "created": []}
    log_op(db, user.id, "账单", "生成月度账单", summary, ip=client_ip(request))
    db.commit()
    return ok(summary)


@router.post("")
def create_bill_manual(body: BillCreateIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    lease = db.get(Lease, body.lease_id)
    if lease is None:
        raise HTTPException(status_code=404, detail="合同不存在")
    if body.amount_due <= 0:
        raise HTTPException(status_code=400, detail="金额必须大于 0")
    bill = create_bill(
        db,
        lease,
        body.type,
        body.period or body.due_date.strftime("%Y-%m"),
        body.amount_due,
        body.due_date,
        remark=body.remark,
        detail={body.type: float(q2(body.amount_due))},
    )
    db.commit()
    db.refresh(bill)
    log_op(db, user.id, "账单", "手工新增", {"bill_no": bill.bill_no, "amount": float(body.amount_due)}, ip=client_ip(request))
    db.commit()
    return ok(_serialize(bill))


@router.put("/{bill_id}")
def update_bill(bill_id: int, body: BillUpdateIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    bill = db.get(Bill, bill_id)
    if bill is None:
        raise HTTPException(status_code=404, detail="账单不存在")
    if bill.status not in ("unpaid", "partial") or bill.amount_received > 0:
        raise HTTPException(status_code=400, detail="只有未收款账单可以修改")
    before = {"amount_due": float(bill.amount_due), "due_date": str(bill.due_date), "remark": bill.remark}
    if body.amount_due is not None:
        if body.amount_due <= 0:
            raise HTTPException(status_code=400, detail="金额必须大于 0")
        bill.amount_due = body.amount_due
        # 综合账单：把调整差额写回明细的租金项，避免后续抄表同步用旧租金把调整冲回
        if bill.type == "rent":
            detail = dict(bill.detail or {})
            utility = sum(Decimal(str(detail.get(k) or 0)) for k in ("water", "electric", "gas", "fixed"))
            new_rent = q2(Decimal(str(bill.amount_due)) - utility)
            if new_rent >= 0:
                detail["rent"] = float(new_rent)
            else:
                detail["rent"] = 0.0
                detail["other"] = float(Decimal(str(detail.get("other") or 0)) + new_rent)
            bill.detail = detail
    if body.due_date is not None:
        bill.due_date = body.due_date
    if body.remark is not None:
        bill.remark = body.remark
    log_op(
        db,
        user.id,
        "账单",
        "修改",
        {
            "bill_no": bill.bill_no,
            "before": before,
            "after": {"amount_due": float(bill.amount_due), "due_date": str(bill.due_date), "remark": bill.remark},
        },
        ip=client_ip(request),
    )
    db.commit()
    return ok(_serialize(bill))


@router.post("/{bill_id}/void")
def void_bill(bill_id: int, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    bill = db.get(Bill, bill_id)
    if bill is None:
        raise HTTPException(status_code=404, detail="账单不存在")
    if bill.status == "voided":
        raise HTTPException(status_code=400, detail="账单已作废")
    if bill.amount_received > 0:
        raise HTTPException(status_code=400, detail="该账单已有收款记录，不能作废")
    bill.status = "voided"
    log_op(db, user.id, "账单", "作废", {"bill_no": bill.bill_no, "amount": float(bill.amount_due)}, ip=client_ip(request))
    db.commit()
    return ok(_serialize(bill))


@router.get("/export")
def export_bills(
    period: str | None = None,
    status: str | None = None,
    type: str | None = None,
    courtyard_id: int | None = None,
    room_id: int | None = None,
    lease_id: int | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    limit = overdue_before(db)
    query = _filtered_query(db, period, status, type, courtyard_id, room_id, lease_id, keyword, limit=limit)
    bills = query.order_by(Bill.due_date.desc(), Bill.id.desc()).limit(5000).all()

    wb = Workbook()
    ws = wb.active
    ws.title = "账单"
    ws.append(["账单编号", "院落", "房间", "租客", "类型", "账期", "应收金额", "已收金额", "状态", "应缴日", "收款时间", "备注"])
    for b in bills:
        room = b.room
        lease = b.lease
        tenant = lease.tenant if lease else None
        eff = _effective_status(b, limit)
        ws.append(
            [
                b.bill_no,
                room.courtyard.name if room and room.courtyard else "",
                room.room_no if room else "",
                tenant.name if tenant else "",
                _type_label(b),
                b.period or "",
                float(b.amount_due),
                float(b.amount_received),
                BILL_STATUS_LABELS.get(eff, eff),
                str(b.due_date),
                str(b.paid_at) if b.paid_at else "",
                b.remark or "",
            ]
        )
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"bills_{period or today().isoformat()}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/{bill_id}")
def bill_detail(bill_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    bill = (
        db.query(Bill)
        .options(
            joinedload(Bill.room),
            joinedload(Bill.room).joinedload(Room.courtyard),
            joinedload(Bill.lease).joinedload(Lease.tenant),
        )
        .filter(Bill.id == bill_id)
        .first()
    )
    if bill is None:
        raise HTTPException(status_code=404, detail="账单不存在")
    data = _serialize(bill, overdue_before(db))
    data["payments"] = [
        {
            "id": p.id,
            "amount": float(p.amount),
            "direction": p.direction or "in",
            "pay_method": p.pay_method,
            "pay_method_label": PAY_METHOD_LABELS.get(p.pay_method, p.pay_method),
            "paid_at": str(p.paid_at),
            "voucher_no": p.voucher_no,
        }
        for p in bill.payments
    ]
    return ok(data)


def _lock_bill(db: Session, bill_id: int) -> Bill:
    """取账单并加行锁：并发收款时先到先得，避免两笔同时通过「不超过剩余应缴」的校验。

    SQLite 不支持 FOR UPDATE，SQLAlchemy 会自动省略该子句（本地测试仍是单写模型，安全）。
    """
    bill = db.query(Bill).filter(Bill.id == bill_id).with_for_update().first()
    if bill is None:
        raise HTTPException(status_code=404, detail="账单不存在")
    return bill


@router.post("/{bill_id}/pay")
def pay(bill_id: int, body: PayIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if body.idempotency_key:
        existing = db.query(PaymentRecord).filter(PaymentRecord.idempotency_key == body.idempotency_key).first()
        if existing:
            fresh = db.get(Bill, existing.bill_id)
            return ok(
                {
                    "bill": _serialize(fresh, overdue_before(db)),
                    "payment": {"id": existing.id, "amount": float(existing.amount), "voucher_no": existing.voucher_no},
                    "duplicated": True,
                }
            )

    bill = _lock_bill(db, bill_id)
    if bill.status == "voided":
        raise HTTPException(status_code=400, detail="已作废账单不能收款")
    if bill.type == "deposit_refund":
        raise HTTPException(status_code=400, detail="押金退还请使用「登记退款」")
    remaining = Decimal(bill.amount_due) - Decimal(bill.amount_received)
    if remaining <= 0:
        raise HTTPException(status_code=400, detail="该账单已结清")

    amount = Decimal(body.amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="收款金额必须大于 0")
    if amount > remaining:
        raise HTTPException(status_code=400, detail=f"收款金额不能超过剩余应缴 {remaining}")

    paid_at = body.paid_at or now()
    record = PaymentRecord(
        bill_id=bill.id,
        amount=amount,
        pay_method=body.pay_method,
        direction="in",
        paid_at=paid_at,
        operator_id=user.id,
        voucher_no=next_no(db, "SJ"),
        idempotency_key=body.idempotency_key,
    )
    db.add(record)
    bill.amount_received = Decimal(bill.amount_received) + amount
    if bill.amount_received >= bill.amount_due:
        bill.status = "paid"
        bill.paid_at = paid_at
    else:
        bill.status = "partial"
    try:
        db.commit()
    except IntegrityError:
        # 幂等键并发撞车：另一个请求已入账，返回既有结果而不是报错
        db.rollback()
        existing = db.query(PaymentRecord).filter(PaymentRecord.idempotency_key == body.idempotency_key).first()
        if existing is None:
            raise
        fresh = db.get(Bill, bill_id)
        return ok(
            {
                "bill": _serialize(fresh, overdue_before(db)),
                "payment": {"id": existing.id, "amount": float(existing.amount), "voucher_no": existing.voucher_no},
                "duplicated": True,
            }
        )
    db.refresh(bill)
    log_op(
        db,
        user.id,
        "收款",
        "登记收款",
        {"bill_no": bill.bill_no, "amount": float(amount), "method": body.pay_method, "voucher_no": record.voucher_no},
        ip=client_ip(request),
    )
    db.commit()
    return ok(
        {
            "bill": _serialize(bill, overdue_before(db)),
            "payment": {"id": record.id, "amount": float(amount), "voucher_no": record.voucher_no},
        }
    )


@router.post("/{bill_id}/refund")
def refund(bill_id: int, body: RefundIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """登记押金退还：把退给租客的钱记成一笔 out 方向的流水并核销退款单。"""
    if body.idempotency_key:
        existing = db.query(PaymentRecord).filter(PaymentRecord.idempotency_key == body.idempotency_key).first()
        if existing:
            fresh = db.get(Bill, existing.bill_id)
            return ok(
                {
                    "bill": _serialize(fresh, overdue_before(db)),
                    "payment": {"id": existing.id, "amount": float(existing.amount)},
                    "duplicated": True,
                }
            )

    bill = _lock_bill(db, bill_id)
    if bill.type != "deposit_refund":
        raise HTTPException(status_code=400, detail="只有押金退还单可以登记退款")
    if bill.status == "voided":
        raise HTTPException(status_code=400, detail="该退款单已作废")
    remaining = Decimal(bill.amount_due) - Decimal(bill.amount_received)
    if remaining <= 0:
        raise HTTPException(status_code=400, detail="该押金已退还完毕")

    amount = q2(body.amount) if body.amount is not None else q2(remaining)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="退款金额必须大于 0")
    if amount > remaining:
        raise HTTPException(status_code=400, detail=f"退款金额不能超过待退 {remaining}")

    paid_at = body.paid_at or now()
    record = PaymentRecord(
        bill_id=bill.id,
        amount=amount,
        pay_method=body.pay_method,
        direction="out",
        paid_at=paid_at,
        operator_id=user.id,
        voucher_no=next_no(db, "TK"),
        idempotency_key=body.idempotency_key,
    )
    db.add(record)
    bill.amount_received = Decimal(bill.amount_received) + amount
    if bill.amount_received >= bill.amount_due:
        bill.status = "paid"
        bill.paid_at = paid_at
    else:
        bill.status = "partial"
    db.commit()
    db.refresh(bill)
    log_op(
        db,
        user.id,
        "收款",
        "登记退款",
        {"bill_no": bill.bill_no, "amount": float(amount), "method": body.pay_method, "voucher_no": record.voucher_no},
        ip=client_ip(request),
    )
    db.commit()
    return ok(
        {
            "bill": _serialize(bill, overdue_before(db)),
            "payment": {"id": record.id, "amount": float(amount), "voucher_no": record.voucher_no},
        }
    )
