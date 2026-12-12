"""水电入账：读数与水费记录写进承载账单的唯一入口（ADR-0008 的规则所有者）。

一张承载水电的账单（月付综合单，含退租结算单），它的水电行只从这里改：

- 录 / 改电表读数（抄表页、单条录入、改读数）：`record_reading` / `update_reading`
- 退租终读：`record_final_reading`（退租结算调用）
- 录 / 删水费记录：`save_water` / `delete_water`

这些入口内部负责同一套规则，调用方不用、也不该再判一遍：

- 读数链：本次读数落在 [上一条, 下一条] 之间；改中间一条联动重算下一条（顺序见 `meter_chain`）
- 读数锁定：读数 / 水费归属合同当月的承载单已结清即锁定，**只有一种口径**（`locked_keys`）；
  联动的下一条所属段结清了同样拒绝
- 同步：写完先 flush，再按归属合同重算承载单的水电行（应收低于已收拒绝、0 元未收作废）

依赖方向只有一条：本模块 → `water_fee`（水费怎么算）/ `meter_chain`（读数链怎么排）/
domain；`bill_service` 出账与 `lease_checkout` 退租结算调用本模块，本模块不 import 它们。
**不提交**：调用方负责事务，批量录入每条一个 savepoint，任一步抛错整笔回滚。
"""
from datetime import date
from decimal import Decimal
from itertools import pairwise
from typing import Iterable

from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from ..core.errors import (
    AMOUNT_OVER_LIMIT,
    AppError,
    CHECKOUT_READING_ABOVE_NEXT,
    CHECKOUT_READING_BELOW_LAST,
    CHECKOUT_READING_CONFLICT,
    LEASE_NOT_FOUND,
    METER_READING_ABOVE_NEXT,
    METER_READING_BELOW_LAST,
    METER_READING_BELOW_RECEIVED,
    METER_READING_DUPLICATE,
    METER_READING_LEASE_MISMATCH,
    METER_READING_LOCKED,
    METER_READING_NOT_FOUND,
    METER_READING_NEXT_LOCKED,
    METER_READING_REFUND_ISSUED,
    ROOM_NOT_FOUND,
    WATER_CHARGE_BELOW_RECEIVED,
    WATER_CHARGE_LOCKED,
    WATER_CHARGE_PERIOD_INVALID,
    WATER_CHARGE_REFUND_ISSUED,
    WATER_CHARGE_NOT_FOUND,
    WATER_READING_RETIRED,
)
from ..domain import bill_kind, limits, overdue
from ..domain.enums import OCCUPYING_LEASE_STATUSES
from ..domain.periods import period_range, rent_for_period
from ..domain.charges import UTILITY_KEYS, Charges, q2
from ..models.models import Bill, Lease, MeterReading, Room, WaterCharge
from ..utils.text import append_remark
from . import bill_state, locks, meter_chain, water_fee


# 只用于抄表页的人工核对提示，不参与账务金额。阈值由水电服务统一给出，
# 前端只展示提示，避免各页面各自发明「异常用量」口径。
READING_WARNING_MULTIPLIER = Decimal("3")


def _previous_period(period: str) -> str:
    year, month = (int(part) for part in period.split("-"))
    if month == 1:
        return f"{year - 1:04d}-12"
    return f"{year:04d}-{month - 1:02d}"


def _warning_context(period: str, previous_usage: Decimal) -> dict:
    if previous_usage <= 0:
        return {
            "previous_usage": float(previous_usage),
            "previous_period": period,
            "threshold": None,
            "multiplier": None,
            "zero_reference": True,
        }
    return {
        "previous_usage": float(previous_usage),
        "previous_period": period,
        "threshold": float(q2(previous_usage * READING_WARNING_MULTIPLIER)),
        "multiplier": float(READING_WARNING_MULTIPLIER),
        "zero_reference": False,
    }


def unit_price(room: Room, meter_type: str) -> Decimal:
    """房间单价优先，否则用院落默认价。

    判断用 `is not None` 而不是真值：0 是有效单价（这间房水电免费），
    `or` 会把它当成「没填」而回退到院落价，房间级免费价永远算不出来。
    """
    price = room.water_price if meter_type == "water" else room.electric_price
    if price is not None:
        return price
    return room.courtyard.water_price if meter_type == "water" else room.courtyard.electric_price


def _full_comparable_month(lease: Lease, period: str) -> bool:
    """当前账期是否由同一合同完整覆盖，可作为上次账期的资格条件。

    起租月、合同结束月按实际天数计，不作同比参考；到期后的超期占用月按整月计。
    """
    start, end = period_range(period)
    if lease.start_date > start:
        return False
    if lease.end_date < end and period <= lease.end_date.strftime("%Y-%m"):
        return False
    return True


