"""收入口径：某段时间收了多少钱、各归哪个桶。一个概念，一个所有者（ADR-0008）。

工作台、收入报表、账单列表都要回答「收了多少」。以前每个路由各自去三个地方取料再拼：
取哪些流水（`bill_service`）；哪些流水不算新收入、已收怎么封顶、退回的多缴怎么冲回
（`deposit_settlement`）；哪些账单类型算收入（`bill_kind`）。拼装步骤本身在报表与工作台
各写了一份（同一条「冲回退回的多缴」在 f07f57b 里被写进两个路由）。现在拼装在这里做完，
路由只排版。

两种口径
--------
* **到账月口径**（收付实现制，按 `paid_at`）：`cash_income_by_month`。一笔收款落在应收以内的
  部分按费用行项目比例分桶，超出应收的多缴记租金桶（D-04）；退给租客的多缴在退租账期从
  租金桶冲回（它作为租金收进来时计过收入）。返回值里的租金已经是冲回之后的净额。
* **账期口径**（按 `Bill.period`）：应收 `sum(amount_due)`，实收每张单只计
  `least(已收, 应收)`（`capped_received`）。调用方按自己的分组聚合（院落、账期、筛选条件），
  过滤条件取 `income_bill_clause()`。

不属于这里的：哪些账单类型算收入（`domain/bill_kind`，ADR-0005：押金是负债）；
「多缴」本身记在哪、退了多少（`deposit_settlement.settled_overpaid`）。

依赖方向：本模块只读，import `deposit_settlement`（多缴的取值与流水键前缀），不被它反向依赖。
"""
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import Numeric, and_, cast, func, or_
from sqlalchemy.orm import Session

from ..domain import bill_kind
from ..domain.charges import Charges, q2
from ..models.models import Bill, IncomeAdjustment, Lease, PaymentRecord
from . import deposit_settlement, ledger
from .deposit_settlement import settled_overpaid

BUCKETS = ("rent", "utility", "other")


# ---------------------------------------------------------------- 账期口径
def income_bill_clause() -> tuple:
    """「这张单计入经营收入」的过滤条件：未作废、类型算收入（押金收退不是收入，ADR-0005）。"""
    return (Bill.status != "voided", Bill.type.notin_(bill_kind.NON_INCOME_CODES))


def capped_received():
    """按账期统计「实收」时每张单的计入额：`least(已收, 应收)`。

    退租折算后租金单「已收 > 应收」，多出来的是要退给租客的多缴，不是这一期的收入。
    直接 sum(amount_received) 会让该账期回收率超过 100%。

    账期口径冲回多缴（E1）就靠这一个表达式：退租结算把多缴来源单的应收落到公平值、
    已收保持原值（多缴额记在来源单 meta `overpaid_out`），于是
    - 应收 = sum(amount_due) 已是公平值，**不要**再减 overpaid_out（会重复扣）；
    - 实收 = sum(least(已收, 应收)) 自动扣掉「将随押金退还的多缴」与「挪去抵欠的多缴」；
      挪去抵欠的那部分以 ovp-offset 流水记在被抵的单上，按账期算到被抵的账期，不重复计
      （SC-58：9 月 666.67 + 8 月 633.33 = 1300，与现金一致）。
    工作台 KPI / 院落行 / 近 6 月应收 vs 实收、收入报表 due / period_received、
    账单列表 summary 的经营已收都用它，不要再写 sum(amount_received)。
    """
    return func.least(Bill.amount_received, Bill.amount_due)


def period_totals(db: Session, months: list[str]) -> dict[str, tuple[Decimal, Decimal]]:
    """{账期: (应收, 实收)}，账期口径。没有账单的账期不在结果里。"""
    if not months:
        return {}
    rows = (
        db.query(Bill.period, func.sum(Bill.amount_due), func.sum(capped_received()))
        .filter(Bill.period.in_(months), *income_bill_clause())
        .group_by(Bill.period)
        .all()
    )
    return {period: (q2(due or 0), q2(received or 0)) for period, due, received in rows}


