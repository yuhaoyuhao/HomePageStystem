"""核心账务逻辑：账单生成、押金收退、退租结算、逾期账龄。

账单形态
--------
* 月付合同：一张 rent 账单 = 租金 + 当月水电 + 固定费用。
* 季付/半年付/年付：租金按周期出一张 rent 账单（覆盖多个月），
  水电与固定费用仍按月结算，单独出一张 utility 账单。
  ——水电只有月末抄表后才知道金额，不可能随季度租金提前收取。
* 押金：签约出 deposit 账单走正常收款；退租应退部分出 deposit_refund，
  房东实际退款后核销。押金是负债不是收入，收入口径由 bill_kind 判定，不在这里写死。

金额一律经 domain/charges.py 的行项目求和得出，这里不直接写 amount_due。
"""
import calendar
from datetime import date
from decimal import Decimal

from ..core.errors import (
    AppError,
    CHECKOUT_DATE_INVALID,
    CHECKOUT_READING_BELOW_LAST,
    LEASE_NOT_CHECKOUTABLE,
)
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from ..domain import bill_kind, enums, overdue
from ..domain.charges import Charges, q2
from ..domain.clock import Clock
from ..domain import clock as clock_module
from ..models.models import Bill, Lease, MeterReading, Room
from ..utils.seq import next_no
from ..domain.enums import LIVE_LEASE_STATUSES, OCCUPYING_LEASE_STATUSES
from .occupancy import sync_rooms
from .settings import grace_days

# 可办理退租结算的合同状态：到期未续约的也必须能走结算，否则押金退不了、超期租金收不到
CHECKOUTABLE_STATUSES = OCCUPYING_LEASE_STATUSES

CYCLE_MONTHS = {"monthly": 1, "quarterly": 3, "semiyearly": 6, "yearly": 12}
CYCLE_LABELS = enums.PAY_CYCLE

# 类型语义统一从 bill_kind 取，这里只做转发，避免又长出一份副本
NON_INCOME_TYPES = bill_kind.NON_INCOME_CODES
UTILITY_CARRIER_TYPES = bill_kind.UTILITY_CARRIER_CODES


# ---------------- 账期与折算（纯函数，可直接单测） ----------------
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


def prorate(monthly_amount, occupied_days: int, days_in_month: int) -> Decimal:
    """按天折算：租金与固定费用共用同一个口径。

    以前这条公式在出账、退租、固定费用三处各写一遍，测试里还抄了两遍，共 5 份。
    """
    if occupied_days >= days_in_month:
        return q2(monthly_amount)
    if occupied_days <= 0:
        return Decimal("0")
    return q2(Decimal(monthly_amount) * occupied_days / days_in_month)


def occupied_days_in(period: str, start: date, end: date) -> tuple[int, int]:
    """某账期内 [start, end] 覆盖的天数，以及该月总天数。"""
    m_start, m_end = period_range(period)
    days_in_month = (m_end - m_start).days + 1
    s, e = max(m_start, start), min(m_end, end)
    return (((e - s).days + 1) if e >= s else 0), days_in_month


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


def month_rent(lease: Lease, period: str) -> tuple[Decimal, int, int]:
    """某账期内该合同应收的租金（按与租期重叠的天数折算）。"""
    lease_end = lease.checkout_date or lease.end_date
    occupied, days_in_month = occupied_days_in(period, lease.start_date, lease_end)
    return prorate(lease.rent_price, occupied, days_in_month), occupied, days_in_month


def cycle_start_period(lease: Lease, period: str) -> bool:
    """该账期是否为合同付款周期的起始月。"""
    months = CYCLE_MONTHS.get(lease.payment_cycle, 1)
    if months == 1:
        return True
    delta = month_diff(lease.start_date.strftime("%Y-%m"), period)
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


def rent_carries_utility(lease: Lease) -> bool:
    """月付合同的租金账单顺带承载当月水电；非月付合同的水电单独出账。"""
    return CYCLE_MONTHS.get(lease.payment_cycle, 1) == 1


