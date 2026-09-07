"""核心账务逻辑：账单生成、押金收退、退租结算、逾期账龄。

账单形态说明
------------
* 月付合同：一张 type=rent 的综合账单 = 租金 + 当月水电 + 固定费用（历史行为，保持不变）。
* 季付/半年付/年付：租金按周期出一张 type=rent（覆盖多个月），
  水电与固定费用仍按月结算，单独出一张 type=utility。
  ——水电只有月末抄表后才知道金额，不可能随季度租金提前收取。
* 押金：签约时出 type=deposit 账单走正常收款；退租应退部分出 type=deposit_refund，
  房东实际退款后核销。押金是负债不是收入，所有收入口径都排除这两类。
"""
import calendar
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from fastapi import HTTPException
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from ..models.models import Bill, Lease, MeterReading, Room
from ..utils.seq import next_no
from ..utils.timez import today
from .common import LIVE_LEASE_STATUSES, OCCUPYING_LEASE_STATUSES, grace_days, overdue_before

# 可办理退租结算的合同状态：到期未续约的也必须能走结算，否则押金退不了、超期租金收不到
CHECKOUTABLE_STATUSES = OCCUPYING_LEASE_STATUSES

CYCLE_MONTHS = {"monthly": 1, "quarterly": 3, "semiyearly": 6, "yearly": 12}
CYCLE_LABELS = {"monthly": "月付", "quarterly": "季付", "semiyearly": "半年付", "yearly": "年付"}

# 押金类账单不计入经营收入（它是押在手里的负债）
NON_INCOME_TYPES = ["deposit", "deposit_refund"]
# 承载「当月水电 + 固定费用」的账单类型
UTILITY_CARRIER_TYPES = ["rent", "utility"]


def period_range(period: str) -> tuple[date, date]:
    y, m = map(int, period.split("-"))
    start = date(y, m, 1)
    end = date(y, m, calendar.monthrange(y, m)[1])
    return start, end


def month_add(period: str, n: int) -> str:
    y, m = map(int, period.split("-"))
    total = (y * 12 + (m - 1)) + n
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def month_diff(a: str, b: str) -> int:
    """b - a 的月份差。"""
    ay, am = map(int, a.split("-"))
    by, bm = map(int, b.split("-"))
    return (by * 12 + bm) - (ay * 12 + am)


def q2(value) -> Decimal:
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def unit_price(room: Room, meter_type: str) -> Decimal:
    """房间单价优先，否则用院落默认单价。"""
    if meter_type == "water":
        return room.water_price or room.courtyard.water_price
    return room.electric_price or room.courtyard.electric_price


def fixed_fee_total(lease: Lease) -> Decimal:
    """合同上约定的每月固定费用（网费等）合计。"""
    items = lease.fixed_fees if isinstance(lease.fixed_fees, list) else []
    total = Decimal("0")
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            total += Decimal(str(item.get("amount") or 0))
        except Exception:
            continue
    return q2(total) if total > 0 else Decimal("0")


def fixed_fee_text(lease: Lease) -> str:
    items = lease.fixed_fees if isinstance(lease.fixed_fees, list) else []
    parts = []
    for item in items:
        if isinstance(item, dict) and Decimal(str(item.get("amount") or 0)) > 0:
            parts.append(f"{item.get('name') or '固定费用'}{q2(item.get('amount'))}")
    return "、".join(parts)


def month_rent(lease: Lease, period: str) -> tuple[Decimal, int, int]:
    """某账期内该合同应收的租金（按与租期重叠的天数折算）。

    返回 (金额, 已住天数, 当月天数)；整月在租时金额即为月租。
    """
    start, end = period_range(period)
    days_in_month = (end - start).days + 1
    lease_end = lease.checkout_date or lease.end_date
    s = max(start, lease.start_date)
    e = min(end, lease_end)
    if e < s:
        return Decimal("0"), 0, days_in_month
    occupied = (e - s).days + 1
    if occupied >= days_in_month:
        return q2(lease.rent_price), days_in_month, days_in_month
    return q2(Decimal(lease.rent_price) * occupied / days_in_month), occupied, days_in_month


def cycle_start_period(lease: Lease, period: str) -> bool:
    """该账期是否为合同付款周期的起始月。"""
    months = CYCLE_MONTHS.get(lease.payment_cycle, 1)
    if months == 1:
        return True
    anchor = lease.start_date.strftime("%Y-%m")
    delta = month_diff(anchor, period)
    return delta >= 0 and delta % months == 0


