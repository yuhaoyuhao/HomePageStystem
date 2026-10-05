"""建单与出账：把合同变成账单。

账单形态
--------
* 平房只有月付（决定 D1）：一张 rent 账单 = 租金 + 当月水电。
  季付/半年付/年付的周期单、独立水电杂费单（utility）与固定费用的代码已移除。

金额一律经 domain/charges.py 的行项目求和得出，这里不直接写 amount_due（ADR-0002）。

这个文件原来还装着另外四个 module，已按职责分出去：

* **账期与按日折算** → `domain/periods.py`。约 92 行纯函数，一个库都不查，
  却和出账引擎挤在一起——改折算要先通读半个出账。现在测试直接 import 领域层。
* **押金实收 / 多缴 / 台账 / 退租算术** → `services/deposit_settlement.py`。
  「多缴」这个概念此前散在 7 个文件里，没有所有者。
* **收付款入账** → `services/payment_service.py`（一直都在，只是这里曾有旁路）。
* **合同状态推进** → `services/lease_lifecycle.py`。

剩下的这些都在这里，因为它们共享同一件事：读合同 → 写账单。
"""
import calendar
from datetime import date, timedelta
from decimal import Decimal
from typing import Iterable

from ..core.errors import (
    AMOUNT_OVER_LIMIT,
    AppError,
    CHECKOUT_DATE_INVALID,
    CHECKOUT_READING_ABOVE_NEXT,
    CHECKOUT_READING_BELOW_LAST,
    CHECKOUT_READING_CONFLICT,
    LEASE_NOT_CHECKOUTABLE,
)
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from ..domain import bill_kind, limits, overdue
from ..domain import periods
from ..domain.charges import UTILITY_KEYS, Charges, q2
from ..domain.clock import Clock
from ..domain import clock as clock_module
from ..models.models import Bill, Lease, MeterReading, OperationLog, PaymentRecord, Room, WaterCharge
from ..utils.seq import next_no
from ..utils.text import append_remark
from ..domain.enums import LIVE_LEASE_STATUSES, OCCUPYING_LEASE_STATUSES
from . import deposit_settlement, meter_chain, water_fee
from .occupancy import sync_rooms
from .settings import grace_days

def unit_price(room: Room, meter_type: str) -> Decimal:
    """房间单价优先，否则用院落默认价。

    判断用 `is not None` 而不是真值：0 是有效单价（这间房水电免费），
    `or` 会把它当成「没填」而回退到院落价，房间级免费价永远算不出来。
    """
    price = room.water_price if meter_type == "water" else room.electric_price
    if price is not None:
        return price
    return room.courtyard.water_price if meter_type == "water" else room.courtyard.electric_price


def is_overstay_period(lease: Lease, period: str) -> bool:
    """该账期是否为「超期占用」月：合同已到期（expired）未办退租，且账期在到期月之后。

    合同到期不等于人搬走（CONTEXT.md「到期待退租」）。人还住着的月份按原月租**整月**
    逐月出账——以前出账条件
    `end_date >= 账期首日` 把这些月份整月挡掉，退租月却又按天收，中间月份白住。

    到期月本身仍按原规则折算到到期日；退租月由退租结算按天折算（它会调整或作废
    这里出的当月租金单）。续约收口的旧合同是 terminated，不算超期。
    """
    return (
        lease.status == "expired"
        and lease.checkout_date is None
        and period > lease.end_date.strftime("%Y-%m")
    )


def rent_for_period(lease: Lease, period: str) -> Decimal:
    """某账期该合同的租金行金额：超期占用月按月租整月，其余按与租期重叠的天数折算。

    出账、抄表同步补租金行、续约承接超期单三处都按这个口径重算租金，不各写一份。
    """
    if is_overstay_period(lease, period):
        return q2(lease.rent_price)
    return periods.month_rent(lease, period)[0]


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


def create_deposit_bill(
    db: Session,
    lease: Lease,
    amount: Decimal | None = None,
    due_date: date | None = None,
    remark: str = "签约押金",
    line: str = bill_kind.HOUSE_DEPOSIT_LINE,
    period: str | None = None,
) -> Bill | None:
    """生成押金账单，让押金像租金一样有收付记录可查。

    签约时不传 amount，按合同押金全额开；续约上调押金时传差额（amount），只收多出的
    那部分——原押金沿接续链继承，不重复收取。

    `line` 选押金种类：房屋押金（`deposit`）或电费押金（`electric_deposit`，ADR-0010）。
    两种都是 type=deposit 的账单，各开各的、各收各的；「本合同已有同种押金单就不再开」
    按种类判断——否则续约同时上调房屋押金与电费押金时，第二张差额单会被第一张挡掉。
    电费押金的金额规则（默认值、差额、补开）在 `lease_creation`，这里只建单。

    「押金」这个概念的所有权在 `deposit_settlement`；建单动作在这里，因为它要穿过
    `create_bill`（单号、费用行项目、唯一写入口），而那个 module 不该反过来依赖本文件。
    """
    if line not in bill_kind.DEPOSIT_LINES:
        raise ValueError(f"未知的押金种类：{line}")
    if amount is None:
        amount = lease.electric_deposit if line == bill_kind.ELECTRIC_DEPOSIT_LINE else lease.deposit
    deposit = q2(amount or 0)
    if deposit <= 0:
        return None
    for exists in (
        db.query(Bill)
        .filter(Bill.lease_id == lease.id, Bill.type == bill_kind.DEPOSIT_CODE, Bill.status != "voided")
        .all()
    ):
        if bill_kind.deposit_line(exists.detail) == line:
            return exists
    return create_bill(
        db, lease, bill_kind.DEPOSIT_CODE, period or lease.start_date.strftime("%Y-%m"),
        Charges.single(line, deposit), due_date or lease.start_date, remark=remark,
    )