# ---------------- 建单 ----------------
def create_bill(
    db: Session,
    lease: Lease,
    btype: str,
    period: str | None,
    charges: Charges,
    due_date: date,
    remark: str | None = None,
) -> Bill:
    """所有账单都从这里出生，金额由 charges 求和得出。"""
    bill = Bill(
        bill_no=next_no(db, "ZD"),
        lease_id=lease.id,
        room_id=lease.room_id,
        type=btype,
        period=period,
        amount_received=Decimal("0"),
        due_date=due_date,
        status="unpaid",
        remark=remark,
    )
    charges.apply_to(bill)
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
        db, lease, "deposit", lease.start_date.strftime("%Y-%m"),
        Charges.single("deposit", deposit), lease.start_date, remark="签约押金",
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
    query = query.filter(Bill.type.notin_(bill_kind.REFUND_CODES))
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
      金额为周期内各月租金之和（首末月按实际天数折算）。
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
                # 自然到期的合同同样按「账期与租期重叠」判定：到期落在月中时，
                # 末月只出到到期日为止（month_rent 会按天折算），否则末月永远漏收
                and_(Lease.status == "expired", Lease.start_date <= end, Lease.end_date >= start),
            )
        )
        .all()
    )
    if not leases:
        return {"period": period, "created_count": 0, "created": []}

    lease_ids = [lease.id for lease in leases]
    room_ids = [lease.room_id for lease in leases]
    existing = (
        db.query(Bill.lease_id, Bill.type)
        .filter(Bill.lease_id.in_(lease_ids), Bill.period == period, Bill.status != "voided")
        .all()
    )
    exist_map = set(existing)
    # 水电可能已经被抄表并进了某张承载账单（月付的租金单或已存在的水电单），
    # 此时不能再开一张——这正是季付合同水费被收两次的根因。
    utility_settled = {
        lease_id
        for lease_id, detail in db.query(Bill.lease_id, Bill.detail)
        .filter(
            Bill.lease_id.in_(lease_ids),
            Bill.period == period,
            Bill.type.in_(UTILITY_CARRIER_TYPES),
            Bill.status != "voided",
        )
        .all()
        if isinstance(detail, dict) and any(float(detail.get(k) or 0) > 0 for k in ("water", "electric", "gas"))
    }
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
        utility = Charges()
        if lease.room_id not in settled_room_ids and lease.id not in utility_settled:
            for mtype in ("water", "electric"):
                utility.set(mtype, reading_totals.get((lease.room_id, mtype), Decimal("0")))
            utility.set("fixed", fixed_fee_total(lease))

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
                charges = Charges.single("rent", rent_total)
                if cycle > 1:
                    charges.set_meta(cycle_months=cycle, cycle_end=periods[-1] if periods else period)
                    head = f"周期账单：{CYCLE_LABELS.get(lease.payment_cycle, '')}租金{q2(rent_total)}（{'、'.join(rent_parts)}）"
                else:
                    # 月付：水电与固定费用并入同一张综合账单
                    for key in ("water", "electric", "fixed"):
                        charges.set(key, utility.get(key))
                    head = "月度账单：" + charges.describe()
                b = create_bill(db, lease, "rent", period, charges, due, remark=head)
                created.append({"bill_no": b.bill_no, "room_id": lease.room_id, "type": "rent", "amount": float(b.amount_due)})
                if cycle == 1:
                    utility = Charges()  # 已并入租金账单

        # ---- 非月付合同的当月水电 + 固定费用：独立账单 ----
        if cycle > 1 and utility.total() > 0 and (lease.id, "utility") not in exist_map:
            b = create_bill(
                db, lease, "utility", period, utility, due,
                remark=utility.describe("水电及固定费用："),
            )
            created.append({"bill_no": b.bill_no, "room_id": lease.room_id, "type": "utility", "amount": float(b.amount_due)})

    db.commit()
    return {"period": period, "created_count": len(created), "created": created}