def cycle_periods(lease: Lease, period: str) -> list[str]:
    """付款周期覆盖的账期列表（截断到合同结束月）。"""
    months = CYCLE_MONTHS.get(lease.payment_cycle, 1)
    last = (lease.checkout_date or lease.end_date).strftime("%Y-%m")
    result = []
    for i in range(months):
        p = month_add(period, i)
        if month_diff(p, last) < 0:
            break
        result.append(p)
    return result


def create_bill(
    db: Session,
    lease: Lease,
    btype: str,
    period: str | None,
    amount,
    due_date: date,
    remark: str | None = None,
    detail: dict | None = None,
) -> Bill:
    bill = Bill(
        bill_no=next_no(db, "ZD"),
        lease_id=lease.id,
        room_id=lease.room_id,
        type=btype,
        period=period,
        detail=detail,
        amount_due=q2(amount),
        amount_received=Decimal("0"),
        due_date=due_date,
        status="unpaid",
        remark=remark,
    )
    db.add(bill)
    db.flush()
    return bill


def create_deposit_bill(db: Session, lease: Lease) -> Bill | None:
    """签约时生成押金账单，让押金像租金一样有收付记录可查。"""
    deposit = q2(lease.deposit or 0)
    if deposit <= 0:
        return None
    exists = (
        db.query(Bill)
        .filter(Bill.lease_id == lease.id, Bill.type == "deposit", Bill.status != "voided")
        .first()
    )
    if exists:
        return exists
    return create_bill(
        db,
        lease,
        "deposit",
        lease.start_date.strftime("%Y-%m"),
        deposit,
        lease.start_date,
        remark="签约押金",
        detail={"deposit": float(deposit)},
    )


def deposit_held(db: Session, lease: Lease) -> Decimal:
    """实际收到手的押金。

    作废的押金账单也要一起查：退租会把没收到的押金单作废，若把它们排除在外，
    这里会误以为「这份合同根本没有押金账单」而退回合同上的押金数字，凭空退钱。
    只有完全没有押金账单的历史合同才回退到 lease.deposit。
    """
    rows = db.query(Bill.amount_received).filter(Bill.lease_id == lease.id, Bill.type == "deposit").all()
    if not rows:
        return q2(lease.deposit or 0)
    return q2(sum(Decimal(r[0] or 0) for r in rows))


def lease_unpaid_total(db: Session, lease_id: int, exclude_types: list[str] | None = None) -> Decimal:
    query = db.query(func.coalesce(func.sum(Bill.amount_due - Bill.amount_received), 0)).filter(
        Bill.lease_id == lease_id, Bill.status.in_(["unpaid", "partial"])
    )
    # 押金退还是房东欠租客的，永远不算租客欠款
    query = query.filter(Bill.type != "deposit_refund")
    if exclude_types:
        query = query.filter(Bill.type.notin_(exclude_types))
    return query.scalar()


def _utility_amounts(db: Session, room_ids: list[int], period: str) -> dict[tuple[int, str], Decimal]:
    rows = (
        db.query(MeterReading.room_id, MeterReading.meter_type, MeterReading.amount)
        .filter(MeterReading.room_id.in_(room_ids), MeterReading.billing_month == period)
        .all()
    )
    totals: dict[tuple[int, str], Decimal] = {}
    for room_id, mtype, amount in rows:
        totals[(room_id, mtype)] = totals.get((room_id, mtype), Decimal("0")) + Decimal(amount or 0)
    return totals


