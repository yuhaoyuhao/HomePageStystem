from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.errors import (
    AppError,
    METER_BATCH_CONFLICT,
    METER_READING_BELOW_LAST,
    METER_READING_DUPLICATE,
    METER_READING_LOCKED,
    METER_READING_NOT_FOUND,
    ROOM_NOT_FOUND,
)
from ...core.deps import get_current_user
from ...models.models import Bill, Lease, MeterReading, Room
from ...schemas.schemas import PERIOD_PATTERN, MeterBatchIn, MeterReadingIn, MeterUpdateIn
from ...domain import bill_kind
from ...services.bill_service import period_range, sync_combined_bill_after_reading, unit_price
from ...core.response import ok, paginate
from ...domain.enums import OCCUPYING_LEASE_STATUSES
from ...services.audit import client_ip, log_op
from ...utils.timez import today

router = APIRouter(prefix="/meter-readings", tags=["抄表"])


def _serialize(r: MeterReading, courtyard_name: str | None = None, room_no: str | None = None, tenant_name: str | None = None) -> dict:
    return {
        "id": r.id,
        "room_id": r.room_id,
        "room_no": room_no or (r.room.room_no if r.room else None),
        "courtyard_name": courtyard_name,
        "tenant_name": tenant_name,
        "meter_type": r.meter_type,
        "reading": float(r.reading),
        "previous_reading": float(r.previous_reading) if r.previous_reading is not None else None,
        "usage_amount": float(r.usage_amount) if r.usage_amount is not None else None,
        "unit_price": float(r.unit_price),
        "amount": float(r.amount) if r.amount is not None else None,
        "reading_date": str(r.reading_date),
        "billing_month": r.billing_month,
    }


def _latest_previous(db: Session, room_id: int, mtype: str, period: str, before_date: date | None = None):
    query = db.query(MeterReading).filter(
        MeterReading.room_id == room_id,
        MeterReading.meter_type == mtype,
        MeterReading.billing_month < period,
    )
    row = query.order_by(MeterReading.billing_month.desc(), MeterReading.id.desc()).first()
    if row is None and before_date is not None:
        # 同月早些时候的记录也作为上次读数
        row = (
            db.query(MeterReading)
            .filter(
                MeterReading.room_id == room_id,
                MeterReading.meter_type == mtype,
                MeterReading.billing_month == period,
                MeterReading.reading_date < before_date,
            )
            .order_by(MeterReading.id.desc())
            .first()
        )
    return row


def _bill_locked(db: Session, room_id: int, mtype: str, period: str) -> bool:
    """承载当月水电的账单（月付=综合租金账单，非月付=utility 账单）已结清即锁定读数。"""
    return (
        db.query(Bill)
        .filter(
            Bill.room_id == room_id,
            Bill.period == period,
            Bill.type.in_(bill_kind.UTILITY_CARRIER_CODES),
            Bill.status == "paid",
        )
        .first()
        is not None
    )


def _upsert_reading(db: Session, room: Room, mtype: str, period: str, value: Decimal, reading_date: date, operator_id: int) -> tuple[MeterReading, str]:
    """写入或更新读数并重算金额；返回 (记录, 动作 created/updated)。"""
    existing = (
        db.query(MeterReading)
        .filter(MeterReading.room_id == room.id, MeterReading.meter_type == mtype, MeterReading.billing_month == period)
        .first()
    )
    prev = _latest_previous(db, room.id, mtype, period, reading_date)
    prev_value = prev.reading if prev else None
    usage = (Decimal(value) - prev_value) if prev_value is not None else None
    if usage is not None and usage < 0:
        raise AppError(400, f"{room.room_no} 的本次读数不能小于上次读数（{prev_value}）", METER_READING_BELOW_LAST)
    price = unit_price(room, mtype)
    amount = (Decimal(usage) * price).quantize(Decimal("0.01")) if usage is not None else None

    if existing:
        if _bill_locked(db, room.id, mtype, period):
            raise AppError(400, f"{room.room_no} 的{'水' if mtype == 'water' else '电'}表当月账单已结清，不能修改读数", METER_READING_LOCKED)
        existing.reading = value
        existing.previous_reading = prev_value
        existing.usage_amount = usage
        # 单价保持首次录入时的快照，修改读数不随当前调价变化（与流水页修改口径一致）
        amount = (Decimal(usage) * existing.unit_price).quantize(Decimal("0.01")) if usage is not None else None
        existing.amount = amount
        existing.reading_date = reading_date
        existing.operator_id = operator_id
        record, action = existing, "updated"
    else:
        record = MeterReading(
            room_id=room.id,
            meter_type=mtype,
            reading=value,
            previous_reading=prev_value,
            usage_amount=usage,
            unit_price=price,
            amount=amount,
            reading_date=reading_date,
            billing_month=period,
            operator_id=operator_id,
        )
        db.add(record)
        action = "created"

    # 读数变化 → 同步当月未结清综合账单的水电部分
    # session 是 autoflush=False，先 flush 让本次（尚未提交的）读数对 sync 的查询可见
    db.flush()
    sync_combined_bill_after_reading(db, room.id, period)
    return record, action