def lease_unpaid_total(
    db: Session,
    lease_id: int,
    exclude_types: list[str] | None = None,
    up_to_period: str | None = None,
) -> Decimal:
    """合同未收合计。

    up_to_period 给定时只算该账期及之前（退租结算用）：人已经离开，未来账期不追缴，
    没收的那部分不是欠款，更不能从押金里扣。无账期（period 为空）的手工单按当期
    算——宁可多算，也不能让欠款从押金里漏出去。
    """
    query = db.query(func.coalesce(func.sum(Bill.amount_due - Bill.amount_received), 0)).filter(
        Bill.lease_id == lease_id, Bill.status.in_(overdue.UNSETTLED)
    )
    # 押金退还是房东欠租客的，永远不算租客欠款
    query = query.filter(Bill.type.notin_(bill_kind.REFUND_CODES))
    if exclude_types:
        query = query.filter(Bill.type.notin_(exclude_types))
    if up_to_period:
        query = query.filter(or_(Bill.period.is_(None), Bill.period <= up_to_period))
    return query.scalar()


# 出账的操作日志：`POST /bills/generate` 把 generate_bills 的整个结果（含 skipped）记在这里。
# 「哪些合同哪个账期因金额超上限被跳过」没有别的持久记录，自检的说明从这里查（over_limit_skips）。
GENERATE_LOG_MODULE = "账单"
GENERATE_LOG_ACTION = "生成月度账单"


def over_limit_skips(db: Session, months: Iterable[str]) -> set[tuple[int, str]]:
    """{(合同, 账期)}：出账时因应收超过单张账单上限被跳过（U-11）的合同与账期，取自出账日志。

    只用来给自检第 6 项（抄表/水费没有承载账单）的说明补一句原因（T3u Q3）：那两条提示
    说的是同一件事，不说明的话房东看到「数据完整性报红」却不知道根子在出账跳过。
    不影响任何判定；后来改小租金/读数重新出了账的，那一项自然不再报，也就用不上这句说明。
    """
    wanted = sorted(set(months))
    if not wanted:
        return set()
    period_col = func.json_unquote(func.json_extract(OperationLog.detail, "$.period"))
    rows = (
        db.query(OperationLog.detail)
        .filter(
            OperationLog.module == GENERATE_LOG_MODULE,
            OperationLog.action == GENERATE_LOG_ACTION,
            period_col.in_(wanted),
        )
        .all()
    )
    found: set[tuple[int, str]] = set()
    for (detail,) in rows:
        if not isinstance(detail, dict):
            continue
        for item in detail.get("skipped") or []:
            try:
                found.add((int(item["lease_id"]), str(detail["period"])))
            except (KeyError, TypeError, ValueError):
                continue
    return found


def generate_bills(db: Session, period: str) -> dict:
    """为某账期生成账单（幂等：同合同同账期同类型已存在则跳过）。

    - 租金每月一张（平房只有月付），首末月按实际天数折算；当月水电并入同一张综合账单。
    - 到期待退租（expired）的合同：到期月按天折算到到期日；之后每个月是「超期占用」，
      按原月租整月逐月出账（`is_overstay_period`），直到办理退租结算。
    - 已退租的合同（含续约收口的旧合同）仍补出**退租日及之前**漏出的账期，按退租日
      折算（`periods.lease_occupied_end`）。退租账期本身已由退租结算出单，下面的
      「已存在」判断会跳过它；取消的合同（checkout_date 早于起租日，从未入住）不出账。

    并发：先查后插在两个会话同时出同一账期时会各插一份（没有唯一约束兜底）。所以先对
    待出账合同行加 `FOR UPDATE`（按 id 顺序，避免交叉死锁），后到者等前者提交后才往下走；
    「已存在」判断用加锁读（FOR SHARE），读的是最新已提交的账单，而不是事务快照。
    """
    start, end = periods.period_range(period)
    leases = (
        db.query(Lease)
        .filter(
            Lease.start_date <= end,
            or_(
                # 生效中：账期与租期重叠即出账。到期落在月中时，
                # 末月只出到到期日为止（month_rent 会按天折算），否则末月永远漏收
                and_(Lease.status.in_(LIVE_LEASE_STATUSES), Lease.end_date >= start),
                # 到期待退租：人还住着，到期月之后的账期按超期占用逐月出账
                Lease.status == "expired",
                # 已退租：只补退租日及之前的账期；checkout_date < start_date 是取消的合同
                and_(
                    Lease.status == "terminated",
                    Lease.checkout_date.isnot(None),
                    Lease.checkout_date >= start,
                    Lease.checkout_date >= Lease.start_date,
                ),
            ),
        )
        .order_by(Lease.id)
        .with_for_update()
        .populate_existing()
        .all()
    )
    if not leases:
        db.commit()
        return {"period": period, "created_count": 0, "created": [], "skipped_count": 0, "skipped": []}

    lease_ids = [lease.id for lease in leases]
    # 本账期的未作废账单：用来判「已存在」（同合同同账期已有租金单则跳过）
    rows = (
        db.query(Bill.lease_id, Bill.type)
        .filter(
            Bill.lease_id.in_(lease_ids),
            Bill.period == period,
            Bill.status != "voided",
        )
        .with_for_update(read=True)
        .all()
    )
    exist_map = {(lease_id, btype) for lease_id, btype in rows}
    # 读数按「段」归属合同（meter_chain）：月中换租时上一任的终读归上一任、新租客的
    # 月底读数归新租客，各收各的。以前按房间取整月读数、再用「月中退租的房间整月水电
    # 已并入结算单」的特例挡掉新租客，结果新租客那段水电整段漏收。
    # 水费按人计（ADR-0010）：水 = 历史水表读数金额 + 水费记录，口径归 water_fee
    reading_totals = water_fee.utility_amounts(db, lease_ids, period)

    created = []
    # 金额超过 DECIMAL(10,2) 的合同跳过并报告（U-11）：以前落库时 MySQL 报 1264 → 500，
    # 而且整批回滚，同账期其他合同的账单一起没出
    skipped: list[dict] = []
    days_in_month = calendar.monthrange(*map(int, period.split("-")))[1]

    def _over_limit(lease: Lease, btype: str, charges: Charges) -> bool:
        total = charges.total()
        if total <= limits.MONEY_MAX:
            return False
        skipped.append({
            "lease_id": lease.id, "lease_no": lease.lease_no, "room_id": lease.room_id, "type": btype,
            "amount": float(total),
            "reason": f"应收 {total} 超过单张账单金额上限 {limits.MONEY_MAX}，已跳过，请核对租金与读数",
        })
        return True

    for lease in leases:
        due = date(*map(int, period.split("-")), min(lease.payment_day, days_in_month))
        if lease.start_date > start:
            due = max(due, lease.start_date)

        if (lease.id, "rent") in exist_map:
            continue

        # ---- 租金（超期占用月按整月，其余按与租期重叠的天数折算）+ 当月水电 ----
        overstay = is_overstay_period(lease, period)
        rent_total = rent_for_period(lease, period)
        utility = Charges()
        for mtype in periods.METER_TYPES:
            utility.set(mtype, reading_totals.get((lease.id, mtype), Decimal("0")))

        # 综合单承载当月水电：租金折算为 0.00（月租极小、只住 1 天）时水电照出，
        # 不能整张丢（U-14）——以前 `rent_total > 0` 把水电一起挡掉，读数无处入账
        if rent_total > 0 or utility.total() > 0:
            charges = Charges.single("rent", rent_total)
            for key in UTILITY_KEYS:
                charges.set(key, utility.get(key))
            overstay_note = f"（超期占用：合同已于 {lease.end_date} 到期，未办退租，按月租整月计）"
            head = "月度账单：" + charges.describe() + (overstay_note if overstay else "")
            if not _over_limit(lease, "rent", charges):
                b = create_bill(db, lease, "rent", period, charges, due, remark=head)
                created.append({"bill_no": b.bill_no, "room_id": lease.room_id, "type": "rent", "amount": float(b.amount_due)})

    db.commit()
    return {
        "period": period, "created_count": len(created), "created": created,
        "skipped_count": len(skipped), "skipped": skipped,
    }