def lease_account(db: Session, lease_id: int, period: str, *, bill_scope: tuple = ()) -> dict:
    """一份合同的经营账单汇总，按单封顶实收并按单计算未收。

    房间详情只拿最近 30 条账单展示，不能从那份截断列表推导当前租客还差多少。
    这里集中复用账期收入口径：押金/退款排除，作废单排除，每张单的实收最多计到该单
    应收，多张单一张有多缴也不会掩盖另一张的欠费。`bill_scope` 只用于调用方已经由
    领域服务确定合同边界（例如续约前驱的 `deposit_settlement.arrears_clause`）时
    复用同一套按单口径，不在这里重推接续规则。
    """
    # 直接复用账期口径的 SQL 表达式。这样同一张单的多缴只会在该单封顶后被排除，
    # 不会由路由或另一个 Python 汇总函数再实现一套「实收」规则。
    rows = db.query(Bill.period, Bill.amount_due, capped_received()).filter(
        Bill.lease_id == lease_id, *income_bill_clause(), *bill_scope
    ).all()
    zero = Decimal("0")
    period_due = period_received = period_remaining = remaining_total = zero
    period_has_bill = False
    outstanding_bill_count = 0
    for bill_period, amount_due, capped in rows:
        due = q2(amount_due or 0)
        received = q2(capped or 0)
        remaining = q2(max(due - received, zero))
        remaining_total = q2(remaining_total + remaining)
        if remaining > zero:
            outstanding_bill_count += 1
        if bill_period == period:
            period_has_bill = True
            period_due = q2(period_due + due)
            period_received = q2(period_received + received)
            period_remaining = q2(period_remaining + remaining)
    return {
        "period": period,
        "period_has_bill": period_has_bill,
        "period_due": float(period_due),
        "period_received": float(period_received),
        "period_remaining": float(period_remaining),
        "remaining_total": float(remaining_total),
        "outstanding_bill_count": outstanding_bill_count,
    }


def household_account(db: Session, lease: Lease, period: str) -> dict:
    """当前住户的本合同账目、有效续约前欠费和实收押金，供房间详情展示。"""
    summary = lease_account(db, lease.id, period)
    summary["current_remaining_total"] = summary["remaining_total"]
    predecessor_arrears = []
    for predecessor, up_to_period in deposit_settlement.settlement_chain(db, lease):
        previous = lease_account(
            db, predecessor.id, period,
            bill_scope=(deposit_settlement.settlement_bill_scope(up_to_period),),
        )
        # 同月续约的前半段仍属于这户本月账目，已结清单也必须计入应交和已交。
        for key in ("period_due", "period_received", "period_remaining"):
            summary[key] = float(q2(q2(summary[key]) + q2(previous[key])))
        summary["period_has_bill"] = summary["period_has_bill"] or previous["period_has_bill"]
        summary["outstanding_bill_count"] += previous["outstanding_bill_count"]
        if previous["remaining_total"] > 0:
            predecessor_arrears.append({
                "lease_id": predecessor.id,
                "lease_no": predecessor.lease_no,
                "remaining": previous["remaining_total"],
            })
    summary["predecessor_arrears"] = predecessor_arrears
    summary["remaining_total"] = float(q2(
        q2(summary["current_remaining_total"])
        + sum((q2(item["remaining"]) for item in predecessor_arrears), Decimal("0"))
    ))
    deposits = deposit_settlement.breakdown(db, lease)
    house_deposit = deposits.get("deposit", Decimal("0"))
    electric_deposit = deposits.get("electric_deposit", Decimal("0"))
    summary.update({
        "deposit_received": float(house_deposit + electric_deposit),
        "house_deposit_received": float(house_deposit),
        "electric_deposit_received": float(electric_deposit),
    })
    return summary


# ---------------------------------------------------------------- 到账月口径
# 把已经计过收入的钱挪去别处的转账流水：多缴挪去抵欠、多缴转结、结算占用释放。
# 那笔钱最初收进来时已经计过一次收入（多缴的来源单），再计就是同一笔钱算两遍。
# 押金抵扣（deposit_offset）不在其中：押金转成了租金 / 水电收入，照常计入。
TRANSFER_FLOWS = (ledger.OVERPAID, ledger.CARRY, ledger.RELEASE)