@router.get("/sheet")
def meter_sheet(
    period: str = Query(pattern=PERIOD_PATTERN),
    courtyard_id: int | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    """抄表页数据：该账期在租房间 + 上次读数 + 当月已录读数（整页 3 次批量查询，避免 N+1）。"""
    start, end = period_range(period)
    query = (
        db.query(Lease)
        .options(joinedload(Lease.room).joinedload(Room.courtyard), joinedload(Lease.tenant))
        .filter(Lease.status.in_(OCCUPYING_LEASE_STATUSES), Lease.start_date <= end, Lease.end_date >= start)
    )
    if courtyard_id:
        query = query.filter(Lease.room.has(Room.courtyard_id == courtyard_id))
    leases = query.all()
    if not leases:
        return ok([])

    room_ids = [lease.room_id for lease in leases]

    # 当月已有读数
    current_rows = (
        db.query(MeterReading)
        .filter(MeterReading.room_id.in_(room_ids), MeterReading.billing_month == period)
        .all()
    )
    current_map = {(r.room_id, r.meter_type): r for r in current_rows}

    # 各房间各表最近一次历史读数（账期之前，按月升序取末条）
    prev_rows = (
        db.query(MeterReading)
        .filter(MeterReading.room_id.in_(room_ids), MeterReading.billing_month < period)
        .order_by(MeterReading.room_id, MeterReading.meter_type, MeterReading.billing_month)
        .all()
    )
    prev_map = {}
    for r in prev_rows:
        prev_map[(r.room_id, r.meter_type)] = r

    # 当月已结清综合账单的房间（结算完成 → 读数锁定）
    paid_rows = (
        db.query(Bill.room_id)
        .filter(
            Bill.room_id.in_(room_ids),
            Bill.period == period,
            Bill.type.in_(bill_kind.UTILITY_CARRIER_CODES),
            Bill.status == "paid",
        )
        .all()
    )
    paid_set = {row[0] for row in paid_rows}

    rows = []
    for lease in leases:
        room = lease.room
        row = {
            "room_id": room.id,
            "lease_id": lease.id,
            "room_no": room.room_no,
            "courtyard_id": room.courtyard_id,
            "courtyard_name": room.courtyard.name if room.courtyard else None,
            "tenant_name": lease.tenant.name if lease.tenant else None,
            "water": _cell(room, "water", current_map, prev_map, paid_set),
            "electric": _cell(room, "electric", current_map, prev_map, paid_set),
        }
        rows.append(row)
    rows.sort(key=lambda r: (r["courtyard_name"] or "", r["room_no"]))
    return ok(rows)


def _cell(room: Room, mtype: str, current_map: dict, prev_map: dict, paid_set: set) -> dict:
    current = current_map.get((room.id, mtype))
    prev = prev_map.get((room.id, mtype))
    return {
        "reading": float(current.reading) if current else None,
        "previous_reading": float(prev.reading) if prev else None,
        "usage": float(current.usage_amount) if current and current.usage_amount is not None else None,
        "amount": float(current.amount) if current and current.amount is not None else None,
        "unit_price": float(unit_price(room, mtype)),
        "reading_id": current.id if current else None,
        "locked": room.id in paid_set,
    }


@router.post("/batch")
def batch_create(body: MeterBatchIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    # 同一批次内同一房间同一表只允许一条，重复行会在唯一约束上炸 500，先给出明确 400
    seen = set()
    for item in body.items:
        key = (item.room_id, item.meter_type)
        if key in seen:
            raise AppError(400, "批量提交中存在同一房间同一表的多条读数，请合并为一条", METER_BATCH_CONFLICT)
        seen.add(key)
    created, updated, errors = 0, 0, []
    for item in body.items:
        room = db.get(Room, item.room_id)
        if room is None:
            errors.append({"room_id": item.room_id, "meter_type": item.meter_type, "error": "房间不存在"})
            continue
        reading_date = item.reading_date or today()
        try:
            _, action = _upsert_reading(db, room, item.meter_type, body.period, item.reading, reading_date, user.id)
            if action == "created":
                created += 1
            else:
                updated += 1
        except HTTPException as e:
            errors.append({"room_id": item.room_id, "room_no": room.room_no, "meter_type": item.meter_type, "error": e.detail})
    db.commit()
    log_op(db, user.id, "抄表", "批量录入", {"period": body.period, "created": created, "updated": updated, "errors": len(errors)}, ip=client_ip(request))
    db.commit()
    return ok({"period": body.period, "created": created, "updated": updated, "errors": errors})


@router.post("")
def create_reading(body: MeterReadingIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    room = db.get(Room, body.room_id)
    if room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
    period = body.billing_month or (body.reading_date or today()).strftime("%Y-%m")
    reading_date = body.reading_date or today()
    exists = (
        db.query(MeterReading)
        .filter(
            MeterReading.room_id == room.id,
            MeterReading.meter_type == body.meter_type,
            MeterReading.billing_month == period,
        )
        .first()
    )
    if exists:
        raise AppError(400, "该房间当月已录入此表读数，请使用修改功能", METER_READING_DUPLICATE)
    record, _ = _upsert_reading(db, room, body.meter_type, period, body.reading, reading_date, user.id)
    db.commit()
    db.refresh(record)
    log_op(db, user.id, "抄表", "录入", {"room_no": room.room_no, "meter_type": body.meter_type, "period": period, "reading": float(body.reading)}, ip=client_ip(request))
    db.commit()
    return ok(_serialize(record))


@router.get("")
def list_readings(
    page: int = 1,
    page_size: int = 20,
    period: str | None = None,
    courtyard_id: int | None = None,
    room_id: int | None = None,
    meter_type: str | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    query = (
        db.query(MeterReading)
        .options(joinedload(MeterReading.room).joinedload(Room.courtyard))
    )
    if period:
        query = query.filter(MeterReading.billing_month == period)
    if courtyard_id:
        query = query.filter(MeterReading.room.has(Room.courtyard_id == courtyard_id))
    if room_id:
        query = query.filter(MeterReading.room_id == room_id)
    if meter_type:
        query = query.filter(MeterReading.meter_type == meter_type)
    result = paginate(query.order_by(MeterReading.billing_month.desc(), MeterReading.id.desc()), page, page_size)
    result["items"] = [_serialize(r) for r in result["items"]]
    return ok(result)


@router.put("/{reading_id}")
def update_reading(reading_id: int, body: MeterUpdateIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    record = db.get(MeterReading, reading_id)
    if record is None:
        raise AppError(404, "抄表记录不存在", METER_READING_NOT_FOUND)
    room = db.get(Room, record.room_id)
    if room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
    if _bill_locked(db, record.room_id, record.meter_type, record.billing_month):
        raise AppError(400, "该账单已结清，不能修改读数", METER_READING_LOCKED)
    prev = _latest_previous(db, record.room_id, record.meter_type, record.billing_month, record.reading_date)
    prev_value = prev.reading if prev else None
    usage = (body.reading - prev_value) if prev_value is not None else None
    if usage is not None and usage < 0:
        raise AppError(400, f"本次读数不能小于上次读数（{prev_value}）", METER_READING_BELOW_LAST)
    record.reading = body.reading
    record.previous_reading = prev_value
    record.usage_amount = usage
    amount = (Decimal(usage) * record.unit_price).quantize(Decimal("0.01")) if usage is not None else None
    record.amount = amount
    # 读数变化 → 同步当月未结清综合账单的水电部分
    sync_combined_bill_after_reading(db, record.room_id, record.billing_month)
    log_op(db, user.id, "抄表", "修改读数", {"id": record.id, "room_no": room.room_no, "new_reading": float(body.reading)}, ip=client_ip(request))
    db.commit()
    return ok(_serialize(record))