def hand_over_overstay(db: Session, old: Lease, new: Lease) -> list[Bill]:
    """续约承接（U-03 / D-01）：原合同到期月之后已出的出账周期单、读数、水费记录转给接续合同。

    到期未退的合同在超期占用月份逐月出了整月租金单（`is_overstay_period`）；之后补办续约，
    接续合同从原到期日 + 1 起算，这些月份本该由它出账。以前续约只把原合同收口为已退租：

    - 原合同名下未收的超期单成了孤儿（已退租账期之后的周期单不追缴，自检第 7 项报红）
    - 给接续合同补出同一账期时看不到原合同那张，同月租金收两遍

    现在把这些单据**改挂**到接续合同名下，而不是作废重开：已收的钱连同流水留在原单上，
    不丢、不用退了再收；接续合同出账时按「同合同同账期已存在」幂等跳过，同月只有一张租金单。
    租金行按接续合同的条款重算（`rent_for_period`：月租可能在续约时调整）；
    重算后应收低于已收的（续约降租）：已预收结清的单不动金额，只记备注，交人工退差；
    部分收款的单按「不 floor」（ADR-0005）落到新公平值并结清，多缴记 `detail.overpaid_out`，
    备注写明多缴额交人工退还或抵扣（G2，T1u 第二轮「待确认」1）。
    读数与水费记录随账单一起改挂，否则承载关系断开（自检第 6 项报红、同步写不到账单上）。

    只处理账期**晚于原合同到期月**的单据：到期月本身原合同按天折算到到期日，接续合同从
    次日起另出，本来就是两份。手工开的赔偿 / 其他等单据属于租客与原合同的约定，不动。
    """
    from ..utils.timez import now

    end_month = old.end_date.strftime("%Y-%m")
    moved = (
        db.query(Bill)
        .filter(
            Bill.lease_id == old.id,
            Bill.period > end_month,
            Bill.type.in_(bill_kind.BILLING_CYCLE_CODES),
            Bill.status != "voided",
        )
        .order_by(Bill.period, Bill.id)
        .with_for_update()
        .all()
    )
    for bill in moved:
        bill.lease_id = new.id
        note = f"续约承接：原合同 {old.lease_no} 超期占用单转由 {new.lease_no} 承接"
        if bill.type == "rent":
            charges = Charges.of(bill)
            charges.set("rent", rent_for_period(new, bill.period))
            received = q2(bill.amount_received or 0)
            total = charges.total()
            if total == 0 and received == 0:
                # 接续合同这个月并不占用（例如续到的结束日早于这个预出的账期）
                charges.apply_to(bill)
                bill.status = "voided"
                note += "；新合同该月无租期，作废"
            elif total < received and bill.status == "paid":
                # 已预收结清的单（CONTEXT「超期占用」）：金额不动，差额交人工退
                note += f"；按新合同应收 {total} 低于已收 {received}，金额未改，差额请人工退还"
            elif total < received:
                # 部分收款单降租后已收超过新应收（待确认 1）：按 ADR-0005「不 floor」，应收落到
                # 新公平值、结清，高出部分是多缴，记在来源单 `overpaid_out`（与退租重算同一口径）。
                # 若金额不动，单子仍 partial、照算欠款与逾期，备注却叫人退钱——方向相反
                out = q2(received - total)
                charges.set_meta(overpaid_out=out)
                charges.apply_to(bill)
                bill.status = "paid"
                bill.paid_at = bill.paid_at or now()
                note += f"，按新合同重算应收 {total}；续约降租后多缴 {out}，需人工退还或抵扣"
            else:
                charges.apply_to(bill)
                note += f"，按新合同重算应收 {total}"
                if received > 0 and received >= total:
                    bill.status = "paid"
                    bill.paid_at = bill.paid_at or now()
                elif received > 0:
                    bill.status = "partial"
        bill.remark = append_remark(bill.remark, note)
    for model in (MeterReading, WaterCharge):
        db.query(model).filter(model.lease_id == old.id, model.billing_month > end_month).update(
            {model.lease_id: new.id}, synchronize_session=False
        )
    db.flush()
    return moved