def income_record_clause():
    """SQL：这笔流水计入到账收入。调用方须已 join `Bill`。

    三个条件缺一不可，只在这里拼：
    1. 现金方向：收款，或冲回收款的普通退款（`refund_of_payment_id` 非空）；
    2. 账单类型计收入（押金收退不是收入，ADR-0005，`bill_kind`）；
    3. 不是转账流水（`TRANSFER_FLOWS`）。
    """
    return and_(
        or_(PaymentRecord.direction == "in", PaymentRecord.refund_of_payment_id.isnot(None)),
        Bill.type.notin_(bill_kind.NON_INCOME_CODES),
        ~func.coalesce(PaymentRecord.flow_kind.in_(TRANSFER_FLOWS), False),
    )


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
    部分（多缴）整笔记租金桶——与退租账期从租金桶冲回退回的多缴（`cash_income_by_month`）
    对称，净额就是真实构成。以前按「收款 ÷ 应收」等比放大每一行，再从租金桶冲回多缴，
    水电桶被高估。负数流水（撤销抵扣）同一公式：先冲掉超出部分，再冲应收以内的部分。
    三桶之和恒等于这笔收款。
    """
    amount = q2(amount)
    before = q2(received_before or 0)
    due = q2(due or 0)
    cap = max(due, Decimal("0"))

    def clamp(x: Decimal) -> Decimal:
        return min(max(x, Decimal("0")), cap)

    low, high = clamp(before), clamp(before + amount)
    within = high - low
    excess = amount - within
    full = _split_within_due(bill_type, detail, due, cap)
    if cap > 0 and min(full) >= 0:
        # 先分租金，再分余款里的水电。两次各自按累计金额取整，每加一分各桶都不会减少。
        # 逐笔取两个累计结果之差，反向冲回同样沿原分位走，不产生反号余数。
        def cumulative(total: Decimal) -> tuple[Decimal, Decimal, Decimal]:
            rent = q2(total * full[0] / cap)
            left = total - rent
            combined = full[1] + full[2]
            utility = q2(left * full[1] / combined) if combined else Decimal("0")
            return rent, utility, left - utility

        rent, utility, other = (new - old for new, old in zip(cumulative(high), cumulative(low)))
    else:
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
            discount = min(raw_discount, Decimal("0")) + items.get("refund_discount", Decimal("0"))
            rent_base = items.get("rent", Decimal("0"))
            utility_base = charges.utility_total()
            if bill_type == "rent":
                rent_base += surcharge
            elif bill_type in bill_kind.UTILITY_CHARGE_CODES:
                utility_base += surcharge
            gross = q2(sum((v for k, v in items.items() if v > 0 and k != "discount"), Decimal("0")) + max(raw_discount, Decimal("0")))
            share = (discount / gross) if (gross > 0 and discount < 0) else Decimal("0")
            rent_exact = rent_base * (1 + share) * ratio
            utility_exact = utility_base * (1 + share) * ratio
            rent = q2(rent_exact)
            utility = q2(utility_exact)
            # 兜底用差额而不是 max(..., 0)：差额被吞掉就是账实不符，报表要看得见
            other = q2(amount - rent - utility)
            sign = Decimal("1") if amount >= 0 else Decimal("-1")
            if other * sign < 0 and rent_base >= 0 and utility_base >= 0 and rent_base + utility_base <= gross:
                if (utility - utility_exact) * sign >= (rent - rent_exact) * sign:
                    utility = q2(utility + other)
                else:
                    rent = q2(rent + other)
                other = Decimal("0.00")
            return (rent, utility, other)
    zero = Decimal("0")
    if bill_type == "rent":
        return (amount, zero, zero)
    if bill_type in bill_kind.UTILITY_CHARGE_CODES:
        return (zero, amount, zero)
    return (zero, zero, amount)


def payment_allocation(bill: Bill, amount, before=0) -> dict[str, str]:
    """一笔到账在入账那一刻的分桶，写进 `PaymentRecord.income_allocation` 后不再改。"""
    return {bucket: str(q2(value)) for bucket, value in zip(
        BUCKETS, split_payment(bill.type, bill.detail, bill.amount_due, amount, before)
    )}


def _split(btype, detail, due, snapshot, amount, before):
    """流水的分桶：取入账时写下的 `income_allocation`。

    计收入的收款、抵扣、撤销、普通退款在写入时都带分桶（`payment_service._register`、`reverse_offset`、
    普通退款）。没有分桶的只有不计收入的流水（结算占用释放等），这里按当前构成算一个值，
    只用来推进同一账单的累计已收，不进收入统计。
    """
    if snapshot is not None:
        return tuple(float(q2(snapshot[k])) for k in BUCKETS)
    return split_payment(btype, detail, due, amount, before)


def bill_allocations(db: Session, bill: Bill):
    """逐笔分桶（含退款），按 (paid_at, id) 排序：[(流水, {桶: 金额}, 此前累计已收), ...]。"""
    records = db.query(PaymentRecord).filter(PaymentRecord.bill_id == bill.id).order_by(
        PaymentRecord.paid_at, PaymentRecord.id
    )
    before = Decimal("0")
    for record in records:
        parts = _split(bill.type, bill.detail, bill.amount_due, record.income_allocation, record.amount, before)
        yield record, dict(zip(BUCKETS, map(q2, parts))), before
        before += record.amount


def _recognized(record: PaymentRecord) -> bool:
    """`income_record_clause` 的 Python 版，用在已知计收入的单张账单上（条件 2 由调用方保证）。"""
    return (record.direction == "in" or record.refund_of_payment_id is not None) and (
        record.flow_kind not in TRANSFER_FLOWS
    )


def _recognized_buckets(db: Session, bill: Bill, splits) -> dict[str, Decimal]:
    totals = dict.fromkeys(BUCKETS, Decimal("0"))
    for record, parts, _ in splits:
        if _recognized(record):
            for bucket in BUCKETS:
                totals[bucket] += parts[bucket]
    for adjustment in db.query(IncomeAdjustment).filter(IncomeAdjustment.bill_id == bill.id):
        for bucket in BUCKETS:
            totals[bucket] += getattr(adjustment, bucket)
    return totals


def settled_refund_buckets(db: Session, bill: Bill, splits) -> dict[str, Decimal]:
    """结算后的退款冲减已重分类的收入；多缴占用不能再拿来分配退款。"""
    totals = _recognized_buckets(db, bill, splits)
    reserved = sum((record.settlement_reserved or Decimal("0") for record, _, _ in splits), Decimal("0"))
    for bucket in BUCKETS:
        consumed = min(max(totals[bucket], Decimal("0")), reserved)
        totals[bucket] -= consumed
        reserved -= consumed
    return totals


def record_checkout_adjustment(db: Session, bill: Bill, charges: Charges, on: date) -> None:
    """退租折算只重分类尚未退款的净收入，差额记在结算账期。"""
    splits = list(bill_allocations(db, bill))
    actual = _recognized_buckets(db, bill, splits)
    returned: dict[int, Decimal] = {}
    for record, _, _ in splits:
        if record.refund_of_payment_id is not None:
            source_id = record.refund_of_payment_id
            returned[source_id] = returned.get(source_id, Decimal("0")) - record.amount
    before = Decimal("0")
    target = dict.fromkeys(BUCKETS, Decimal("0"))
    for record, _, _ in splits:
        if record.refund_of_payment_id is not None:
            continue
        net = record.amount - returned.get(record.id, 0)
        if _recognized(record):
            for bucket, value in zip(BUCKETS, split_payment(bill.type, charges.to_detail(), charges.total(), net, before)):
                target[bucket] += q2(value)
        before += net
    deltas = {bucket: target[bucket] - actual[bucket] for bucket in BUCKETS}
    if any(deltas.values()):
        db.add(IncomeAdjustment(bill_id=bill.id, recognized_on=on, **deltas))


def _income_query(db: Session, start: date, end: date | None):
    """明细与月合计共用到账窗口、作废单和流水筛选条件。"""
    window = [PaymentRecord.paid_at >= start]
    if end is not None:
        window.append(PaymentRecord.paid_at < end + timedelta(days=1))
    return (
        db.query(PaymentRecord.paid_at, PaymentRecord.amount, Bill.type, Bill.detail, Bill.amount_due,
                 PaymentRecord.income_allocation)
        .join(Bill, PaymentRecord.bill_id == Bill.id)
        .filter(
            *window,
            # 已记过的到账及撤销必须保留；作废不能抹掉历史月份。
            or_(Bill.status != "voided", PaymentRecord.income_allocation.isnot(None)),
            income_record_clause(),
        )
    )


def income_payments(db: Session, start: date, end: date | None = None):
    """到账月逐笔明细，按入账时的分桶，未冲回多缴。按月汇总请用 cash_income_by_month。"""
    return [
        (paid_at, *_split(btype, bdetail, bdue, snapshot, amount, 0))
        for paid_at, amount, btype, bdetail, bdue, snapshot in _income_query(db, start, end)
    ]


def _monthly_allocations(db: Session, start: date, end: date | None):
    """只传每月三项合计。快照存的是已舍入到分的十进制字符串，逐笔转定点数后求和。"""
    month = func.date_format(PaymentRecord.paid_at, "%Y-%m")
    snapshot = PaymentRecord.income_allocation
    paths = [f"$.{key}" for key in BUCKETS]
    parts = [cast(func.json_unquote(func.json_extract(snapshot, path)), Numeric(20, 2)) for path in paths]
    complete = func.coalesce(func.json_contains_path(snapshot, "all", *paths), 0)
    rows = (
        _income_query(db, start, end)
        .with_entities(month, func.min(complete), func.sum(PaymentRecord.amount),
                       *(func.sum(part) for part in parts))
        .group_by(month).all()
    )
    # 缺分桶的异常数据沿用逐笔处理（自检仍会告警），不能被 SQL SUM 当作零收入。
    if any(not valid or sum(values) != amount for _, valid, amount, *values in rows):
        return [(paid_at.strftime("%Y-%m"), q2(rent), q2(utility), q2(other))
                for paid_at, rent, utility, other in income_payments(db, start, end)]
    return [(month, *values) for month, _, _, *values in rows]


def overpaid_returned_by_period(db: Session, periods: list[str]) -> dict[str, Decimal]:
    """各账期（= 退租账期）随押金退还单退给租客的多缴合计。

    收付实现制的收入（按到账月）在退租当月把它扣回：钱进来时计过收入，退回去要冲掉。
    退款单开出即确认（不等房东实际付款）：从那一刻起它是欠租客的钱，不再是收入。
    """
    if not periods:
        return {}
    rows = (
        db.query(Bill.period, Bill.detail)
        .filter(Bill.type.in_(bill_kind.REFUND_CODES), Bill.status != "voided", Bill.period.in_(periods))
        .all()
    )
    result: dict[str, Decimal] = {}
    for period, detail in rows:
        over = settled_overpaid(detail)
        if over:
            result[period] = q2(result.get(period, Decimal("0")) + over)
    return result


def cash_income_by_month(
    db: Session, months: list[str], start: date, end: date | None = None,
) -> dict[str, dict[str, Decimal]]:
    """到账月口径的按月收入：{月份: {rent, utility, other, overpaid_returned}}，Decimal。

    `rent` 已经扣掉当月退回的多缴（多缴几乎都是预收租金，冲在租金桶里）；
    `overpaid_returned` 单列冲回额，便于对账。三桶之和 = 当月净收入。
    窗口外的流水忽略；`months` 里没有收款的月份照样给出全 0。
    """
    zero = Decimal("0")
    result = {m: {"rent": zero, "utility": zero, "other": zero, "overpaid_returned": zero} for m in months}
    for month, rent, utility, other in _monthly_allocations(db, start, end):
        row = result.get(month)
        if row is None:
            continue
        row["rent"] += rent
        row["utility"] += utility
        row["other"] += other
    adjustments = db.query(IncomeAdjustment).filter(IncomeAdjustment.recognized_on >= start)
    if end is not None:
        adjustments = adjustments.filter(IncomeAdjustment.recognized_on <= end)
    for adjustment in adjustments:
        row = result.get(adjustment.recognized_on.strftime("%Y-%m"))
        if row is not None:
            for bucket in BUCKETS:
                row[bucket] += getattr(adjustment, bucket)
    for month, amount in overpaid_returned_by_period(db, months).items():
        row = result.get(month)
        if row is None:
            continue
        row["rent"] -= q2(amount)
        row["overpaid_returned"] = q2(amount)
    return result