# ---------------- 退租结算 ----------------
def _cycle_bill_covering(db: Session, lease: Lease, period: str) -> Bill | None:
    """覆盖某账期的未作废租金单。

    季/半年/年付在周期起始月出一张账单、覆盖其后几个月（detail.cycle_end）——
    退租结算若不查覆盖关系，覆盖月会再被收一次折算租金。
    """
    for bill in db.query(Bill).filter(
        Bill.lease_id == lease.id,
        Bill.type == "rent",
        Bill.period.isnot(None),
        Bill.status != "voided",
    ).all():
        if str(bill.period) == period:
            return bill
        detail = bill.detail if isinstance(bill.detail, dict) else {}
        cycle_end = detail.get("cycle_end")
        if cycle_end and str(bill.period) <= period <= str(cycle_end):
            return bill
    return None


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
        raise AppError(400, f"退租{label}表读数不能小于上次读数（{prev_value}）", CHECKOUT_READING_BELOW_LAST)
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
    clock: Clock | None = None,
) -> dict:
    today_ = (clock or clock_module.current()).today()
    checkout = checkout or today_
    if checkout < lease.start_date:
        raise AppError(400, "退租日期不能早于合同开始日期", CHECKOUT_DATE_INVALID)
    if checkout > today_:
        raise AppError(400, "退租日期不能晚于今天", CHECKOUT_DATE_INVALID)
    if lease.status not in CHECKOUTABLE_STATUSES:
        raise AppError(400, "该合同已退租或状态异常，无法办理退租", LEASE_NOT_CHECKOUTABLE)

    period = checkout.strftime("%Y-%m")
    created_bills = []

    # 1. 退租抄表快照
    final = Charges()
    for mtype, value in (("water", water_reading), ("electric", electric_reading)):
        if value is not None:
            final.set(mtype, _record_final_reading(db, lease, checkout, mtype, value, operator_id))
            continue
        # 请求没带读数：回退当月已录读数的金额——不回退的话公平值按 0 算，
        # 已收的当月水电会被当成「全额多缴」退掉，租客白用水电
        recorded = (
            db.query(func.coalesce(func.sum(MeterReading.amount), 0))
            .filter(
                MeterReading.room_id == lease.room_id,
                MeterReading.meter_type == mtype,
                MeterReading.billing_month == period,
            )
            .scalar()
        )
        final.set(mtype, q2(recorded))

    # 2. 当期租金与固定费用按住满天数折算（与出账同一个 prorate 口径）
    occupied_days, days_in_month = occupied_days_in(period, lease.start_date, checkout)
    prorated = prorate(lease.rent_price, occupied_days, days_in_month)
    final.set("fixed", prorate(fixed_fee_total(lease), occupied_days, days_in_month))

    # 部分已收/已收的当期水电/固定费账单不作废——作废会让已收的钱凭空蒸发。改为把应收
    # 调整到退租折算后的公平值（终读水电 + 按天固定费），多收部分并入押金退还，
    # 结算单不再重复收这部分。完全未收的才作废并入结算单。
    overpaid = Decimal("0")
    kept_carrier = False
    for bill in db.query(Bill).filter(
        Bill.lease_id == lease.id,
        Bill.type.in_(["water", "electric", "utility"]),
        Bill.period == period,
        Bill.status.in_(["unpaid", "partial", "paid"]),
    ).all():
        if q2(bill.amount_received) <= 0:
            bill.status = "voided"
            bill.remark = ((bill.remark or "") + "；退租抄表重算作废").lstrip("；")
            continue
        charges = Charges.of(bill)
        fair = Charges.of(bill)
        if kept_carrier:
            # 公平值已由前一张保留单全额承载：后续保留单的水电/固定费折 0，
            # 其已收金额转 overpaid——否则同一份用量按承载单数量重复计费
            fair.set("water", 0).set("electric", 0).set("fixed", 0)
        else:
            fair.set("water", final.get("water")).set("electric", final.get("electric")).set("fixed", final.get("fixed"))
        old_total = charges.total()
        target = fair.total()
        charges.adjust_total_to(target).apply_to(bill, floor=bill.amount_received)
        received = q2(bill.amount_received)
        if received > target:
            overpaid = q2(overpaid + received - target)
        if received >= bill.amount_due:
            bill.status = "paid"
            bill.paid_at = bill.paid_at or checkout
        else:
            bill.status = "partial"
        if bill.amount_due != old_total:
            bill.remark = ((bill.remark or "") + f"；退租折算调整：应收{old_total}→{bill.amount_due}").lstrip("；")
        kept_carrier = True

    # 2.5 周期账单（季/半年/年付）截断：覆盖月超出退租账期的部分不再追缴、不再算已收。
    # 周期单的 period（出账月）在退租账期之前，后面「只处理 period > 退租账期」的
    # 作废与归集逻辑都够不着它——住 2.5 个月被追缴 3 个月、预交的半个月凭空消失，都出在这里。
    for bill in db.query(Bill).filter(
        Bill.lease_id == lease.id,
        Bill.type == "rent",
        Bill.status != "voided",
    ).all():
        detail = bill.detail if isinstance(bill.detail, dict) else {}
        cycle_end = str(detail.get("cycle_end") or "")
        if not cycle_end or str(bill.period) > period:
            continue
        # 周期单按整月计费到 cycle_end 月末；退租日在覆盖期之内（含 cycle_end 月中间）
        # 就要截断。只用「cycle_end <= 退租账期」做月级比较，会漏掉退租日落在
        # 周期末月中间的情况（9/15 退租、周期覆盖到 9/30，9 月下半月不该收）。
        cy, cm = int(cycle_end[:4]), int(cycle_end[5:7])
        cycle_coverage_end = date(cy, cm, calendar.monthrange(cy, cm)[1])
        if cycle_coverage_end <= checkout:
            continue
        # 截断目标：从出账月逐月算到退租月（退租月按天折算，与出账同一 prorate 口径）
        target = Decimal("0")
        month_cursor = str(bill.period)
        while month_cursor <= period:
            m_occ, m_days = occupied_days_in(month_cursor, lease.start_date, checkout)
            target = q2(target + prorate(lease.rent_price, m_occ, m_days))
            month_cursor = month_add(month_cursor, 1)
        old_total = Charges.of(bill).total()
        received = q2(bill.amount_received)
        # 这里刻意不用 floor：预收了退租后月份的租金时，应收要降到截断值以下，
        # 差额作为租客多缴并入押金退还（用 floor 会把多收的钱继续挂在应收上）
        Charges.of(bill).adjust_total_to(target).apply_to(bill)
        if received > target:
            overpaid = q2(overpaid + received - target)
        if received >= bill.amount_due:
            bill.status = "paid"
            bill.paid_at = bill.paid_at or checkout
        elif received > 0:
            bill.status = "partial"
        else:
            bill.status = "unpaid"
        if bill.amount_due != old_total:
            bill.remark = ((bill.remark or "") + f"；退租截断：应收{old_total}→{bill.amount_due}（只覆盖到退租账期）").lstrip("；")

    settle = Charges.single("rent", prorated)
    for key in ("water", "electric", "fixed"):
        settle.set(key, final.get(key))
    if kept_carrier:
        # 水电与固定费已由上面保留的部分收款账单承载，结算单不再重复收
        for key in ("water", "electric", "fixed"):
            settle.set(key, 0)
    checkout_remark = (
        f"退租结算：租金{prorated}（{occupied_days}/{days_in_month}天）"
        + ("" if final.total() == 0 else " + " + final.describe())
    )

    rent_bill = (
        db.query(Bill)
        .filter(Bill.lease_id == lease.id, Bill.type == "rent", Bill.period == period, Bill.status != "voided")
        .first()
    )
    if rent_bill is None:
        if _cycle_bill_covering(db, lease, period) is not None:
            # 当月租金已由周期账单（季/半年/年付）覆盖，结算单只补水电与固定费，
            # 不再收一次折算租金——否则覆盖月被收两遍租
            settle.set("rent", 0)
        if settle.total() > 0:
            b = create_bill(db, lease, "rent", period, settle, checkout, remark=checkout_remark)
            created_bills.append(b.bill_no)
    elif rent_bill.status == "unpaid" and rent_bill.amount_received == 0:
        rent_bill.status = "voided"
        rent_bill.remark = (rent_bill.remark or "") + "；退租折算作废"
        b = create_bill(db, lease, "rent", period, settle, checkout, remark=checkout_remark)
        created_bills.append(b.bill_no)
    else:
        # 已收/部分收：租金同样按天折算、水电按终读重算——应收调到公平值但不会降
        # 到已收之下，被压掉的部分属于租客多缴，并入押金退还。否则「交了一部分
        # 租再走人」的租客会被按整月全额追缴，系统性多收。
        old_total = Charges.of(rent_bill).total()
        target = settle.total()
        Charges.of(rent_bill).adjust_total_to(target).apply_to(rent_bill, floor=rent_bill.amount_received)
        received = q2(rent_bill.amount_received)
        if received > target:
            overpaid = q2(overpaid + received - target)
        if received >= rent_bill.amount_due:
            rent_bill.status = "paid"
            rent_bill.paid_at = rent_bill.paid_at or checkout
        elif received > 0:
            rent_bill.status = "partial"
        if rent_bill.amount_due != old_total:
            rent_bill.remark = ((rent_bill.remark or "") + f"；退租折算调整：应收{old_total}→{rent_bill.amount_due}").lstrip("；")

    # 3. 作废退租日之后账期的未收账单（人已离开，不再追缴未来月份）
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

    # 4. 结算：应退 = 实收押金 - 欠缴 - 赔偿扣款 + 多缴（负数表示租客还需补缴）。
    # 赔偿不进欠缴合计：未收的赔偿账单本身还要单独追缴，参数里的 compensation
    # 只从押金里扣一次——两边都算就是同一笔赔偿扣两回。
    unpaid_total = q2(lease_unpaid_total(db, lease.id, exclude_types=["deposit", "compensation"]))
    deposit = deposit_held(db, lease)
    compensation = q2(compensation or 0)
    refund = q2(deposit - unpaid_total - compensation + overpaid)

    if refund > 0:
        formula = f"押金{deposit} - 欠缴{unpaid_total} - 赔偿{compensation}"
        if overpaid > 0:
            formula += f" + 多缴{overpaid}"
        b = create_bill(
            db, lease, "deposit_refund", period, Charges.single("deposit_refund", refund), checkout,
            remark=f"押金退还：{formula}",
        )
        created_bills.append(b.bill_no)

    # 未来账期已收的钱（预交的租金等）不自动退，提示出来让人工决定
    prepaid_future = (
        db.query(func.coalesce(func.sum(Bill.amount_received), 0))
        .filter(
            Bill.lease_id == lease.id,
            Bill.amount_received > 0,
            Bill.status.in_(["partial", "paid"]),
            Bill.period.isnot(None),
            Bill.period > period,
        )
        .scalar()
    )
    prepaid_future = q2(prepaid_future)

    lease.status = "terminated"
    lease.checkout_date = checkout
    suffix = f"退租结算 {checkout.isoformat()}"
    if remark:
        suffix += f"，{remark}"
    lease.remark = ((lease.remark or "") + "；" + suffix).lstrip("；")

    # 房间释放交给占用 module：有未生效的续约就转「已预订」，否则空置
    sync_rooms(db, [lease.room_id])
    db.commit()

    return {
        "lease_no": lease.lease_no,
        "checkout_date": checkout.isoformat(),
        "deposit": float(deposit),
        "unpaid_total": float(unpaid_total),
        "compensation": float(compensation),
        "overpaid": float(overpaid),
        "refund": float(refund),
        "occupied_days": occupied_days,
        "prorated_rent": float(prorated),
        "bills_created": created_bills,
        "refund_bill_pending": refund > 0,
        "note": "；".join(
            n
            for n in (
                "租客有未收的赔偿账单，它会继续单独追缴，赔偿只从押金扣了一次" if unpaid_total and compensation else "",
                f"未来账期还有预收款项 {prepaid_future}，不自动退还，请人工处理" if prepaid_future > 0 else "",
                "多收的租金不自动退款，已在欠缴合计中体现为负欠款" if float(unpaid_total) < 0 else "",
            )
            if n
        ),
    }