def reading_warning_contexts(db: Session, leases: Iterable[Lease], meter_type: str, period: str) -> dict[int, dict]:
    """批量返回抄表页的同比参考，避免整页逐合同查询。"""
    eligible = {
        lease.id: lease
        for lease in leases
        if _full_comparable_month(lease, period)
    }
    if not eligible or meter_type != "electric":
        return {}
    previous_period = _previous_period(period)
    before_previous = _previous_period(previous_period)
    room_ids = list({lease.room_id for lease in eligible.values()})
    # 只用到「上账期」与链上紧挨的前一期：更早的读数即使取出来，也会因账期不相邻被跳过
    rows = (
        db.query(MeterReading.room_id, MeterReading.lease_id,
                 MeterReading.billing_month, MeterReading.usage_amount)
        .filter(
            MeterReading.room_id.in_(room_ids),
            MeterReading.meter_type == meter_type,
            MeterReading.billing_month >= before_previous,
            MeterReading.billing_month <= previous_period,
        )
        .order_by(MeterReading.room_id, MeterReading.billing_month, MeterReading.reading_date, MeterReading.id)
        .all()
    )
    result: dict[int, dict] = {}
    # 每份合同每月同表至多一条，只认链上紧挨且账期相邻的两条。
    for prev, row in pairwise(rows):
        if prev.room_id != row.room_id or prev.billing_month != before_previous:
            continue
        if row.billing_month != previous_period or row.usage_amount is None:
            continue
        lease = eligible.get(row.lease_id)
        if lease is None or lease.room_id != row.room_id or not _full_comparable_month(lease, row.billing_month):
            continue
        result[lease.id] = _warning_context(row.billing_month, Decimal(row.usage_amount))
    return result


def reading_warning_for_context(record: MeterReading | None, context: dict | None) -> dict | None:
    """用已批量取出的参考生成提示，供抄表页序列化。"""
    if record is None or record.usage_amount is None or context is None:
        return None
    usage = Decimal(record.usage_amount)
    if context.get("zero_reference"):
        if usage <= 0:
            return None
        return {
            **context,
            "usage": float(usage),
            "message": f"上个账期 {context['previous_period']} 的用电量为 0 度，本次为 {usage} 度，请再核对一次表盘。",
        }
    if context.get("threshold") is None or usage <= Decimal(str(context["threshold"])):
        return None
    return {
        **context,
        "usage": float(usage),
        "message": f"本次用电 {usage} 度，超过上个账期 {context['previous_period']} 的 {context['previous_usage']} 度的 {context['multiplier']} 倍，请再核对一次表盘。",
    }


def utility_carrier_bills(
    db: Session, room_id: int, period: str, lease_id: int, statuses, *, lock: bool = False
) -> list[Bill]:
    """某合同当月承载水电的账单（按 statuses 过滤）：月付合同的综合租金账单（含退租结算单，
    哪怕当月还没录读数、水电行为 0）。承载类型的清单是 `bill_kind.UTILITY_CARRIER_CODES`。
    与自检 `invariants` 第 6 项（meter_without_bill）同一判定。

    必须按读数归属的合同（lease_id）找：以前只按房间找，月中换租时新租客的用量
    会被写进同房间已退租上一任的结算单（同月两张承载单，取到哪张算哪张）。
    """
    query = db.query(Bill).filter(
        Bill.room_id == room_id,
        Bill.lease_id == lease_id,
        Bill.period == period,
        Bill.type.in_(bill_kind.UTILITY_CARRIER_CODES),
        Bill.status.in_(list(statuses)),
    )
    if lock:
        # 抄表同步要按 amount_received 判状态：不锁行的话，与收款并发时会拿旧的已收额
        # 把刚结清的单写回 partial（收款路径同样对账单加行锁）
        query = locks.for_update(db, query, locks.BILL, of=Bill).populate_existing()
    return query.order_by(Bill.id).all()


def utility_carrier_bill(
    db: Session, room_id: int, period: str, lease_id: int, *, reject_paid: str | None = None,
) -> Bill | None:
    """锁定并刷新承载单。收款可在录入校验之后结清账单，不能把刚结清的单当成尚未出账。"""
    statuses = (*overdue.UNSETTLED, "paid") if reject_paid else overdue.UNSETTLED
    bills = utility_carrier_bills(db, room_id, period, lease_id, statuses, lock=True)
    if reject_paid and any(b.status == "paid" for b in bills):
        raise AppError(400, f"{period} 账单已结清，请刷新后核对水电费用", reject_paid)
    return bills[0] if bills else None


