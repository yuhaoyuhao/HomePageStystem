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

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..domain import bill_kind
from ..domain.charges import Charges, q2
from ..domain.ledger_keys import OVERPAID_OFFSET_PREFIX
from ..models.models import Bill, PaymentRecord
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


# ---------------------------------------------------------------- 到账月口径
def income_flow_clause():
    """收款流水里算「新收入」的那部分：排除「多缴挪去抵欠」的转账流水。

    那笔钱最初收进来时已经计过一次收入（多缴的来源单），抵欠时再计就是同一笔钱算两遍。
    押金抵扣（dep-offset）照常计入：押金转成了租金/水电收入。
    """
    return or_(
        PaymentRecord.idempotency_key.is_(None),
        ~PaymentRecord.idempotency_key.like(f"{OVERPAID_OFFSET_PREFIX}:%"),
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

    - 只取收款方向、未作废、计收入类型的账单（押金收退不是收入，ADR-0005）；
    - 「多缴挪去抵欠」的转账流水不是新收入（`income_flow_clause`）；
    - 每笔流水带上同一账单在它之前的累计已收（按 paid_at, id），分桶据此判断哪部分超出应收（D-04）。
      累计按账单的**全部**流水算（含窗口之外的、ovp-offset 与负数撤销流水）——它就是
      `amount_received` 的逐笔展开，所以窗口函数放在子查询里，先算累计再按窗口过滤。

    这是逐笔明细，**还没冲回**退回的多缴。按月汇总请用 `cash_income_by_month`。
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
            income_flow_clause(),
        )
    )
    if end is not None:
        query = query.filter(PaymentRecord.paid_at < end + timedelta(days=1))
    return [
        (paid_at, *split_payment(btype, bdetail, bdue, amount, before))
        for paid_at, amount, btype, bdetail, bdue, before in query.all()
    ]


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
    for paid_at, rent, utility, other in income_payments(db, start, end):
        row = result.get(paid_at.strftime("%Y-%m"))
        if row is None:
            continue
        row["rent"] += q2(rent)
        row["utility"] += q2(utility)
        row["other"] += q2(other)
    for month, amount in overpaid_returned_by_period(db, months).items():
        row = result.get(month)
        if row is None:
            continue
        row["rent"] -= q2(amount)
        row["overpaid_returned"] = q2(amount)
    return result