# ---------------- 逾期 ----------------
def overdue_cutoff(db: Session, today_: date | None = None) -> date:
    return overdue.cutoff(today_ or clock_module.current().today(), grace_days(db))


def overdue_aging(db: Session) -> list[dict]:
    """逾期账单账龄分桶：30/60/90 天（宽限天数在 overdue module 里参与一次计算）。"""
    today_ = clock_module.current().today()
    grace = grace_days(db)
    bills = db.query(Bill).filter(*overdue.sql_clause(overdue.cutoff(today_, grace))).all()
    buckets = [
        {"label": "1-30天", "min": 1, "max": 30, "count": 0, "amount": 0.0},
        {"label": "31-60天", "min": 31, "max": 60, "count": 0, "amount": 0.0},
        {"label": "61-90天", "min": 61, "max": 90, "count": 0, "amount": 0.0},
        {"label": "90天以上", "min": 91, "max": 10**9, "count": 0, "amount": 0.0},
    ]
    for b in bills:
        days = overdue.days_overdue(b, today_, grace)
        if days <= 0:
            continue
        remaining = float(b.amount_due - b.amount_received)
        for bucket in buckets:
            if bucket["min"] <= days <= bucket["max"]:
                bucket["count"] += 1
                bucket["amount"] = round(bucket["amount"] + remaining, 2)
                break
    return buckets