def carrier_bills_by_lease(db: Session, lease_ids: Iterable[int], period: str) -> dict[int, Bill]:
    """{合同: 当月承载水电的账单}，批量查一次（列表页用，不加锁、不按状态筛未结清）。

    与 `utility_carrier_bills` 同一判定（承载类型、按合同归属），只排除作废单；
    同一合同同月有多张时取最早一张（与 `utility_carrier_bill` 的取法一致）。
    """
    ids = list(set(lease_ids))
    if not ids:
        return {}
    result: dict[int, Bill] = {}
    for bill in (
        db.query(Bill)
        .filter(
            Bill.lease_id.in_(ids),
            Bill.period == period,
            Bill.type.in_(bill_kind.UTILITY_CARRIER_CODES),
            Bill.status != "voided",
        )
        .order_by(Bill.id)
    ):
        result.setdefault(bill.lease_id, bill)
    return result


def locked_keys(db: Session, lease_ids: Iterable[int], periods: Iterable[str]) -> set[tuple[int, str]]:
    """{(合同, 账期)}：承载水电的账单已结清 → 该合同该账期的水费锁定。

    与读数锁定同一口径（`bill_kind.UTILITY_CARRIER_CODES`），批量查一次，列表不 N+1。
    """
    ids, months = list(set(lease_ids)), list(set(periods))
    if not ids or not months:
        return set()
    rows = (
        db.query(Bill.lease_id, Bill.period)
        .filter(
            Bill.lease_id.in_(ids),
            Bill.period.in_(months),
            Bill.type.in_(bill_kind.UTILITY_CARRIER_CODES),
            Bill.status == "paid",
        )
        .all()
    )
    return {(lease_id, period) for lease_id, period in rows}


def entry_leases(db: Session, period: str, courtyard_id: int | None = None) -> list[Lease]:
    """该账期要录水电的合同（抄表页的行、月度待办的范围）：占用中且与账期重叠。

    到期待退租（expired）的人还住着：超期占用的月份照常出整月租金，也要录水电。
    只看结束日会把它们滤掉，超期月的水费永远漏收、电费攒到退租才一次算。
    """
    start, end = period_range(period)
    query = (
        db.query(Lease)
        .options(joinedload(Lease.room).joinedload(Room.courtyard), joinedload(Lease.tenant))
        .filter(
            Lease.status.in_(OCCUPYING_LEASE_STATUSES),
            Lease.start_date <= end,
            or_(Lease.end_date >= start, Lease.status == "expired"),
        )
    )
    if courtyard_id:
        query = query.filter(Lease.room.has(Room.courtyard_id == courtyard_id))
    return query.all()


def missing_entries(db: Session, lease_ids: Iterable[int], period: str) -> dict[int, list[str]]:
    """{合同: 本账期还没录的项}：`electric` 是电表读数，`water` 是水费（水费记录或历史水表读数）。

    全录齐的合同不在结果里。收齐承载单后两项都锁定（`locked_keys`），所以收款前用它提醒。
    """
    ids = list(set(lease_ids))
    if not ids:
        return {}
    readings = set(
        db.query(MeterReading.lease_id, MeterReading.meter_type)
        .filter(MeterReading.lease_id.in_(ids), MeterReading.billing_month == period)
        .all()
    )
    water_charged = {
        lease_id for (lease_id,) in
        db.query(WaterCharge.lease_id).filter(WaterCharge.lease_id.in_(ids), WaterCharge.billing_month == period)
    }
    result: dict[int, list[str]] = {}
    for lease_id in ids:
        missing = []
        if (lease_id, "electric") not in readings:
            missing.append("electric")
        if lease_id not in water_charged and (lease_id, "water") not in readings:
            missing.append("water")
        if missing:
            result[lease_id] = missing
    return result


def missing_before_settle(db: Session, bill: Bill) -> list[str]:
    """这张承载单收齐前还没录的水电项；不是承载单、已结清、合同已不占用时为空。"""
    lease = bill.lease
    if (
        bill.type not in bill_kind.UTILITY_CARRIER_CODES
        or bill.status not in overdue.UNSETTLED
        or lease is None
        or lease.status not in OCCUPYING_LEASE_STATUSES
    ):
        return []
    return missing_entries(db, [lease.id], bill.period).get(lease.id, [])


def is_locked(db: Session, lease_id: int | None, period: str) -> bool:
    """该合同该账期的读数 / 水费是否锁定（承载单已结清）。空置期读数（无归属合同）不进账单，不锁。"""
    if lease_id is None:
        return False
    return (lease_id, period) in locked_keys(db, [lease_id], [period])