def generate_bills(db: Session, period: str) -> dict:
    """为某账期生成账单（幂等：同合同同账期同类型已存在则跳过）。

    - 租金按合同付款周期出账：月付每月一张；季付/半年付/年付在周期起始月出一张，
      金额为周期内各月租金之和（首月/末月按实际天数折算）。
    - 水电与固定费用始终按月结算：月付并入租金账单，非月付单独出 utility 账单。
    - 已自然到期的合同只出完全落在租期内的账期，避免末月漏收；已退租的走结算流程。
    """
    start, end = period_range(period)
    leases = (
        db.query(Lease)
        .filter(
            or_(
                and_(
                    Lease.status.in_(LIVE_LEASE_STATUSES),
                    Lease.start_date <= end,
                    Lease.end_date >= start,
                ),
                and_(Lease.status == "expired", Lease.start_date <= start, Lease.end_date >= end),
            )
        )
        .all()
    )
    if not leases:
        return {"period": period, "created_count": 0, "created": []}

    lease_ids = [lease.id for lease in leases]
    room_ids = [lease.room_id for lease in leases]
    exist_map = set(
        db.query(Bill.lease_id, Bill.type)
        .filter(Bill.lease_id.in_(lease_ids), Bill.period == period, Bill.status != "voided")
        .all()
    )
    reading_totals = _utility_amounts(db, room_ids, period)

    # 月中退租的房间：整月水电已并入退租结算单，同账期新租约不再重复收取
    settled_room_ids = {
        row[0]
        for row in (
            db.query(Bill.room_id)
            .join(Lease, Lease.id == Bill.lease_id)
            .filter(
                Bill.period == period,
                Bill.type.in_(UTILITY_CARRIER_TYPES),
                Bill.status != "voided",
                Lease.status == "terminated",
            )
            .all()
        )
    }

    created = []
    days_in_month = calendar.monthrange(*map(int, period.split("-")))[1]

    for lease in leases:
        cycle = CYCLE_MONTHS.get(lease.payment_cycle, 1)
        due = date(*map(int, period.split("-")), min(lease.payment_day, days_in_month))
        if lease.start_date > start:
            due = max(due, lease.start_date)

        # ---- 当月水电 + 固定费用 ----
        utility_detail: dict[str, float] = {}
        utility_total = Decimal("0")
        if lease.room_id not in settled_room_ids:
            for mtype, label in (("water", "水费"), ("electric", "电费")):
                amount = q2(reading_totals.get((lease.room_id, mtype), Decimal("0")))
                if amount > 0:
                    utility_detail[mtype] = float(amount)
                    utility_total += amount
        fixed = fixed_fee_total(lease)
        if fixed > 0:
            utility_detail["fixed"] = float(fixed)
            utility_total += fixed

        # ---- 租金（按付款周期） ----
        if (lease.id, "rent") not in exist_map and cycle_start_period(lease, period):
            periods = cycle_periods(lease, period)
            rent_total = Decimal("0")
            rent_parts = []
            for p in periods:
                amount, occupied, total_days = month_rent(lease, p)
                if amount <= 0:
                    continue
                rent_total += amount
                rent_parts.append(f"{p} {amount}" + (f"（{occupied}/{total_days}天）" if occupied < total_days else ""))

            if rent_total > 0:
                detail = {"rent": float(q2(rent_total))}
                parts = []
                if cycle > 1:
                    detail["cycle_months"] = cycle
                    detail["cycle_end"] = periods[-1] if periods else period
                    parts.append(f"{CYCLE_LABELS.get(lease.payment_cycle, '')}租金{q2(rent_total)}（{'、'.join(rent_parts)}）")
                else:
                    parts.append(rent_parts[0].replace(f"{period} ", "租金") if rent_parts else f"租金{q2(rent_total)}")

                total = q2(rent_total)
                # 月付：水电与固定费用并入同一张综合账单
                if cycle == 1 and utility_total > 0:
                    detail.update(utility_detail)
                    total = q2(total + utility_total)
                    for key, label in (("water", "水费"), ("electric", "电费"), ("fixed", "固定费用")):
                        if utility_detail.get(key):
                            parts.append(f"{label}{q2(utility_detail[key])}")

                remark = ("月度账单：" if cycle == 1 else "周期账单：") + " + ".join(parts)
                b = create_bill(db, lease, "rent", period, total, due, remark=remark, detail=detail)
                created.append({"bill_no": b.bill_no, "room_id": lease.room_id, "type": "rent", "amount": float(total)})
                if cycle == 1:
                    utility_total = Decimal("0")  # 已并入租金账单

        # ---- 非月付合同的当月水电 + 固定费用：独立账单 ----
        if cycle > 1 and utility_total > 0 and (lease.id, "utility") not in exist_map:
            parts = [
                f"{label}{q2(utility_detail[key])}"
                for key, label in (("water", "水费"), ("electric", "电费"), ("fixed", "固定费用"))
                if utility_detail.get(key)
            ]
            b = create_bill(
                db,
                lease,
                "utility",
                period,
                utility_total,
                due,
                remark="水电及固定费用：" + " + ".join(parts),
                detail=utility_detail,
            )
            created.append({"bill_no": b.bill_no, "room_id": lease.room_id, "type": "utility", "amount": float(utility_total)})

    db.commit()
    return {"period": period, "created_count": len(created), "created": created}