# ---------------- 抄表联动 ----------------
def utility_carrier_bill(db: Session, room_id: int, period: str) -> Bill | None:
    """当月承载水电的未结清账单。

    月付合同是综合租金账单，非月付合同是独立的水电杂费账单。以前这里只按类型匹配，
    会把水电并进季付合同的季度租金单，随后出账又开一张水电单——同一笔水费收两次。
    """
    rows = (
        db.query(Bill, Lease)
        .join(Lease, Lease.id == Bill.lease_id)
        .filter(
            Bill.room_id == room_id,
            Bill.period == period,
            Bill.type.in_(UTILITY_CARRIER_TYPES),
            Bill.status.in_(["unpaid", "partial"]),
        )
        .all()
    )
    for bill, _lease in rows:
        if bill.type == "utility":
            return bill
    for bill, lease in rows:
        if bill.type == "rent" and rent_carries_utility(lease):
            return bill
    return None


def sync_combined_bill_after_reading(db: Session, room_id: int, period: str) -> None:
    """读数录入/修改后，同步该房间当月承载账单的水电部分。

    只改水电行；租金、固定费用、手工减免（discount）等其它行原样保留。
    """
    bill = utility_carrier_bill(db, room_id, period)
    if bill is None:
        return
    charges = Charges.of(bill)
    lease = db.get(Lease, bill.lease_id)
    if bill.type == "rent" and charges.get("rent") == 0 and lease is not None:
        charges.set("rent", lease.rent_price)
    if lease is not None and charges.get("fixed") == 0:
        charges.set("fixed", fixed_fee_total(lease))

    readings = (
        db.query(MeterReading)
        .filter(MeterReading.room_id == room_id, MeterReading.billing_month == period)
        .all()
    )
    for key in ("water", "electric", "gas"):
        charges.set(key, 0)
    for r in readings:
        charges.set(r.meter_type, r.amount or 0)

    # 已部分收款时不把应收降到已收金额以下
    charges.apply_to(bill, floor=bill.amount_received)


def split_payment(bill_type: str, detail, due, amount) -> tuple[float, float, float]:
    """把一笔收款按账单费用明细拆分为 (租金, 水电, 其他)，用于收入统计分类。"""
    amount = Decimal(amount)
    if isinstance(detail, dict) and due:
        due = Decimal(due)
        if due > 0:
            charges = Charges(detail)
            ratio = amount / due
            rent = charges.get("rent") * ratio
            utility = charges.utility_total() * ratio
            other = amount - rent - utility
            return (float(rent), float(utility), float(max(other, Decimal("0"))))
    if bill_type == "rent":
        return (float(amount), 0.0, 0.0)
    if bill_type in ("water", "electric", "gas", "utility"):
        return (0.0, float(amount), 0.0)
    return (0.0, 0.0, float(amount))