# ---------------- 退租结算 ----------------
def _record_final_reading(db: Session, lease: Lease, checkout: date, mtype: str, value: Decimal, operator_id: int) -> Decimal:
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
    room = lease.room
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
    price = unit_price(room, mtype)
    amount = q2(usage * price) if usage is not None else Decimal("0")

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
    if nxt is not None and nxt.lease_id != lease.id:
        nxt_usage = Decimal(nxt.reading) - Decimal(value)
        nxt.previous_reading = value
        nxt.usage_amount = nxt_usage
        nxt.amount = q2(nxt_usage * Decimal(nxt.unit_price if nxt.unit_price is not None else price))
        db.flush()
        if nxt.lease_id is not None:
            sync_combined_bill_after_reading(db, room.id, nxt.billing_month, nxt.lease_id)
    return amount


def _carried_adjustments(original: Charges | None, new_rent: Decimal, received: Decimal) -> dict[str, Decimal]:
    """退租折算时带到新应收上的手工调整：`{"discount": 减免, "surcharge": 调增}`。

    - **减免**：原 discount 负数行 × 新租金 / 原租金行。只带负数行：历史数据里可能有正数
      discount（以前「应收不低于已收」的 floor 抬额），那不是房东给的优惠，带过去会把多缴吃掉。
    - **调增**（surcharge）：**全额保留，不折算**（用户决定）。手工调高应收一般是一笔额外加收
      （损坏、杂项等），与住了几天无关；以前整行丢掉（9 月 1000 调到 1200、15 号退租只结 500），
      后来一度按比例带入且「不低于已收里的调增」，结果同一张单没收结 600、收清结 700——应收取决于
      交没交钱，不公平。现在一律 500 + 200 = 700，已收超出的部分照常是多缴。

    `received`（结算前已收）目前不参与计算：调增全额保留后，结算应收与收款进度无关。
    """
    out = {"discount": Decimal("0"), "surcharge": Decimal("0")}
    if original is None:
        return out
    old_rent = original.get("rent")
    if old_rent <= 0 or new_rent <= 0:
        return out
    # 先乘后除（× 新租金 ÷ 原租金）：先算比例再乘会在恰好半分的边界上舍错一分
    new_rent = Decimal(new_rent)
    discount = original.get("discount")
    if discount < 0:
        out["discount"] = q2(max(discount * new_rent / old_rent, -new_rent))
    surcharge = original.get("surcharge")
    if surcharge > 0:
        out["surcharge"] = q2(surcharge)
    return out


def _void_bills(db: Session, query, note: str) -> None:
    """作废一批账单并追加原因备注（避开跨库差异，逐条改写）。"""
    for bill in query.all():
        bill.status = "voided"
        bill.remark = append_remark(bill.remark, note)


def _settle_to(bill: Bill, charges: Charges, checkout: date) -> Decimal:
    """把一张已有收款的单改写成退租后的公平构成，返回这张单的多缴（已收 − 公平应收，≥0）。

    **不 floor**（U-04）：以前「应收不低于已收」，差额只能落成一条**正的** discount 行
    （amount_due 必须等于行项目之和），明细里看不到真实的租金折算与水电，收入分桶也跟着
    错（正 discount 归「其他」）。现在应收就是公平值，已收高出的部分是租客多缴：记在
    这张单自己的 `detail.overpaid_out`（E1 追溯用），随押金退还单退回或挪去抵欠。
    自检第 3 项对已退租合同豁免「已收 > 应收」，正是为这种单。
    """
    received = q2(bill.amount_received)
    target = charges.total()
    out = q2(max(received - target, Decimal("0")))
    if out > 0:
        charges.set_meta(overpaid_out=out)
    charges.apply_to(bill)
    if received >= bill.amount_due:
        bill.status = "paid"
        bill.paid_at = bill.paid_at or checkout
    elif received > 0:
        bill.status = "partial"
    else:
        bill.status = "unpaid"
    return out