def _record_final_reading(db: Session, lease: Lease, checkout: date, mtype: str, value: Decimal, operator_id: int) -> Decimal:
    """退租抄表快照：写/更新当月抄表记录，返回重算金额。"""
    room = lease.room
    month = checkout.strftime("%Y-%m")
    existing = (
        db.query(MeterReading)
        .filter(
            MeterReading.room_id == room.id,
            MeterReading.meter_type == mtype,
            MeterReading.billing_month == month,
        )
        .first()
    )
    prev = (
        db.query(MeterReading)
        .filter(
            MeterReading.room_id == room.id,
            MeterReading.meter_type == mtype,
            MeterReading.billing_month < month,
        )
        .order_by(MeterReading.billing_month.desc(), MeterReading.id.desc())
        .first()
    )
    if prev is None:
        prev = (
            db.query(MeterReading)
            .filter(
                MeterReading.room_id == room.id,
                MeterReading.meter_type == mtype,
                MeterReading.billing_month == month,
                MeterReading.reading_date < checkout,
            )
            .order_by(MeterReading.id.desc())
            .first()
        )
    prev_value = prev.reading if prev else None
    usage = (Decimal(value) - prev_value) if prev_value is not None else None
    if usage is not None and usage < 0:
        label = "水" if mtype == "water" else "电"
        raise HTTPException(status_code=400, detail=f"退租{label}表读数不能小于上次读数（{prev_value}）")
    price = unit_price(room, mtype)
    amount = q2(usage * price) if usage is not None else Decimal("0")

    if existing:
        existing.reading = value
        existing.previous_reading = prev_value
        existing.usage_amount = usage
        existing.unit_price = price
        existing.amount = amount
        existing.reading_date = checkout
        existing.operator_id = operator_id
    else:
        db.add(
            MeterReading(
                room_id=room.id,
                meter_type=mtype,
                reading=value,
                previous_reading=prev_value,
                usage_amount=usage,
                unit_price=price,
                amount=amount,
                reading_date=checkout,
                billing_month=month,
                operator_id=operator_id,
            )
        )
    return amount


def _void_bills(db: Session, query, note: str) -> None:
    """作废一批账单并追加原因备注（避开跨库差异，逐条改写）。"""
    for bill in query.all():
        bill.status = "voided"
        bill.remark = ((bill.remark or "") + "；" + note).lstrip("；")


