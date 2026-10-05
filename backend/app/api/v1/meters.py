from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.errors import (
    AMOUNT_OVER_LIMIT,
    AppError,
    METER_BATCH_CONFLICT,
    METER_READING_ABOVE_NEXT,
    METER_READING_BELOW_LAST,
    METER_READING_DUPLICATE,
    METER_READING_LEASE_MISMATCH,
    METER_READING_LOCKED,
    METER_READING_NEXT_LOCKED,
    METER_READING_NOT_FOUND,
    ROOM_NOT_FOUND,
    WATER_READING_RETIRED,
)
from ...core.deps import get_current_user
from ...models.models import Bill, Lease, MeterReading, Room, WaterCharge
from ...schemas.schemas import PERIOD_PATTERN, MeterBatchIn, MeterReadingIn, MeterUpdateIn
from ...domain import bill_kind, limits
from ...domain.charges import q2
from ...domain.periods import period_range
from ...services.bill_service import (
    sync_combined_bill_after_reading,
    unit_price,
    utility_carrier_bills,
)
from ...core.response import ok, paginate
from ...domain.enums import OCCUPYING_LEASE_STATUSES
from ...services import meter_chain, water_fee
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
        # 读数归属合同（段）：月中换租同月有两段，空置期为 null
        "lease_id": r.lease_id,
    }


def _meter_label(mtype: str) -> str:
    return "水" if mtype == "water" else "电"


def _usage_amount(prev_value: Decimal | None, value: Decimal, price: Decimal) -> tuple[Decimal | None, Decimal | None]:
    """(用量, 金额)。没有上次读数的首条记录不计费。

    q2 而不是裸 quantize：quantize 默认 ROUND_HALF_EVEN，与全局金额口径
    （charges.q2 的 ROUND_HALF_UP）差一分钱——1.25 × 0.10 = 0.125 会记成 0.12
    """
    if prev_value is None:
        return None, None
    usage = Decimal(value) - Decimal(prev_value)
    return usage, q2(usage * Decimal(price))


def _check_amount(room: Room, label: str, amount: Decimal | None) -> None:
    """用量 × 单价超过金额列 DECIMAL(10,2) 上限 → 400（U-16）。

    读数列是 DECIMAL(12,2)、金额列是 (10,2)：读数跨度极大时读数放得下、金额放不下，
    以前直接落库 DataError 1264 → 500。
    """
    if amount is not None and amount > limits.MONEY_MAX:
        raise AppError(
            400,
            f"{room.room_no} 的{label}费 {amount} 超过金额上限 {limits.MONEY_MAX}，请核对读数",
            AMOUNT_OVER_LIMIT,
        )


def _bill_locked(db: Session, room_id: int, period: str, lease_id: int | None) -> bool:
    """读数归属合同当月承载水电的账单已结清即锁定读数。

    承载判定用 bill_service.utility_carrier_bills（月付综合单，含退租结算单）。
    按合同判：月中换租时上一任的结算单结清了，不能连带锁住新租客那一段。
    空置期读数（无归属合同）不进任何账单，不锁。
    """
    if lease_id is None:
        return False
    return bool(utility_carrier_bills(db, room_id, period, lease_id, ("paid",)))


