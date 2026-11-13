from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.errors import (
    AppError,
    METER_BATCH_CONFLICT,
    METER_READING_DUPLICATE,
    METER_READING_NOT_FOUND,
    ROOM_NOT_FOUND,
)
from ...core.deps import get_current_user
from ...models.models import Lease, MeterReading, Room, WaterCharge
from ...schemas.schemas import PERIOD_PATTERN, MeterBatchIn, MeterReadingIn, MeterUpdateIn
from ...domain.periods import period_range
from ...core.response import ok, paginate
from ...services import locks, meter_chain, utility_billing, water_fee
from ...services.audit import client_ip, log_op
from ...services.lease_lifecycle import run_lease_write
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
        # 读数归属合同（段）：月中换租同月有两段，空置期为 null
        "lease_id": r.lease_id,
    }


@router.get("/sheet")
def meter_sheet(
    period: str = Query(pattern=PERIOD_PATTERN),
    courtyard_id: int | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    """抄表页数据：该账期在租房间 + 上次读数 + 当月已录读数（整页 3 次批量查询，避免 N+1）。"""
    start, end = period_range(period)
    leases = utility_billing.entry_leases(db, period, courtyard_id)
    if not leases:
        return ok([])

    room_ids = list({lease.room_id for lease in leases})
    lease_ids = [lease.id for lease in leases]

    # 当月已有读数：按段（合同）取。月中换租时新租客这一行只显示自己那段，
    # 上一任的退租终读不在这一行里，但会作为这一段的上次读数
    current_rows = (
        db.query(MeterReading)
        .filter(MeterReading.lease_id.in_(lease_ids), MeterReading.billing_month == period)
        .all()
    )
    current_map = {(r.lease_id, r.meter_type): r for r in current_rows}

    # 链上截至本账期的读数（含本月其他段，如上一任终读），按链顺序升序：
    # 本段还没录时，上次读数 = 本段归属日之前链上最后一条
    chain_rows = (
        db.query(MeterReading)
        .filter(MeterReading.room_id.in_(room_ids), MeterReading.billing_month <= period)
        .order_by(MeterReading.room_id, MeterReading.meter_type, MeterReading.billing_month,
                  MeterReading.reading_date, MeterReading.id)
        .all()
    )
    chain_map: dict[tuple[int, str], list[MeterReading]] = {}
    for r in chain_rows:
        chain_map.setdefault((r.room_id, r.meter_type), []).append(r)

    # 当月承载单已结清的合同（该段读数与水费锁定，口径归 utility_billing）
    paid_set = {lease_id for (lease_id, _p) in utility_billing.locked_keys(db, lease_ids, [period])}

    # 水费按人计（ADR-0010）：本账期的水费记录 + 当前大人/小孩单价（无记录时前端按 合同人数 × 单价 预填）
    water_map = {
        c.lease_id: c
        for c in db.query(WaterCharge).filter(WaterCharge.lease_id.in_(lease_ids), WaterCharge.billing_month == period)
    }
    water_prices = water_fee.prices(db)
    warning_contexts = utility_billing.reading_warning_contexts(db, leases, "electric", period)

    rows = []
    for lease in leases:
        room = lease.room
        # 本段起点：合同在本月的第一天（月中入住的从入住日起）
        seg_start = max(lease.start_date, start)
        # 本段不满一个月（月中入住，或合同在本月内到期）：水费不能按整月人数预填。月中换租的两段各按整月
        # 预填，同一间房本月就收了两整月水费（C-10）。到期待退租的人还住着，算满月
        seg_end = lease.end_date if lease.status != "expired" else end
        partial_month = seg_start > start or seg_end < end
        row = {
            "room_id": room.id,
            "lease_id": lease.id,
            "room_no": room.room_no,
            "courtyard_id": room.courtyard_id,
            "courtyard_name": room.courtyard.name if room.courtyard else None,
            "tenant_name": lease.tenant.name if lease.tenant else None,
            # 本段在本月的起始日：月中入住的 > 1 号，前端可据此提示「本月有上一任终读」
            "segment_start": seg_start.isoformat(),
            "water": _water_cell(lease, water_map.get(lease.id), current_map.get((lease.id, "water")),
                                 water_prices, paid_set, partial_month),
            "electric": _cell(room, lease, "electric", period, seg_start, current_map, chain_map, paid_set, warning_contexts.get(lease.id)),
        }
        rows.append(row)
    rows.sort(key=lambda r: (r["courtyard_name"] or "", r["room_no"], r["segment_start"]))
    return ok(rows)


def _water_cell(lease: Lease, charge: WaterCharge | None, legacy: MeterReading | None,
                prices: tuple[Decimal, Decimal], paid_set: set, partial_month: bool) -> dict:
    """抄表页的水费格：本账期水费记录（无记录各项为 null）+ 预填用的大人/小孩数与单价。

    `legacy_reading_id` / `legacy_amount`：该段的历史水表读数（迁移前录的），仍计入本账期
    水费（water_fee.utility_amounts），给前端提示用；新账期一般为 null。
    """
    return {
        "charge_id": charge.id if charge else None,
        "adults": charge.adults if charge else None,
        "children": charge.children if charge else None,
        "adult_price": float(charge.adult_price) if charge and charge.adult_price is not None else None,
        "child_price": float(charge.child_price) if charge and charge.child_price is not None else None,
        "amount": float(charge.amount) if charge else None,
        "mode": water_fee.mode_of(charge) if charge else None,
        "default_adults": lease.adults,
        "default_children": lease.children,
        "default_adult_price": float(prices[0]),
        "default_child_price": float(prices[1]),
        "locked": lease.id in paid_set,
        # 本段不满一个月：前端不按人数预填，留空让录入人按实际天数填金额
        "partial_month": partial_month,
        "legacy_reading_id": legacy.id if legacy else None,
        "legacy_amount": float(legacy.amount) if legacy and legacy.amount is not None else None,
    }


def _cell(room: Room, lease: Lease, mtype: str, period: str, seg_start: date,
          current_map: dict, chain_map: dict, paid_set: set, warning_context: dict | None) -> dict:
    current = current_map.get((lease.id, mtype))
    if current is not None:
        prev_value = current.previous_reading
    else:
        prev_value = None
        for r in chain_map.get((room.id, mtype), []):
            # 本月里只取本段开始之前的读数（上一任终读）；上月及更早的全取
            if r.billing_month < period or r.reading_date < seg_start:
                prev_value = r.reading
    return {
        "reading": float(current.reading) if current else None,
        "previous_reading": float(prev_value) if prev_value is not None else None,
        "usage": float(current.usage_amount) if current and current.usage_amount is not None else None,
        "amount": float(current.amount) if current and current.amount is not None else None,
        # 已有记录时下发**首次录入时冻结的快照价**，与 utility_billing.record_reading / update_reading
        # 改读数时用的单价保持一致；否则页面预览金额按当前价算、保存后账单按快照价算，对不上。
        # 无记录（本月首次录入）才用当前生效价。
        "unit_price": float(current.unit_price) if current else float(utility_billing.unit_price(room, mtype)),
        "reading_id": current.id if current else None,
        "locked": lease.id in paid_set,
        # 仅用于抄表页的非阻断核对提示；阈值由 utility_billing 统一计算，前端不重推口径。
        "usage_warning_context": warning_context,
        "usage_warning": utility_billing.reading_warning_for_context(current, warning_context),
    }


@router.post("/batch")
def batch_create(body: MeterBatchIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    return run_lease_write(db, lambda: _batch_create(body, request, db, user))


def _batch_create(body: MeterBatchIn, request: Request, db: Session, user):
    # 同一批次内同一房间同一表（同一段）只允许一条，重复行会在唯一约束上炸 500，先给出明确 400
    seen = set()
    for item in body.items:
        # 先按读数日期解析合同段，再做批次重复检查。只用请求里的 lease_id
        # 会把同房同表、不同日期的两段自动归属读数都视成 (room, meter, None)
        # 的重复项，月中换租无法在一批提交。
        room = db.get(Room, item.room_id)
        resolved_lease_id = item.lease_id
        if room is not None:
            try:
                resolved_lease_id = utility_billing.resolve_lease(
                    db, room, body.period, item.reading_date or today(), item.lease_id
                )
            except HTTPException:
                # 归属错误由下面逐行处理；这里保留请求里的合同 id，避免把两条
                # 本来各自非法的行误判成同一段后遮掉原始错误。
                resolved_lease_id = item.lease_id
        key = (item.room_id, item.meter_type, resolved_lease_id)
        if key in seen:
            raise AppError(400, "批量提交中存在同一房间同一表的多条读数，请合并为一条", METER_BATCH_CONFLICT)
        seen.add(key)
    # 水费按人计（ADR-0010）：新录水表读数整批拒绝（前端不再提交水表；改历史水表读数仍放行）
    for item in body.items:
        if item.meter_type != "water":
            continue
        room = db.get(Room, item.room_id)
        seg = None
        if room is not None:
            on_date = item.reading_date or today()
            try:
                seg_lease = utility_billing.resolve_lease(db, room, body.period, on_date, item.lease_id)
            except HTTPException:
                seg_lease = item.lease_id
            seg = meter_chain.segment(db, room.id, "water", body.period, seg_lease)
        utility_billing.reject_new_water_reading(seg)
    # 批量保存的核对参考一次性取出；不要在每条读数成功后各查一次合同与历史链。
    resolved_lease_ids = set()
    for item in body.items:
        room = db.get(Room, item.room_id)
        if room is None:
            continue
        try:
            resolved = utility_billing.resolve_lease(db, room, body.period, item.reading_date or today(), item.lease_id)
        except HTTPException:
            resolved = item.lease_id
        if resolved is not None:
            resolved_lease_ids.add(resolved)
    warning_leases = db.query(Lease).filter(Lease.id.in_(resolved_lease_ids)).all() if resolved_lease_ids else []
    warning_contexts = utility_billing.reading_warning_contexts(db, warning_leases, "electric", body.period)
    created, updated, errors, warnings = 0, 0, [], []
    for item in body.items:
        room = db.get(Room, item.room_id)
        if room is None:
            errors.append({"room_id": item.room_id, "lease_id": item.lease_id, "meter_type": item.meter_type, "error": "房间不存在"})
            continue
        reading_date = item.reading_date or today()
        # 错误条目带上这行的段（合同）：月中换租同房同表有两行，前端按它标记是哪一段失败。
        # 先取请求里指定的；没指定就用自动判出的归属，判不出（空置期）为 null
        seg_lease = item.lease_id
        # 整批在合同写锁里（run_lease_write），每条各自按 房间 → 合同 → 账单 取锁
        locks.new_round(db)
        try:
            seg_lease = utility_billing.resolve_lease(db, room, body.period, reading_date, item.lease_id)
            # 每行一个 savepoint：某行在改完读数之后才被拒（如下月已结清、应收低于已收），
            # 不回滚的话下面的 commit 会把这行改了一半的读数一起提交
            with db.begin_nested():
                record, action = utility_billing.record_reading(
                    db, room, item.meter_type, body.period, item.reading, reading_date, user.id, seg_lease
                )
            if action == "created":
                created += 1
            else:
                updated += 1
            warning = utility_billing.reading_warning_for_context(record, warning_contexts.get(seg_lease))
            if warning:
                warnings.append({
                    "room_id": item.room_id,
                    "room_no": room.room_no,
                    "lease_id": seg_lease,
                    "meter_type": item.meter_type,
                    **warning,
                })
        except HTTPException as e:
            errors.append({
                "room_id": item.room_id, "room_no": room.room_no, "lease_id": seg_lease,
                "meter_type": item.meter_type, "error": e.detail,
            })
    log_op(db, user.id, "抄表", "批量录入", {"period": body.period, "created": created, "updated": updated, "errors": len(errors)}, ip=client_ip(request))
    db.commit()
    return ok({"period": body.period, "created": created, "updated": updated, "errors": errors, "warnings": warnings})


@router.post("")
def create_reading(body: MeterReadingIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    return run_lease_write(db, lambda: _create_reading(body, request, db, user))


def _create_reading(body: MeterReadingIn, request: Request, db: Session, user):
    room = db.get(Room, body.room_id)
    if room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
    period = body.billing_month or (body.reading_date or today()).strftime("%Y-%m")
    reading_date = body.reading_date or today()
    # 「已录过」按段判：月中换租时上一任的退租终读不挡新租客录自己那段
    seg_lease = utility_billing.resolve_lease(db, room, period, reading_date, body.lease_id)
    if body.meter_type == "water":
        # 单条录入只能是新录，水表一律拒绝；改历史水表读数走 PUT
        utility_billing.reject_new_water_reading(None)
    if meter_chain.segment(db, room.id, body.meter_type, period, seg_lease) is not None:
        raise AppError(400, "该房间当月已录入此表读数，请使用修改功能", METER_READING_DUPLICATE)
    record, _ = utility_billing.record_reading(
        db, room, body.meter_type, period, body.reading, reading_date, user.id, seg_lease,
        reject_existing=True,
    )
    log_op(db, user.id, "抄表", "录入", {"room_no": room.room_no, "meter_type": body.meter_type, "period": period, "reading": float(body.reading)}, ip=client_ip(request))
    db.commit()
    db.refresh(record)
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
    result = paginate(
        query.order_by(MeterReading.billing_month.desc(), MeterReading.reading_date.desc(), MeterReading.id.desc()),
        page, page_size,
    )
    result["items"] = [_serialize(r) for r in result["items"]]
    return ok(result)


@router.put("/{reading_id}")
def update_reading(reading_id: int, body: MeterUpdateIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    return run_lease_write(db, lambda: _update_reading(reading_id, body, request, db, user))


def _update_reading(reading_id: int, body: MeterUpdateIn, request: Request, db: Session, user):
    record = db.get(MeterReading, reading_id)
    if record is None:
        raise AppError(404, "抄表记录不存在", METER_READING_NOT_FOUND)
    room = db.get(Room, record.room_id)
    if room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
    # 改读数只改数值：读数日期与录入人保持原样（与原先口径一致）
    utility_billing.update_reading(db, record, body.reading)
    log_op(db, user.id, "抄表", "修改读数", {"id": record.id, "room_no": room.room_no, "new_reading": float(body.reading)}, ip=client_ip(request))
    db.commit()
    return ok(_serialize(record))