def checkout_settlement(
    db: Session,
    lease: Lease,
    checkout: date | None,
    compensation: Decimal,
    water_reading: Decimal | None,
    electric_reading: Decimal | None,
    operator_id: int,
    remark: str | None = None,
) -> dict:
    today_ = today()
    checkout = checkout or today_
    if checkout < lease.start_date:
        raise HTTPException(status_code=400, detail="退租日期不能早于合同开始日期")
    if checkout > today_:
        raise HTTPException(status_code=400, detail="退租日期不能晚于今天")
    if lease.status not in CHECKOUTABLE_STATUSES:
        raise HTTPException(status_code=400, detail="该合同已退租或状态异常，无法办理退租")

    period = checkout.strftime("%Y-%m")
    start, _end = period_range(period)
    days_in_month = calendar.monthrange(checkout.year, checkout.month)[1]
    created_bills = []

    # 1. 退租抄表快照
    final_utility_detail: dict[str, float] = {}
    final_utility_total = Decimal("0")
    for mtype, value in (("water", water_reading), ("electric", electric_reading)):
        if value is None:
            continue
        amount = _record_final_reading(db, lease, checkout, mtype, value, operator_id)
        if amount and amount > 0:
            final_utility_detail[mtype] = float(amount)
            final_utility_total += amount

    # 固定费用按住满天数折算，和租金同口径
    occupied_days = (checkout - max(start, lease.start_date)).days + 1
    fixed = fixed_fee_total(lease)
    if fixed > 0:
        fixed = q2(Decimal(fixed) * occupied_days / days_in_month)
        if fixed > 0:
            final_utility_detail["fixed"] = float(fixed)
            final_utility_total += fixed

    prorated = q2(Decimal(lease.rent_price) * occupied_days / days_in_month)

    # 兼容历史数据 + 非月付合同：作废当期未付的独立水电/utility 账单，统一并入退租结算单
    _void_bills(
        db,
        db.query(Bill).filter(
            Bill.lease_id == lease.id,
            Bill.type.in_(["water", "electric", "utility"]),
            Bill.period == period,
            Bill.status.in_(["unpaid", "partial"]),
        ),
        "退租抄表重算作废",
    )

    detail = {"rent": float(prorated), **final_utility_detail}
    total_amount = q2(prorated + final_utility_total)
    part_labels = {"water": "水费", "electric": "电费", "fixed": "固定费用"}
    part_texts = [f"租金{prorated}（{occupied_days}/{days_in_month}天）"]
    part_texts += [f"{part_labels.get(k, k)}{q2(v)}" for k, v in final_utility_detail.items()]
    checkout_remark = "退租结算：" + " + ".join(part_texts)

    rent_bill = (
        db.query(Bill)
        .filter(Bill.lease_id == lease.id, Bill.type == "rent", Bill.period == period, Bill.status != "voided")
        .first()
    )
    if rent_bill is None:
        b = create_bill(db, lease, "rent", period, total_amount, checkout, remark=checkout_remark, detail=detail)
        created_bills.append(b.bill_no)
    elif rent_bill.status == "unpaid" and rent_bill.amount_received == 0:
        rent_bill.status = "voided"
        rent_bill.remark = (rent_bill.remark or "") + "；退租折算作废"
        b = create_bill(db, lease, "rent", period, total_amount, checkout, remark=checkout_remark, detail=detail)
        created_bills.append(b.bill_no)
    else:
        # 已收/部分收：终读重算的水电高于账单已含部分时，补一张差额结算单，避免漏收
        rd = rent_bill.detail if isinstance(rent_bill.detail, dict) else {}
        paid_utility = sum(Decimal(str(rd.get(k) or 0)) for k in ("water", "electric", "gas", "fixed"))
        diff = q2(final_utility_total - paid_utility)
        if diff > 0:
            b = create_bill(
                db,
                lease,
                "other",
                period,
                diff,
                checkout,
                remark="退租终读补差：终读水电高于当月账单已含部分",
                detail={"other": float(diff)},
            )
            created_bills.append(b.bill_no)

    # 2. 作废退租日之后账期的未收账单（人已离开，不再追缴未来月份）
    _void_bills(
        db,
        db.query(Bill).filter(
            Bill.lease_id == lease.id,
            Bill.status == "unpaid",
            Bill.period.isnot(None),
            Bill.period > period,
        ),
        "退租作废",
    )
    # 未收的押金账单同样作废：人都走了不会再交押金，留着会被当成欠款重复扣一次
    _void_bills(
        db,
        db.query(Bill).filter(
            Bill.lease_id == lease.id,
            Bill.type == "deposit",
            Bill.status == "unpaid",
            Bill.amount_received == 0,
        ),
        "退租作废(押金未收)",
    )
    db.flush()

    # 3. 结算：应退 = 实收押金 - 欠缴 - 赔偿扣款（负数表示租客还需补缴）
    unpaid_total = q2(lease_unpaid_total(db, lease.id, exclude_types=["deposit"]))
    deposit = deposit_held(db, lease)
    compensation = q2(compensation or 0)
    refund = q2(deposit - unpaid_total - compensation)

    if refund > 0:
        b = create_bill(
            db,
            lease,
            "deposit_refund",
            period,
            refund,
            checkout,
            remark=f"押金退还：押金{deposit} - 欠缴{unpaid_total} - 赔偿{compensation}",
            detail={"deposit_refund": float(refund)},
        )
        created_bills.append(b.bill_no)

    lease.status = "terminated"
    lease.checkout_date = checkout
    suffix = f"退租结算 {checkout.isoformat()}"
    if remark:
        suffix += f"，{remark}"
    lease.remark = ((lease.remark or "") + "；" + suffix).lstrip("；")

    # 房间释放：若已有未生效的续约/新合同，应转为「已预订」而非空置
    pending_exists = (
        db.query(Lease)
        .filter(Lease.room_id == lease.room_id, Lease.id != lease.id, Lease.status == "pending")
        .count()
        > 0
    )
    lease.room.status = "booked" if pending_exists else "vacant"
    db.commit()

    return {
        "lease_no": lease.lease_no,
        "checkout_date": checkout.isoformat(),
        "deposit": float(deposit),
        "unpaid_total": float(unpaid_total),
        "compensation": float(compensation),
        "refund": float(refund),
        "occupied_days": occupied_days,
        "prorated_rent": float(prorated),
        "bills_created": created_bills,
        "refund_bill_pending": refund > 0,
        "note": "多收的租金不自动退款，已在欠缴合计中体现为负欠款" if float(unpaid_total) < 0 else "",
    }