def _save_reading(
    db: Session,
    room: Room,
    mtype: str,
    period: str,
    value: Decimal,
    *,
    record: MeterReading | None,
    lease_id: int | None,
    reading_date: date | None,
    operator_id: int | None,
) -> MeterReading:
    """新增/修改读数的唯一写路径，连带重算链上**下一条**读数并同步两段的承载账单。

    读数是一条链（顺序见 meter_chain）：下一条的「上次读数」就是这一条的本次读数。
    改/补中间一条而不联动下一条，同一段用量会在两个月里各算一次（7/8/9 月 90/100/150，
    8 月改成 120 后 9 月仍按 100 起算，多收 20 吨）。所以：

    - 本次读数必须落在 [上一条, 下一条] 之间
    - 本段或下一条所属段的承载账单已结清 → 拒绝（读数锁定）
    - 部分收款的承载单，改后应收低于已收 → 由 sync 拒绝（不吞多缴）

    收费按段：只同步读数归属合同（lease_id）的承载单。
    调用方负责事务：任一步抛错都要整笔回滚（批量录入用 savepoint）。
    """
    if record is None and mtype == "water":
        # 水费按人计（ADR-0010）：不再新录水表读数。历史水表读数仍可改（record 不为空）
        raise AppError(400, "水费已改为按人数计，请在水费栏录入", WATER_READING_RETIRED)
    label = _meter_label(mtype)
    # 读数统一两位小数（U-15）：schemas 已量化，这里兜底——金额、用量、落库读数用同一个值
    value = q2(value)
    when = reading_date if reading_date is not None else record.reading_date
    prev, nxt = meter_chain.neighbors(db, room.id, mtype, period, when, exclude_id=record.id if record else None)
    prev_value = prev.reading if prev else None
    if prev_value is not None and Decimal(value) < prev_value:
        raise AppError(400, f"{room.room_no} 的本次读数不能小于上次读数（{prev_value}）", METER_READING_BELOW_LAST)
    if nxt is not None and Decimal(value) > nxt.reading:
        raise AppError(
            400,
            f"{room.room_no} 的本次读数不能大于 {nxt.billing_month}（{nxt.reading_date}）的{label}表读数（{nxt.reading}）",
            METER_READING_ABOVE_NEXT,
        )

    price = record.unit_price if record is not None else unit_price(room, mtype)
    usage, amount = _usage_amount(prev_value, value, price)
    _check_amount(room, label, amount)
    # 本段承载单已结清：改读数锁定；补录一条会计费的新读数同样无处入账（只会静默漏收）
    if (record is not None or amount is not None) and _bill_locked(db, room.id, period, lease_id):
        raise AppError(400, f"{room.room_no} 的{label}表 {period} 账单已结清，不能修改读数", METER_READING_LOCKED)
    cascade = nxt is not None and nxt.previous_reading != Decimal(value)
    if cascade and _bill_locked(db, room.id, nxt.billing_month, nxt.lease_id):
        raise AppError(
            400,
            f"{room.room_no} 的{label}表 {nxt.billing_month}（{nxt.reading_date}）读数以本条为上次读数，"
            f"该段账单已结清，不能再修改本条读数",
            METER_READING_NEXT_LOCKED,
        )

    if record is None:
        record = MeterReading(
            room_id=room.id,
            meter_type=mtype,
            lease_id=lease_id,
            unit_price=price,  # 单价快照：首次录入时冻结，后续改读数不随调价变化
            billing_month=period,
        )
        db.add(record)
    record.reading = value
    record.previous_reading = prev_value
    record.usage_amount = usage
    record.amount = amount
    if reading_date is not None:
        record.reading_date = reading_date
    if operator_id is not None:
        record.operator_id = operator_id

    if cascade:
        nxt.previous_reading = Decimal(value)
        nxt.usage_amount, nxt.amount = _usage_amount(Decimal(value), nxt.reading, nxt.unit_price)
        _check_amount(room, label, nxt.amount)

    # session 是 autoflush=False，先 flush 让本次（尚未提交的）读数对 sync 的查询可见
    db.flush()
    sync_combined_bill_after_reading(db, room.id, period, record.lease_id)
    if cascade:
        sync_combined_bill_after_reading(db, room.id, nxt.billing_month, nxt.lease_id)
    return record


def _resolve_lease(db: Session, room: Room, period: str, reading_date: date | None, lease_id: int | None) -> int | None:
    """这条读数归属哪份合同（段）。没指定就按归属日自动判；指定了要校验确实是这段。"""
    on = meter_chain.attribution_date(period, reading_date)
    if lease_id is None:
        lease = meter_chain.covering_lease(db, room.id, on)
        return lease.id if lease else None
    lease = db.get(Lease, lease_id)
    if lease is None or lease.room_id != room.id:
        raise AppError(400, f"合同不属于房间 {room.room_no}", METER_READING_LEASE_MISMATCH)
    if not meter_chain.covers(lease, on):
        raise AppError(
            400,
            f"{room.room_no} 的读数日期 {on} 不在合同 {lease.lease_no} 的占用期内，请填写该合同期内的读数日期",
            METER_READING_LEASE_MISMATCH,
        )
    return lease.id


def _upsert_reading(
    db: Session, room: Room, mtype: str, period: str, value: Decimal, reading_date: date, operator_id: int,
    lease_id: int | None = None,
) -> tuple[MeterReading, str]:
    """写入或更新**该段**读数并重算金额；返回 (记录, 动作 created/updated)。"""
    seg_lease = _resolve_lease(db, room, period, reading_date, lease_id)
    existing = meter_chain.segment(db, room.id, mtype, period, seg_lease)
    record = _save_reading(
        db, room, mtype, period, value,
        record=existing, lease_id=seg_lease, reading_date=reading_date, operator_id=operator_id,
    )
    return record, ("updated" if existing else "created")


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

    # 当月承载单已结清的合同（结算完成 → 该段读数锁定）
    paid_rows = (
        db.query(Bill.lease_id)
        .filter(
            Bill.lease_id.in_(lease_ids),
            Bill.period == period,
            Bill.type.in_(bill_kind.UTILITY_CARRIER_CODES),
            Bill.status == "paid",
        )
        .all()
    )
    paid_set = {lease_id for (lease_id,) in paid_rows}

    # 水费按人计（ADR-0010）：本账期的水费记录 + 当前大人/小孩单价（无记录时前端按 合同人数 × 单价 预填）
    water_map = {
        c.lease_id: c
        for c in db.query(WaterCharge).filter(WaterCharge.lease_id.in_(lease_ids), WaterCharge.billing_month == period)
    }
    water_prices = water_fee.prices(db)

    rows = []
    for lease in leases:
        room = lease.room
        # 本段起点：合同在本月的第一天（月中入住的从入住日起）
        seg_start = max(lease.start_date, start)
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
                                 water_prices, paid_set),
            "electric": _cell(room, lease, "electric", period, seg_start, current_map, chain_map, paid_set),
        }
        rows.append(row)
    rows.sort(key=lambda r: (r["courtyard_name"] or "", r["room_no"], r["segment_start"]))
    return ok(rows)