def _sync_carrier(
    db: Session, room_id: int, period: str, lease_id: int | None, subject: str = "读数", *, allow_paid: bool = False,
) -> None:
    """读数（或水费记录）录入/修改后，同步**归属合同**当月承载账单的水电部分。

    `subject` 只影响报错：「读数」或「水费」（water_fee 调用时），文案与错误码跟着变。

    首次记录无用量的电表基数、首次填零元水费允许已结清单（allow_paid）。
    只改水电行；租金、手工减免（discount）等其它行原样保留。水电只算归属
    这份合同的那段读数（meter_chain.lease_amounts）；空置期读数（lease_id 为空）不进
    任何账单。

    已部分收款的单：重算后应收低于已收就**拒绝**（抛 METER_READING_BELOW_RECEIVED，
    调用方整笔回滚）。以前是 floor 到已收额——差额被记成一条**正的** discount，
    账单卡在 partial、余额 0、再收 0.01 都报超额，多缴的钱也从账上消失了。
    多缴该走退款/人工处理，不能在抄表里静默吞掉。
    """

    below_code, refund_code = (
        (WATER_CHARGE_BELOW_RECEIVED, WATER_CHARGE_REFUND_ISSUED)
        if subject == water_fee.SYNC_SUBJECT
        else (METER_READING_BELOW_RECEIVED, METER_READING_REFUND_ISSUED)
    )

    if lease_id is None:
        return
    # 房间锁是抄表 / 水费写入的共同临界区：读数链跨月份、跨合同段，
    # 只锁当前读数行会让相邻段互相覆盖。抄表 / 水费 / 退租结算统一采用
    # Room → Lease → Bill；出账与这些写入通过外层合同写锁串行。
    if locks.lock_room(db, room_id) is None:
        return
    # 合同行共享锁：出账（generate_bills）对待出账合同加排他锁、在循环前一次读出全部水电金额。
    # 不排队的话，出账读完金额之后、插入这份合同的账单之前录入的读数 / 水费，这里找不到承载单就返回，
    # 出账又按旧金额建单，读数在、账单里没有，自检也不报（A-04）。加锁后先录的那边出账读得到，
    # 先出账的那边这里等它提交、找得到账单
    lease = locks.lock_lease(db, lease_id)
    if lease is None:
        return
    locked_code = WATER_CHARGE_LOCKED if subject == water_fee.SYNC_SUBJECT else METER_READING_LOCKED
    bill = utility_carrier_bill(db, room_id, period, lease_id, reject_paid=None if allow_paid else locked_code)
    if bill is None:
        return
    charges = Charges.of(bill)
    settled_lease = lease is not None and lease.status == "terminated"
    # 历史综合账单缺租金行时补齐；退租结算单的租金是按天折算后的结果，不能拿整月数补回去
    if not settled_lease:
        # 按账期口径补（rent_for_period），不是整月月租：月租折算为 0.00 的综合单（U-14）
        # 本来就没有租金行，拿整月月租补回去会凭空多收一个月
        if charges.get("rent") == 0 and lease is not None:
            charges.set("rent", rent_for_period(lease, period))

    # 水 = 历史水表读数 + 水费记录（口径归 water_fee，ADR-0010）
    amounts = water_fee.utility_amounts(db, [lease_id], period)
    for key in UTILITY_KEYS:
        charges.set(key, 0)
    for (_lid, mtype), amount in amounts.items():
        charges.set(mtype, amount)

    received = q2(bill.amount_received or 0)
    total = charges.total()
    if settled_lease and total != q2(bill.amount_due):
        # 已退租合同的欠缴决定了押金退还额（押金 − 欠缴 − 赔偿 + 多缴）。退款单已开出时
        # 改终读会让欠缴变、退款单不变；退款的重算属于 deposit_settlement 的退租算术，
        # 那里没有「对已结算合同增量重算」的入口，在这里手算一份就是 ADR-0008 说的副本。
        # 所以拒绝。押金退还单不能作废（决定 B）：要从押金多扣就改退还单金额（退租后追加扣款）。
        refund = (
            db.query(Bill)
            .filter(
                Bill.lease_id == lease.id,
                Bill.type.in_(bill_kind.REFUND_CODES),
                Bill.status != "voided",
            )
            .first()
        )
        if refund is not None:
            what = "终读" if subject == "读数" else subject
            hint = (
                f"押金已退还，不能再修改{what}，请联系管理员处理"
                if q2(refund.amount_received or 0) > 0
                else f"已生成押金退还单，不能再修改{what}；如需从押金多扣，请修改押金退还单金额（差额转退租后追加扣款）"
            )
            raise AppError(400, f"{period} {subject}归属的合同已退租结算：{hint}", refund_code)
    if total < received:
        raise AppError(
            400,
            f"{period} 账单已收款 {received}，改{subject}后应收 {total} 低于已收，不能直接改（多收的钱不会自动退）。"
            f"请先核对{subject}；确实录错了请联系管理员处理",
            below_code,
        )
    if total > limits.MONEY_MAX:
        # 账单金额列是 DECIMAL(10,2)：超限落库是 DataError 1264 → 500（U-11 / U-16）
        raise AppError(
            400,
            f"{period} 账单改{subject}后应收 {total} 超过单张账单金额上限 {limits.MONEY_MAX}，请核对",
            AMOUNT_OVER_LIMIT,
        )
    if total == 0 and received == 0 and bill.status == "unpaid":
        # 承载单只剩水电、水电又被删光（租金折算为 0 的综合单）：
        # 留一张 0 元「待收」单收不了款也不会消失（U-17 / T1 BUG-08），与「0 元不建单」一致，作废它。
        # 之后再录水电，重新出账会按当时的读数 / 水费重建
        charges.apply_to(bill)
        note = "保留收退款记录" if bill_state.cancel_remaining(db, bill) else "自动作废"
        bill.remark = append_remark(bill.remark, f"{subject}删除后应收为 0，{note}")
        return
    charges.apply_to(bill)
    # 应收变了，状态跟着 received/due 重新推进：降到恰好等于已收就是结清
    bill_state.settle(bill)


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