def overdue_aging(db: Session) -> list[dict]:
    """逾期账单账龄分桶：30/60/90 天（已扣除系统参数里的宽限天数）。"""
    today_ = today()
    limit = overdue_before(db, today_)
    grace = grace_days(db)
    bills = (
        db.query(Bill)
        .filter(
            Bill.status.in_(["unpaid", "partial"]),
            Bill.due_date < limit,
            Bill.type != "deposit_refund",
        )
        .all()
    )
    buckets = [
        {"label": "1-30天", "min": 1, "max": 30, "count": 0, "amount": 0.0},
        {"label": "31-60天", "min": 31, "max": 60, "count": 0, "amount": 0.0},
        {"label": "61-90天", "min": 61, "max": 90, "count": 0, "amount": 0.0},
        {"label": "90天以上", "min": 91, "max": 10**9, "count": 0, "amount": 0.0},
    ]
    for b in bills:
        days = (today_ - b.due_date).days - grace
        if days <= 0:
            continue
        remaining = float(b.amount_due - b.amount_received)
        for bucket in buckets:
            if bucket["min"] <= days <= bucket["max"]:
                bucket["count"] += 1
                bucket["amount"] = round(bucket["amount"] + remaining, 2)
                break
    return buckets


def utility_carrier_bill(db: Session, room_id: int, period: str) -> Bill | None:
    """当月承载水电的未结清账单：优先独立的 utility 账单，其次月付的综合租金账单。"""
    bills = (
        db.query(Bill)
        .filter(
            Bill.room_id == room_id,
            Bill.period == period,
            Bill.type.in_(UTILITY_CARRIER_TYPES),
            Bill.status.in_(["unpaid", "partial"]),
        )
        .all()
    )
    for bill in bills:
        if bill.type == "utility":
            return bill
    return bills[0] if bills else None


def sync_combined_bill_after_reading(db: Session, room_id: int, period: str) -> None:
    """读数录入/修改后，同步该房间当月未结清账单的水电部分与总额。"""
    bill = utility_carrier_bill(db, room_id, period)
    if bill is None:
        return
    detail = dict(bill.detail or {})
    lease = db.get(Lease, bill.lease_id)
    if bill.type == "rent" and "rent" not in detail:
        detail["rent"] = float(lease.rent_price) if lease else 0.0
    if lease is not None and "fixed" not in detail:
        fixed = fixed_fee_total(lease)
        if fixed > 0:
            detail["fixed"] = float(fixed)

    readings = (
        db.query(MeterReading)
        .filter(MeterReading.room_id == room_id, MeterReading.billing_month == period)
        .all()
    )
    total_utility = Decimal("0")
    for r in readings:
        amount = q2(r.amount or 0)
        detail[r.meter_type] = float(amount)
        total_utility += amount

    base = Decimal(str(detail.get("rent") or 0)) if bill.type == "rent" else Decimal("0")
    new_due = q2(
        base
        + total_utility
        + Decimal(str(detail.get("fixed") or 0))
        + Decimal(str(detail.get("other") or 0))
    )
    # 已部分收款时不把应收降到已收金额以下
    bill.amount_due = max(new_due, q2(bill.amount_received))
    bill.detail = detail


def split_payment(bill_type: str, detail, due, amount) -> tuple[float, float, float]:
    """把一笔收款按账单费用明细拆分为 (租金, 水电, 其他)，用于收入统计分类。"""
    amount = Decimal(amount)
    detail = detail if isinstance(detail, dict) else None
    if detail and due:
        due = Decimal(due)
        if due > 0:
            ratio = amount / due
            rent = Decimal(str(detail.get("rent") or 0)) * ratio
            utility = (
                Decimal(str(detail.get("water") or 0))
                + Decimal(str(detail.get("electric") or 0))
                + Decimal(str(detail.get("gas") or 0))
            ) * ratio
            other = amount - rent - utility
            return (float(rent), float(utility), float(max(other, Decimal("0"))))
    if bill_type == "rent":
        return (float(amount), 0.0, 0.0)
    if bill_type in ("water", "electric", "gas", "utility"):
        return (0.0, float(amount), 0.0)
    return (0.0, 0.0, float(amount))