def _water_cell(lease: Lease, charge: WaterCharge | None, legacy: MeterReading | None,
                prices: tuple[Decimal, Decimal], paid_set: set) -> dict:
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
        "legacy_reading_id": legacy.id if legacy else None,
        "legacy_amount": float(legacy.amount) if legacy and legacy.amount is not None else None,
    }


def _cell(room: Room, lease: Lease, mtype: str, period: str, seg_start: date,
          current_map: dict, chain_map: dict, paid_set: set) -> dict:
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
        # 已有记录时下发**首次录入时冻结的快照价**，与 _upsert_reading / update_reading
        # 改读数时用的单价保持一致；否则页面预览金额按当前价算、保存后账单按快照价算，对不上。
        # 无记录（本月首次录入）才用当前生效价。
        "unit_price": float(current.unit_price) if current else float(unit_price(room, mtype)),
        "reading_id": current.id if current else None,
        "locked": lease.id in paid_set,
    }


@router.post("/batch")
def batch_create(body: MeterBatchIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    # 同一批次内同一房间同一表（同一段）只允许一条，重复行会在唯一约束上炸 500，先给出明确 400
    seen = set()
    for item in body.items:
        key = (item.room_id, item.meter_type, item.lease_id)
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
                seg_lease = _resolve_lease(db, room, body.period, on_date, item.lease_id)
            except HTTPException:
                seg_lease = item.lease_id
            seg = meter_chain.segment(db, room.id, "water", body.period, seg_lease)
        if seg is None:
            raise AppError(400, "水费已改为按人数计，请在水费栏录入", WATER_READING_RETIRED)
    created, updated, errors = 0, 0, []
    for item in body.items:
        room = db.get(Room, item.room_id)
        if room is None:
            errors.append({"room_id": item.room_id, "lease_id": item.lease_id, "meter_type": item.meter_type, "error": "房间不存在"})
            continue
        reading_date = item.reading_date or today()
        # 错误条目带上这行的段（合同）：月中换租同房同表有两行，前端按它标记是哪一段失败。
        # 先取请求里指定的；没指定就用自动判出的归属，判不出（空置期）为 null
        seg_lease = item.lease_id
        try:
            seg_lease = _resolve_lease(db, room, body.period, reading_date, item.lease_id)
            # 每行一个 savepoint：某行在改完读数之后才被拒（如下月已结清、应收低于已收），
            # 不回滚的话下面的 commit 会把这行改了一半的读数一起提交
            with db.begin_nested():
                _, action = _upsert_reading(
                    db, room, item.meter_type, body.period, item.reading, reading_date, user.id, seg_lease
                )
            if action == "created":
                created += 1
            else:
                updated += 1
        except HTTPException as e:
            errors.append({
                "room_id": item.room_id, "room_no": room.room_no, "lease_id": seg_lease,
                "meter_type": item.meter_type, "error": e.detail,
            })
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
    # 「已录过」按段判：月中换租时上一任的退租终读不挡新租客录自己那段
    seg_lease = _resolve_lease(db, room, period, reading_date, body.lease_id)
    if body.meter_type == "water":
        # 水费按人计（ADR-0010）：单条录入只能是新录，一律拒绝；改历史水表读数走 PUT
        raise AppError(400, "水费已改为按人数计，请在水费栏录入", WATER_READING_RETIRED)
    if meter_chain.segment(db, room.id, body.meter_type, period, seg_lease) is not None:
        raise AppError(400, "该房间当月已录入此表读数，请使用修改功能", METER_READING_DUPLICATE)
    record, _ = _upsert_reading(db, room, body.meter_type, period, body.reading, reading_date, user.id, seg_lease)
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
    result = paginate(
        query.order_by(MeterReading.billing_month.desc(), MeterReading.reading_date.desc(), MeterReading.id.desc()),
        page, page_size,
    )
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
    # 改读数只改数值：读数日期与录入人保持原样（与原先口径一致）
    _save_reading(
        db, room, record.meter_type, record.billing_month, body.reading,
        record=record, lease_id=record.lease_id, reading_date=None, operator_id=None,
    )
    log_op(db, user.id, "抄表", "修改读数", {"id": record.id, "room_no": room.room_no, "new_reading": float(body.reading)}, ip=client_ip(request))
    db.commit()
    return ok(_serialize(record))