def reject_new_water_reading(existing: MeterReading | None) -> None:
    """水费按人计（ADR-0010）：不再新录水表读数，历史水表读数仍可改（existing 不为空）。

    唯一口径：读数写路径与批量录入的整批预检都调它（B-11，以前三处各写一份）。
    """
    if existing is None:
        raise AppError(400, "水费已改为按人数计，请在水费栏录入", WATER_READING_RETIRED)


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


def _reading_values(room: Room, mtype: str, value: Decimal, record, prev, nxt):
    """单条更正与批量追加都在这里校验链顺序、取单价和计算用量。value 已量化到分。"""
    label = _meter_label(mtype)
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
    return price, prev_value, usage, amount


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
    """新增/修改单条读数，连带重算链上**下一条**读数并同步两段的承载账单。

    读数是一条链（顺序见 meter_chain）：下一条的「上次读数」就是这一条的本次读数。
    改/补中间一条而不联动下一条，同一段用量会在两个月里各算一次（7/8/9 月 90/100/150，
    8 月改成 120 后 9 月仍按 100 起算，多收 20 吨）。所以：

    - 本次读数必须落在 [上一条, 下一条] 之间
    - 本段或下一条所属段的承载账单已结清 → 拒绝（读数锁定）
    - 部分收款的承载单，改后应收低于已收 → 由 sync 拒绝（不吞多缴）

    收费按段：只同步读数归属合同（lease_id）的承载单。
    调用方负责事务：任一步抛错都要整笔回滚（批量录入用 savepoint）。
    """
    if mtype == "water":
        reject_new_water_reading(record)
    label = _meter_label(mtype)
    # 读数统一两位小数（U-15）：schemas 已量化，这里兜底——金额、用量、落库读数用同一个值
    value = q2(value)
    when = reading_date if reading_date is not None else record.reading_date
    prev, nxt = meter_chain.neighbors(db, room.id, mtype, period, when, exclude_id=record.id if record else None)
    price, prev_value, usage, amount = _reading_values(room, mtype, value, record, prev, nxt)
    # 本段承载单已结清：改读数锁定；补录一条会计费的新读数同样无处入账（只会静默漏收）
    baseline_only = record is None and amount is None
    if not baseline_only and is_locked(db, lease_id, period):
        raise AppError(400, f"{room.room_no} 的{label}表 {period} 账单已结清，不能修改读数", METER_READING_LOCKED)
    cascade = nxt is not None and nxt.previous_reading != Decimal(value)
    if cascade and is_locked(db, nxt.lease_id, nxt.billing_month):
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
    elif record.reading != value or (reading_date is not None and record.reading_date != reading_date):
        # 人工更正后的空置读数已不再是误签时的原始输入，取消合同不得自动删除。
        record.baseline_lease_id = None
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
    _sync_carrier(db, room.id, period, record.lease_id, allow_paid=baseline_only)
    if cascade:
        _sync_carrier(db, room.id, nxt.billing_month, nxt.lease_id)
    return record


def record_baseline(db: Session, room: Room, lease: Lease, value: Decimal, operator_id: int | None):
    """签约已持有房间锁，补早期基数时也要校验并联动后面已有的读数。"""
    when, period = meter_chain.baseline_slot(lease.start_date)
    if meter_chain.segment(db, room.id, "electric", period, None) is not None:
        raise AppError(400, f"{period} 已有空置期电表读数，请先核对读数日期", METER_READING_DUPLICATE)
    record = _save_reading(db, room, "electric", period, value, record=None, lease_id=None,
                           reading_date=when, operator_id=operator_id)
    record.baseline_lease_id = lease.id
    db.flush()
    return record


def resolve_lease(db: Session, room: Room, period: str, reading_date: date | None, lease_id: int | None) -> int | None:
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