def checkout_settlement(
    db: Session,
    lease: Lease,
    checkout: date | None,
    compensation: Decimal,
    electric_reading: Decimal | None,
    operator_id: int,
    remark: str | None = None,
    clock: Clock | None = None,
    water_adults: int | None = None,
    water_children: int | None = None,
    water_amount: Decimal | None = None,
    dry_run: bool = False,
) -> dict:
    """退租结算。水费不再抄表（ADR-0010）：人数（`water_adults` + 可省略的 `water_children`）
    与 `water_amount` 二选一，给了就
    写/更新退租账期的水费记录并计入结算；都不给则按该账期已录的水费（含历史水表读数）计。
    电表照旧可传终读 `electric_reading`。

    `dry_run=True` 是退租预览（D3）：**同一套计算**完整走一遍（抄表快照、折算、作废、
    押金抵扣、开单），算出结果后整个事务回滚，不提交、不写日志。单号序列（`sys_sequence`）
    在同一个 InnoDB 事务里，回滚后一并退回，不占号；只有自增 id 会留下空洞（InnoDB 的
    AUTO_INCREMENT 不随回滚退回，无业务含义）。预览里本次新开的单（结算单、退租赔偿单、
    押金退还单）`bill_id` 为空——回滚后它们不存在。没有第二份算法，所以预览 == 随后的
    正式退租（前提是两次之间数据没变）。
    """
    # 合同行锁：两个退租请求同时到达时，后到者在这里等前者提交，再读到 terminated 被拒。
    # 不锁的话两边都通过下面的状态判断，各开一张押金退还单（押金退两次）。
    # FOR UPDATE 是当前读；populate_existing 让会话里已加载的 lease 被最新值覆盖，
    # 否则状态判断读的还是锁之前的快照。
    lease = (
        db.query(Lease).filter(Lease.id == lease.id).with_for_update().populate_existing().one()
    )
    today_ = (clock or clock_module.current()).today()
    checkout = checkout or today_
    if checkout < lease.start_date:
        raise AppError(400, "退租日期不能早于合同开始日期", CHECKOUT_DATE_INVALID)
    if checkout > today_:
        raise AppError(400, "退租日期不能晚于今天", CHECKOUT_DATE_INVALID)
    # 可办理退租结算的合同状态 = OCCUPYING_LEASE_STATUSES：到期未退约的也必须能走结算，
    # 否则押金退不了、超期租金收不到。
    if lease.status not in OCCUPYING_LEASE_STATUSES:
        raise AppError(400, "该合同已退租或状态异常，无法办理退租", LEASE_NOT_CHECKOUTABLE)

    period = checkout.strftime("%Y-%m")
    created_bills: list[str] = []
    created_ids: set[int] = set()

    # 0. 补办退租（D6）：退租账期之后人已经不在了。该合同那些账期的水费记录删除、读数解除
    # 归属（读数链保留，按空置期处理）；承载账单随下面第 3 步「作废未来账期」一起作废。
    # 不清理的话水费/读数没有承载单，自检第 6 项永久报红。先于终读做：终读重算「下一条」
    # 读数时，已解除归属的下一条不再同步本合同的账单。
    purged_water = water_fee.purge_after(db, lease.id, period)
    detached_readings = meter_chain.detach_after(db, lease.id, period)

    # 1. 退租抄表快照（只有电表；水费按人计，见下）
    final = Charges()
    if electric_reading is not None:
        final.set("electric", _record_final_reading(db, lease, checkout, "electric", electric_reading, operator_id))
    # 退租账期的水费：给了人数/金额就写进水费记录（不查锁定——下面的结算会把已收的承载单
    # 重算到公平值，多退少补）。之后统一按 water_fee 的口径取：历史水表读数 + 水费记录
    if water_adults is not None or water_children is not None or water_amount is not None:
        water_fee.upsert(
            db, lease, period, adults=water_adults, children=water_children, amount=water_amount,
            operator_id=operator_id,
        )
    # 没带电表读数 / 没另录水费：回退当月已录的金额——不回退的话公平值按 0 算，
    # 已收的当月水电会被当成「全额多缴」退掉，租客白用水电。
    # 只算归属本合同的那段：月中换租时同月另一段是别人的用量
    db.flush()
    recorded = water_fee.utility_amounts(db, [lease.id], period)
    final.set("water", q2(recorded.get((lease.id, "water"), Decimal("0"))))
    if electric_reading is None:
        final.set("electric", q2(recorded.get((lease.id, "electric"), Decimal("0"))))

    # 2. 当期租金按住满天数折算（与出账同一个 prorate 口径）
    occupied_days, days_in_month = periods.occupied_days_in(period, lease.start_date, checkout)
    prorated = periods.prorate(lease.rent_price, occupied_days, days_in_month)

    overpaid = Decimal("0")
    # 租金单在本次结算改动之前的费用构成与已收：手工减免 / 调增要按折算比例带到新的应收上
    # （调增全额保留，`_carried_adjustments`）。结算过程中会改写调整行，先拍快照。
    rent_rows = db.query(Bill).filter(Bill.lease_id == lease.id, Bill.type == "rent", Bill.status != "voided").all()
    original_rent = {b.id: Charges.of(b) for b in rent_rows}
    original_received = {b.id: q2(b.amount_received) for b in rent_rows}

    settle = Charges.single("rent", prorated)
    for key in UTILITY_KEYS:
        settle.set(key, final.get(key))
    checkout_remark = (
        f"退租结算：租金{prorated}（{occupied_days}/{days_in_month}天）"
        + ("" if final.total() == 0 else " + " + final.describe())
    )

    rent_bill = (
        db.query(Bill)
        .filter(Bill.lease_id == lease.id, Bill.type == "rent", Bill.period == period, Bill.status != "voided")
        .first()
    )
    if rent_bill is not None:
        # 当期租金单上的手工减免 / 调增按折算比例带到结算应收：9 月租金手工减到 800、15 号退租，
        # 应收 400 而不是按原价折半的 500；调到 1200 则结 600（已收的调增不当多缴退回，见
        # `_carried_adjustments`）。作废重开与原单调整两条路径都用这个 settle。
        for key, amount in _carried_adjustments(
            original_rent.get(rent_bill.id), prorated, original_received.get(rent_bill.id, Decimal("0"))
        ).items():
            settle.set(key, amount)
    if rent_bill is None:
        if settle.total() > 0:
            b = create_bill(db, lease, "rent", period, settle, checkout, remark=checkout_remark)
            created_bills.append(b.bill_no)
            created_ids.add(b.id)
    elif rent_bill.status == "unpaid" and rent_bill.amount_received == 0:
        rent_bill.status = "voided"
        rent_bill.remark = append_remark(rent_bill.remark, "退租折算作废")
        b = create_bill(db, lease, "rent", period, settle, checkout, remark=checkout_remark)
        created_bills.append(b.bill_no)
        created_ids.add(b.id)
    else:
        # 已收/部分收：租金按天折算、水电按终读重算，**行项目本身**改写成结算构成
        # （租金折算 + 水 + 电 + 按比例保留的减免），不再用 discount 行吸收差额
        # （U-04）。应收就是公平值，已收高出的部分是租客多缴，并入押金退还。
        old_total = q2(rent_bill.amount_due)
        # 保留说明性 meta；overpaid_out 由 _settle_to 按本次最终结果重写
        meta = {k: v for k, v in Charges.of(rent_bill).meta.items() if k != "overpaid_out"}
        rewritten = Charges(settle.items(), meta=meta)
        overpaid = q2(overpaid + _settle_to(rent_bill, rewritten, checkout))
        if rent_bill.amount_due != old_total:
            rent_bill.remark = append_remark(rent_bill.remark, f"退租折算调整：应收{old_total}→{rent_bill.amount_due}")

    # 3. 作废退租日之后账期的未收**出账账单**（人已离开，不再追缴未来月份）。
    # 手工开的单（赔偿/其他等）不论账期都是真实债务，不作废，下面从押金抵扣（D3）。
    _void_bills(
        db,
        db.query(Bill).filter(
            Bill.lease_id == lease.id,
            Bill.status == "unpaid",
            Bill.type.in_(bill_kind.BILLING_CYCLE_CODES),
            Bill.period.isnot(None),
            Bill.period > period,
        ),
        "退租作废",
    )
    db.flush()

    # 4. 结算：应退 = 实收押金 - 欠缴 - 赔偿扣款 + 多缴（负数表示租客还需补缴）。
    # 算术与「多缴」的口径都在 deposit_settlement（押金是负债不是收入，ADR-0005）。
    # 欠缴 = 该合同全部仍可追缴的未结清租客应付单（D3）：退租账期及之前的周期单，加上
    # 退租前手工开的赔偿/其他/水电费/报修收费等（不论账期）。未来账期的周期单不追缴
    # （预收的那部分留在单上等人工处理）。范围由 deposit_settlement.arrears 定义——
    # 下面的核销与自检第 7 项用的是同一份清单，金额与落账不会对不上。
    # 续约链上前驱合同的未结清应付单同样在内（决定 A，G3），预览与 offset_bills 里都看得到。
    arrears_bills = deposit_settlement.arrears(db, lease, period)
    unpaid_total = q2(sum(
        (Decimal(b.amount_due) - Decimal(b.amount_received) for b in arrears_bills), Decimal("0")
    ))
    # 实收押金与「要不要把前驱的押金账单结转过来」是同一个判断，交给 deposit_settlement
    # 一次做完（拆开写就会漏掉「前驱已结算过则不结转」那个条件）。
    # 押金合计 = 房屋押金 + 电费押金（ADR-0010），两者一起抵扣欠缴、一起退还
    deposit, electric_deposit, _deposit_src = deposit_settlement.held_with_carry(db, lease)

    # 押金账单收尾（在结转之后做，前驱结转过来的押金单一并处理）：
    # - 一分没收的作废：人都走了不会再交押金，留着会被当成欠款追缴
    # - 收了一部分的把应收调到已收额并结清：退租按实收押金结算，没收到的那部分不再追缴
    _void_bills(
        db,
        db.query(Bill).filter(
            Bill.lease_id == lease.id,
            Bill.type == bill_kind.DEPOSIT_CODE,
            Bill.status == "unpaid",
            Bill.amount_received == 0,
        ),
        "退租作废(押金未收)",
    )
    for dep_bill in db.query(Bill).filter(
        Bill.lease_id == lease.id,
        Bill.type == bill_kind.DEPOSIT_CODE,
        Bill.status.in_(overdue.UNSETTLED),
        Bill.amount_received > 0,
    ).all():
        old_due = q2(dep_bill.amount_due)
        Charges.of(dep_bill).adjust_total_to(dep_bill.amount_received).apply_to(dep_bill)
        dep_bill.status = "paid"
        dep_bill.paid_at = dep_bill.paid_at or checkout
        dep_bill.remark = append_remark(dep_bill.remark, f"退租按实收结清：应收{old_due}→{dep_bill.amount_due}")

    # 结算参数里的赔偿落成一张赔偿单（账期 = 退租账期、应缴日 = 退租日），排在欠缴之后
    # 一起核销：押金够就全额抵扣并计入收入，不够的部分是租客真欠的钱，照常追缴。
    offset_bills = list(arrears_bills)
    comp_charges = deposit_settlement.compensation_charges(compensation)
    if comp_charges is not None:
        comp_bill = create_bill(
            db, lease, bill_kind.COMPENSATION_CODE, period, comp_charges, checkout,
            remark=deposit_settlement.COMPENSATION_REMARK + (f"：{remark}" if remark else ""),
        )
        created_bills.append(comp_bill.bill_no)
        created_ids.add(comp_bill.id)
        offset_bills.append(comp_bill)
        compensation = q2(comp_bill.amount_due)

    # 应退 = 押金 − 欠缴 − 赔偿单 + 多缴；赔偿项就是上面那张单的金额，不再是账外扣减
    refund, refund_charges, formula = deposit_settlement.refund_plan(
        deposit, unpaid_total, compensation, overpaid, electric_deposit=electric_deposit
    )
    # 押金（先）与多缴（后）核销到欠缴账单（含赔偿单）上，记「押金抵扣」流水。
    offset_plan = deposit_settlement.plan_offsets(offset_bills, deposit, overpaid)
    deposit_settlement.apply_offsets(db, lease, offset_plan, operator_id, checkout)
    offset_rows = deposit_settlement.offset_rows(offset_plan)
    for row in offset_rows:
        row["new"] = row["bill_id"] in created_ids
        if dry_run and row["new"]:
            row["bill_id"] = None  # 预览回滚后这张单不存在
    manual_rows = [
        {k: v for k, v in row.items() if k not in ("manual", "new")}
        for row in offset_rows
        if row["manual"] and not row["new"]
    ]
    offset_list = [{k: v for k, v in row.items() if k != "manual"} for row in offset_rows]

    if refund > 0:
        # 应退超过金额列上限时拆成几张（U-23），否则 DataError 500、合同永远退不了租
        for part in deposit_settlement.refund_chunks(refund_charges):
            b = create_bill(
                db, lease, bill_kind.DEPOSIT_REFUND_CODE, period, part, checkout,
                remark=f"押金退还：{formula}",
            )
            created_bills.append(b.bill_no)
            created_ids.add(b.id)

    # 未来账期已收的钱（预交的租金等）不自动退，提示出来让人工决定
    prepaid_future = (
        db.query(func.coalesce(func.sum(Bill.amount_received), 0))
        .filter(
            Bill.lease_id == lease.id,
            Bill.amount_received > 0,
            Bill.status.in_(["partial", "paid"]),
            Bill.type.in_(bill_kind.BILLING_CYCLE_CODES),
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
    lease.remark = append_remark(lease.remark, suffix)

    # 房间释放交给占用 module：有未生效的续约就转「已预订」，否则空置
    sync_rooms(db, [lease.room_id])

    verb = "将" if dry_run else "已"
    manual_note = ""
    if manual_rows:
        listed = "、".join(f"{r['type_label']} {r['bill_no']} {q2(r['amount'])} 元" for r in manual_rows)
        manual_note = f"以下手工账单{verb}从押金中扣除：{listed}"
    cleanup = []
    if purged_water:
        cleanup.append(f"删除退租后账期 {'、'.join(purged_water)} 的水费记录")
    if detached_readings:
        cleanup.append(f"解除 {'、'.join(detached_readings)} 的抄表读数归属")
    result = {
        "lease_no": lease.lease_no,
        "checkout_date": checkout.isoformat(),
        # 押金合计（房屋押金 + 电费押金），退款按它算；electric_deposit 是其中的电费押金实收
        "deposit": float(deposit),
        "electric_deposit": float(electric_deposit),
        "unpaid_total": float(unpaid_total),
        "compensation": float(compensation),
        "overpaid": float(overpaid),
        "refund": float(refund),
        "occupied_days": occupied_days,
        "prorated_rent": float(prorated),
        "bills_created": created_bills,
        "refund_bill_pending": refund > 0,
        # 本次被押金（先）与多缴（后）抵扣的全部账单与抵扣额；new = 本次结算新开的单
        "offset_bills": offset_list,
        # 其中退租前手工开的单（赔偿/其他/报修收费等），前端醒目提示（D3）
        "manual_offset_bills": manual_rows,
        "dry_run": dry_run,
        "note": "；".join(
            n
            for n in (
                manual_note,
                f"未来账期还有预收款项 {prepaid_future}，不自动退还，请人工处理" if prepaid_future > 0 else "",
                f"押金不足以抵扣欠缴，租客还需另付 {q2(-refund)}" if refund < 0 and (unpaid_total > 0 or overpaid > 0 or compensation > 0) else "",
                "多收的租金不自动退款，已在欠缴合计中体现为负欠款" if float(unpaid_total) < 0 else "",
                ("补办退租：" + "，".join(cleanup)) if cleanup else "",
            )
            if n
        ),
    }
    if dry_run:
        # 预览：整个事务回滚——账单、流水、读数、水费、单号序列、合同状态全部退回
        db.rollback()
        return result
    db.commit()
    return result


# ---------------- 逾期 ----------------
def overdue_aging(db: Session) -> list[dict]:
    """逾期账单账龄分桶：30/60/90 天（宽限天数在 overdue module 里参与一次计算）。"""
    today_ = clock_module.current().today()
    grace = grace_days(db)
    bills = overdue.overdue_filter(db.query(Bill), overdue.cutoff(today_, grace)).all()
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
        query = query.with_for_update(of=Bill)
    return query.order_by(Bill.id).all()


def utility_carrier_bill(db: Session, room_id: int, period: str, lease_id: int) -> Bill | None:
    """某合同当月承载水电的**未结清**账单（抄表同步写入的目标，加行锁）。"""
    bills = utility_carrier_bills(db, room_id, period, lease_id, overdue.UNSETTLED, lock=True)
    return bills[0] if bills else None


def sync_combined_bill_after_reading(
    db: Session, room_id: int, period: str, lease_id: int | None, subject: str = "读数"
) -> None:
    """读数（或水费记录）录入/修改后，同步**归属合同**当月承载账单的水电部分。

    `subject` 只影响报错：「读数」或「水费」（water_fee 调用时），文案与错误码跟着变。

    只改水电行；租金、手工减免（discount）等其它行原样保留。水电只算归属
    这份合同的那段读数（meter_chain.lease_amounts）；空置期读数（lease_id 为空）不进
    任何账单。

    已部分收款的单：重算后应收低于已收就**拒绝**（抛 METER_READING_BELOW_RECEIVED，
    调用方整笔回滚）。以前是 floor 到已收额——差额被记成一条**正的** discount，
    账单卡在 partial、余额 0、再收 0.01 都报超额，多缴的钱也从账上消失了。
    多缴该走退款/人工处理，不能在抄表里静默吞掉。
    """
    from ..core.errors import (  # 本段专用，不动文件头 import
        METER_READING_BELOW_RECEIVED,
        METER_READING_REFUND_ISSUED,
        WATER_CHARGE_BELOW_RECEIVED,
        WATER_CHARGE_REFUND_ISSUED,
    )
    from ..utils.timez import now

    below_code, refund_code = (
        (WATER_CHARGE_BELOW_RECEIVED, WATER_CHARGE_REFUND_ISSUED)
        if subject == water_fee.SYNC_SUBJECT
        else (METER_READING_BELOW_RECEIVED, METER_READING_REFUND_ISSUED)
    )

    if lease_id is None:
        return
    bill = utility_carrier_bill(db, room_id, period, lease_id)
    if bill is None:
        return
    charges = Charges.of(bill)
    lease = db.get(Lease, bill.lease_id)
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
            f"{period} 账单已收款 {received}，改{subject}后应收 {total} 低于已收，请先办理退款或联系管理员",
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
        bill.status = "voided"
        bill.remark = append_remark(bill.remark, f"{subject}删除后应收为 0，自动作废")
        return
    charges.apply_to(bill)
    # 应收变了，状态跟着 received/due 重新推进：降到恰好等于已收就是结清
    if received > 0 and received >= bill.amount_due:
        bill.status = "paid"
        bill.paid_at = bill.paid_at or now()
    elif received > 0:
        bill.status = "partial"


def split_payment(bill_type: str, detail, due, amount, received_before=0) -> tuple[float, float, float]:
    """把一笔收款按账单费用明细拆分为 (租金, 水电, 其他)，用于收入统计分类。

    discount 是 ADR-0002 规定的独立负值行（减免不倒算回 rent），退租折算与手工
    改额都会留下它。只按 `rent × 收款/应收` 分摊会把减免后的租金记成原租金：
    交 500、折算后应收 500、detail={rent:1000, discount:-500} 时租金会记成 1000，
    收入虚增到账款的 2 倍。减免按正额行占比摊进各桶，三桶之和恒等于这笔收款。

    surcharge（调增，U-05）跟着账单所属类型进桶：租金单的调增是租金、水电类单的调增是
    水电，其余类型进「其他」。以前上调记成正 discount，被兜底差额整笔扔进「其他」。
    历史数据里的正 discount（旧版上调与退租 floor 抬额）按调增同样处理。

    **多缴（D-04）**：退租把来源单的应收落到公平值、已收不变，已收可能 > 应收。
    `received_before` 是同一张单在这笔流水之前已收的累计（按 paid_at, id 排序，见
    `income_payments`）：这笔收款里**落在应收以内**的部分按行项目比例分桶，**超出应收**的
    部分（多缴）整笔记租金桶——与报表在退租账期从租金桶冲回退回的多缴
    （`deposit_settlement.overpaid_returned_by_period`）对称，净额就是真实构成。
    以前按「收款 ÷ 应收」等比放大每一行，再从租金桶冲回多缴，水电桶被高估。
    负数流水（撤销抵扣）同一公式：先冲掉超出部分，再冲应收以内的部分。
    三桶之和恒等于这笔收款。
    """
    amount = Decimal(amount)
    before = Decimal(received_before or 0)
    cap = max(Decimal(due or 0), Decimal("0"))

    def clamp(x: Decimal) -> Decimal:
        return min(max(x, Decimal("0")), cap)

    within = clamp(before + amount) - clamp(before)
    excess = amount - within
    rent, utility, other = _split_within_due(bill_type, detail, due, within)
    return (float(q2(rent + excess)), float(utility), float(other))


def _split_within_due(bill_type: str, detail, due, amount: Decimal) -> tuple[Decimal, Decimal, Decimal]:
    """应收以内的那部分收款按行项目比例分桶（split_payment 的内部步骤）。"""
    if isinstance(detail, dict) and due:
        due = Decimal(due)
        if due > 0:
            charges = Charges(detail)
            items = charges.items()
            ratio = amount / due
            raw_discount = items.get("discount", Decimal("0"))
            surcharge = items.get("surcharge", Decimal("0")) + max(raw_discount, Decimal("0"))
            discount = min(raw_discount, Decimal("0"))
            rent_base = items.get("rent", Decimal("0"))
            utility_base = charges.utility_total()
            if bill_type == "rent":
                rent_base += surcharge
            elif bill_type in bill_kind.UTILITY_CHARGE_CODES:
                utility_base += surcharge
            gross = q2(sum((v for k, v in items.items() if v > 0 and k != "discount"), Decimal("0")) + max(raw_discount, Decimal("0")))
            share = (discount / gross) if (gross > 0 and discount < 0) else Decimal("0")
            rent = q2(rent_base * (1 + share) * ratio)
            utility = q2(utility_base * (1 + share) * ratio)
            # 兜底用差额而不是 max(..., 0)：差额被吞掉就是账实不符，报表要看得见
            other = q2(amount - rent - utility)
            return (rent, utility, other)
    zero = Decimal("0")
    if bill_type == "rent":
        return (amount, zero, zero)
    if bill_type in bill_kind.UTILITY_CHARGE_CODES:
        return (zero, amount, zero)
    return (zero, zero, amount)


def income_payments(db: Session, start: date, end: date | None = None):
    """到账月收入口径的收款流水：[(paid_at, 租金, 水电, 其他), ...]，已按 split_payment 分好桶。

    收入报表（`reports.income`）与工作台收入趋势共用这一份，口径只写在这里：
    - 只取收款方向、未作废、计收入类型的账单（押金收退不是收入，ADR-0005）；
    - 「多缴挪去抵欠」的转账流水不是新收入（`deposit_settlement.income_flow_clause`）；
    - 每笔流水带上同一账单在它之前的累计已收（按 paid_at, id），分桶据此判断哪部分超出应收（D-04）。
      累计按账单的**全部**流水算（含窗口之外的、ovp-offset 与负数撤销流水）——它就是
      `amount_received` 的逐笔展开，所以窗口函数放在子查询里，先算累计再按窗口过滤。
    退回的多缴在退租账期从租金桶冲回由调用方做（`deposit_settlement.overpaid_returned_by_period`）。
    """
    received_before = (
        func.sum(PaymentRecord.amount).over(
            partition_by=PaymentRecord.bill_id,
            order_by=(PaymentRecord.paid_at, PaymentRecord.id),
            rows=(None, 0),
        )
        - PaymentRecord.amount
    )
    cumulative = db.query(PaymentRecord.id.label("id"), received_before.label("received_before")).subquery()
    query = (
        db.query(PaymentRecord.paid_at, PaymentRecord.amount, Bill.type, Bill.detail, Bill.amount_due,
                 cumulative.c.received_before)
        .join(Bill, PaymentRecord.bill_id == Bill.id)
        .join(cumulative, cumulative.c.id == PaymentRecord.id)
        .filter(
            PaymentRecord.paid_at >= start,
            PaymentRecord.direction == "in",
            # 作废单不参与收入统计（当前作废路径都要求未收款，这里是防御）
            Bill.status != "voided",
            Bill.type.notin_(bill_kind.NON_INCOME_CODES),
            deposit_settlement.income_flow_clause(),
        )
    )
    if end is not None:
        query = query.filter(PaymentRecord.paid_at < end + timedelta(days=1))
    return [
        (paid_at, *split_payment(btype, bdetail, bdue, amount, before))
        for paid_at, amount, btype, bdetail, bdue, before in query.all()
    ]