def record_reading(
    db: Session, room: Room, mtype: str, period: str, value: Decimal, reading_date: date, operator_id: int,
    lease_id: int | None = None, *, reject_existing: bool = False,
) -> tuple[MeterReading, str]:
    """写入或更新**该段**读数并重算金额；返回 (记录, 动作 created/updated)。"""
    locked_room = locks.lock_room(db, room.id)
    if locked_room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
    room = locked_room
    seg_lease = resolve_lease(db, room, period, reading_date, lease_id)
    existing = meter_chain.segment(db, room.id, mtype, period, seg_lease)
    if existing is not None and reject_existing:
        raise AppError(400, "该房间当月已录入此表读数，请使用修改功能", METER_READING_DUPLICATE)
    record = _save_reading(
        db, room, mtype, period, value,
        record=existing, lease_id=seg_lease, reading_date=reading_date, operator_id=operator_id,
    )
    return record, ("updated" if existing else "created")


def update_reading(db: Session, record: MeterReading, value: Decimal) -> MeterReading:
    """改一条已有读数的数值：读数日期与录入人保持原样，归属合同不变。"""
    room = locks.lock_room(db, record.room_id)
    if room is None:
        raise AppError(404, "抄表记录不存在", METER_READING_NOT_FOUND)
    record = (
        db.query(MeterReading)
        .filter(MeterReading.id == record.id)
        .populate_existing()
        .first()
    )
    if record is None:
        raise AppError(404, "抄表记录不存在", METER_READING_NOT_FOUND)
    return _save_reading(
        db, room, record.meter_type, record.billing_month, value,
        record=record, lease_id=record.lease_id, reading_date=None, operator_id=None,
    )


def record_final_reading(db: Session, lease: Lease, checkout: date, mtype: str, value: Decimal, operator_id: int) -> Decimal:
    """退租抄表快照：写/更新本合同当月那段抄表记录，返回重算金额。

    读数链与归属的规则在 `meter_chain`：同一个月可能有两段（上一任终读 / 新租客的读数），
    这里只动归属本合同的那段；上次读数取链上紧挨着退租日的前一条（不论属于谁）。

    终读不得小于本段**本月已录**的读数（U-09）：同合同同月只有一段，终读会覆盖它；以前取
    「上次读数」时把被覆盖的那条排除在外，9/12 已录 660、9/15 终读填 625 也被接受，
    覆盖后用量只剩 5 度。电表不会倒转，已录读数早于（或就在）退租日时，它就是终读的下限。

    终读也不得大于链上**后一条**读数（BUG-NEW-01，`checkout_reading_above_next`）。补办退租时
    本段本月已录读数的日期可能在退租日**之后**（9/12 已录 660、补办 9/10 退租）：那条是人走
    以后的读数，是终读的上限，不是要覆盖的位置。以前取邻居时把它排除（准备覆盖），上限检查
    落空，终读 670 被接受、9/12 的 660 被改写丢失。现在终读另起一条记在退租日，那条读数原样
    保留、改记空置期（`lease_id` 置空，与补办退租清理 D6 同一处理），上次读数接到终读上。
    """
    lease = locks.lock_lease_room(db, lease.id)
    if lease is None:
        raise AppError(404, "合同不存在", LEASE_NOT_FOUND)
    room = db.get(Room, lease.room_id)
    month = checkout.strftime("%Y-%m")
    existing = meter_chain.segment(db, room.id, mtype, month, lease.id)
    # 本段读数的日期在退租日之后（补办退租）：那是终读的上限，保留它、不覆盖（BUG-NEW-01）
    later_own = (
        existing
        if existing is not None and existing.reading_date is not None and existing.reading_date > checkout
        else None
    )
    if later_own is not None:
        existing = None
    prev, nxt = meter_chain.neighbors(
        db, room.id, mtype, month, checkout, exclude_id=existing.id if existing else None
    )
    prev_value = prev.reading if prev else None
    usage = (Decimal(value) - prev_value) if prev_value is not None else None
    label = "水" if mtype == "water" else "电"
    if usage is not None and usage < 0:
        raise AppError(400, f"退租{label}表读数不能小于上次读数（{prev_value}）", CHECKOUT_READING_BELOW_LAST)
    if (
        existing is not None
        and existing.reading is not None
        and Decimal(value) < Decimal(existing.reading)
    ):
        when = existing.reading_date.isoformat() if existing.reading_date else month
        raise AppError(
            400,
            f"退租{label}表读数不能小于本月已录的读数（{existing.reading}，{when}）",
            CHECKOUT_READING_BELOW_LAST,
        )
    if nxt is not None and Decimal(nxt.reading) < Decimal(value):
        when = nxt.reading_date.isoformat() if nxt.reading_date else nxt.billing_month
        raise AppError(
            400, f"退租{label}表读数不能大于之后已录的读数（{nxt.reading}，{when}）",
            CHECKOUT_READING_ABOVE_NEXT,
        )
    # 只有终读改变下一段基数时才需要检查锁定并重算，已结清且基数没变的段不受影响。
    cascade = nxt is not None and nxt.previous_reading != Decimal(value)
    if cascade and nxt.lease_id is not None and nxt.lease_id != lease.id and is_locked(db, nxt.lease_id, nxt.billing_month):
        when = nxt.reading_date.isoformat() if nxt.reading_date else nxt.billing_month
        raise AppError(
            400,
            f"退租{label}表终读之后已录的读数（{nxt.reading}，{when}）以它为上次读数，该段账单已结清，不能写入终读",
            METER_READING_NEXT_LOCKED,
        )
    if later_own is not None:
        # 改记空置期（与补办退租清理 D6 同一处理）。唯一键是 (房, 表, 月, 合同或空置)，
        # 该月已有一条空置期读数就放不下——拒绝，交人工核对，不覆盖任何一条
        if meter_chain.segment(db, room.id, mtype, month, None) is not None:
            raise AppError(
                400,
                f"{month} 已有空置期{label}表读数，无法保留 {later_own.reading_date.isoformat()} 的读数"
                f"（{later_own.reading}），请先在抄表记录中核对后再办理退租",
                CHECKOUT_READING_CONFLICT,
            )
        later_own.lease_id = None
        db.flush()  # 先腾出本合同在该月的唯一键位置，下面再插终读
    # 覆盖本月已录的读数时沿用它首次录入时冻结的单价快照，与改读数（_save_reading）同一口径；
    # 以前取当前价，调价后办退租会把整段用量按新价重算（A-08）。新开的一条才取当前生效价
    price = existing.unit_price if existing is not None and existing.unit_price is not None else unit_price(room, mtype)
    amount = q2(usage * price) if usage is not None else Decimal("0")
    # 与抄表录入同一道上限（U-16）：终读输错一位，以前落库 DataError 1264 → 退租 500（A-12）
    _check_amount(room, label, amount)

    if existing:
        existing.lease_id = lease.id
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
                lease_id=lease.id,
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
    # 退租日早于链上已有的下一条读数（先录了新租客/月底读数再补办退租）：下一条的
    # 「上次读数」变成了这次终读，用量与金额跟着重算，并同步它归属合同的承载账单。
    if cascade and nxt.lease_id != lease.id:
        nxt_usage = Decimal(nxt.reading) - Decimal(value)
        nxt.previous_reading = value
        nxt.usage_amount = nxt_usage
        nxt.amount = q2(nxt_usage * Decimal(nxt.unit_price if nxt.unit_price is not None else price))
        _check_amount(room, label, nxt.amount)
        db.flush()
        if nxt.lease_id is not None:
            _sync_carrier(db, room.id, nxt.billing_month, nxt.lease_id)
    return amount


def _check_water(lease: Lease, period: str, adults, children, amount) -> None:
    water_fee.check_input(adults, children, amount)
    if not water_fee.covers_period(lease, period):
        raise AppError(
            400, f"合同 {lease.lease_no} 在 {period} 没有占用房间，不能录水费", WATER_CHARGE_PERIOD_INVALID
        )


def _lock_entry_batch(db: Session, period: str, items, *, with_courtyard: bool = False):
    """仅供 run_lease_write 内的批量录入。与出账同序取锁，在锁内区分需要联动的账单。"""
    ids = {item.lease_id for item in items}
    if len(ids) < 2 or None in ids or len(ids) != len(items):
        return None
    locks.new_round(db)
    room_ids = [r for (r,) in db.query(Lease.room_id).filter(Lease.id.in_(ids))]
    rooms = {r.id: r for r in locks.lock_rooms(db, room_ids, with_courtyard=with_courtyard)}
    leases = {lease.id: lease for lease in locks.lock_leases(db, ids)}
    if len(leases) != len(ids) or any(lease.room_id not in rooms for lease in leases.values()):
        return None
    return rooms, leases, carrier_bills_by_lease(db, ids, period)


def insert_new_water(db: Session, period: str, items, operator_id: int) -> dict[int, WaterCharge]:
    """只合并未出账的首次录入。返回已写入的合同，更新、联动和错误行仍走逐条路径。"""
    batch = _lock_entry_batch(db, period, items)
    if batch is None:
        return {}
    _, leases, carriers = batch
    existing = water_fee.charge_amounts(db, leases, period)
    new = []
    for item in items:
        if item.lease_id in carriers or item.lease_id in existing:
            continue
        try:
            _check_water(leases[item.lease_id], period, item.adults, item.children, item.amount)
        except AppError:
            continue
        new.append(item)
    return water_fee.insert_new(db, leases, period, new, operator_id) if new else {}


def try_append_electric(db: Session, period: str, items, operator_id: int, default_date: date):
    """不同房间、指定合同的纯电表批次，先合并无承载单且严格追加到链末的行。

    返回已写入的房间和整批核对参考。自动归属、同房多段或含历史水表时返回 None，
    由调用方先按原顺序检查整批冲突。其余未写入的行一律经 record_reading 逐条处理。
    """
    if any(item.meter_type != "electric" for item in items) or len({i.room_id for i in items}) != len(items):
        return None
    batch = _lock_entry_batch(db, period, items, with_courtyard=True)
    if batch is None:
        return None
    rooms, leases, carriers = batch
    bounds = meter_chain.bounds_by_room(db, rooms, "electric")
    rows = []
    for item in items:
        room = rooms.get(item.room_id)
        if room is None or item.lease_id in carriers:
            continue
        prev = bounds[room.id][0] if room.id in bounds else None
        if prev is not None and prev.billing_month >= period:
            continue  # 修改、同月换租或历史补录可能需要联动下一段
        when = item.reading_date or default_date
        try:
            lease_id = resolve_lease(db, room, period, when, item.lease_id)
            value = q2(item.reading)
            price, previous, usage, amount = _reading_values(room, "electric", value, None, prev, None)
        except AppError:
            continue
        rows.append(dict(
            room_id=room.id, lease_id=lease_id, meter_type="electric", billing_month=period,
            reading_date=when, reading=value, previous_reading=previous, unit_price=price,
            usage_amount=usage, amount=amount, operator_id=operator_id,
        ))
    contexts = reading_warning_contexts(db, leases.values(), "electric", period)
    if rows:
        # 显式写入 NULL，避免有无基数交错时 ORM 按列集合把 INSERT 拆回逐行执行。
        db.execute(MeterReading.__table__.insert(), rows)
    return {r["room_id"]: (MeterReading(**r), rooms[r["room_id"]].room_no) for r in rows}, contexts


def save_water(
    db: Session,
    lease: Lease,
    period: str,
    *,
    adults: int | None = None,
    children: int | None = None,
    amount=None,
    operator_id: int | None = None,
) -> WaterCharge:
    """页面录水费（新增或更新）：占用期校验 → 锁定 → 写记录 → 同步承载账单。

    规则与读数录入一致：承载账单已结清 → 锁定；已部分收款的承载单改后应收低于已收 →
    由同步拒绝（不吞多缴）。**不提交**：调用方负责事务，批量录入每条一个 savepoint。
    """
    locked_lease = locks.lock_lease_room(db, lease.id)
    if locked_lease is None:
        raise AppError(404, "合同不存在", LEASE_NOT_FOUND)
    lease = locked_lease
    _check_water(lease, period, adults, children, amount)
    existing = water_fee.find(db, lease.id, period)
    charges_money = adults is not None or (amount is not None and Decimal(amount) > 0)
    zero_entry = existing is None and not charges_money
    if not zero_entry and is_locked(db, lease.id, period):
        raise AppError(400, f"合同 {lease.lease_no} {period} 账单已结清，不能修改水费", WATER_CHARGE_LOCKED)
    record = water_fee.upsert(db, lease, period, adults=adults, children=children, amount=amount, operator_id=operator_id)
    _sync_carrier(db, lease.room_id, period, lease.id, subject=water_fee.SYNC_SUBJECT, allow_paid=zero_entry)
    return record


def delete_water(db: Session, record: WaterCharge) -> None:
    """删除水费记录并同步承载账单。承载账单已有收款（部分或结清）时拒绝。**不提交。**"""

    room = locks.lock_room(db, record.room_id)
    if room is None:
        raise AppError(404, "水费记录不存在", WATER_CHARGE_NOT_FOUND)
    record = (
        db.query(WaterCharge)
        .filter(WaterCharge.id == record.id)
        .populate_existing()
        .first()
    )
    if record is None:
        raise AppError(404, "水费记录不存在", WATER_CHARGE_NOT_FOUND)
    lease = locks.lock_lease(db, record.lease_id)
    # 删除按实收金额判定。锁内校验后同步，保留零应收、零实收时原有的删除行为。
    carriers = utility_carrier_bills(db, record.room_id, record.billing_month, record.lease_id,
                                     (*overdue.UNSETTLED, "paid"), lock=True)
    if any(q2(b.amount_received or 0) > 0 for b in carriers):
        raise AppError(
            400, f"{record.billing_month} 账单已有收款，不能删除水费，请改为修改金额", WATER_CHARGE_LOCKED
        )
    period = record.billing_month
    db.delete(record)
    db.flush()
    if lease is not None:
        _sync_carrier(db, lease.room_id, period, lease.id, subject=water_fee.SYNC_SUBJECT, allow_paid=True)
