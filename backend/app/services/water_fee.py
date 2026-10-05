"""水费按人计：一个概念，一个所有者（ADR-0010）。

平房的水表不再逐户抄，水费改为按人每月计：

- 大人、小孩分开计价：系统参数 `water_fee_per_adult`（默认 15）、`water_fee_per_child`
  （默认 5），元/人/月，读取在 settings。小孩由录入人判断，系统不按年龄自动算
- 每月两种录法二选一：填**人数**（金额 = 大人数 × 大人单价 + 小孩数 × 小孩单价，两个单价
  都存快照，以后调价不影响历史）；或直接填**金额**（不满一个月等情况）
- 一份合同一个账期一条记录（`WaterCharge`），金额进该合同该账期承载账单的 `water` 行

归我管的规则（别处 import，不重推——ADR-0008）：

1. 单价读取与 `大人数 × 大人单价 + 小孩数 × 小孩单价` 的算法（`prices` / `amount_of`）
2. 某合同某账期的水电金额：**历史水表读数金额 + 水费记录金额**（`utility_amounts`）。
   出账、抄表/水费联动同步、退租结算都读它。历史水表读数照常计入它们自己的账期
   （向后兼容），新账期只有水费记录
3. 水费记录的写入：占用期校验、锁定（承载账单已结清）、写后同步承载账单
   （同步复用 `bill_service.sync_combined_bill_after_reading`，应收低于已收照样拒绝）
4. 锁定判定（`locked_keys`）：与读数锁定同一口径——承载账单已结清即锁

费用行项目 code 仍是 `water`：收入报表、收款分摊按行项目归类，水费口径不变。

依赖方向：本模块依赖 meter_chain（历史读数金额）与 settings；写入后的账单同步要用
`bill_service`，而 `bill_service` 出账时又要读本模块的金额——所以那一处在函数内导入，
本模块顶层不 import bill_service。
"""
from decimal import Decimal
from typing import Iterable

from sqlalchemy.orm import Session

from ..core.errors import (
    AppError,
    WATER_CHARGE_INPUT_INVALID,
    WATER_CHARGE_LOCKED,
    WATER_CHARGE_PERIOD_INVALID,
)
from ..domain import bill_kind, occupancy
from ..domain.charges import q2
from ..domain.limits import MONEY_MAX
from ..domain.periods import period_range
from ..models.models import Bill, Lease, WaterCharge
from . import meter_chain
from .settings import water_fee_per_adult, water_fee_per_child

MODE_PERSONS = "persons"
MODE_AMOUNT = "amount"
ADULTS_MIN, ADULTS_MAX = 1, 20
CHILDREN_MIN, CHILDREN_MAX = 0, 20
# 读数/水费联动同步里用的主语：报错文案与错误码按它区分（见 bill_service.sync_combined_bill_after_reading）
SYNC_SUBJECT = "水费"


# ---------------------------------------------------------------- 金额规则
def prices(db: Session) -> tuple[Decimal, Decimal]:
    """当前水费单价 (大人, 小孩)，元/人/月。"""
    return water_fee_per_adult(db), water_fee_per_child(db)


def amount_of(adults: int, children: int, adult_price, child_price) -> Decimal:
    """按人数计的水费：大人数 × 大人单价 + 小孩数 × 小孩单价，四舍五入到分。"""
    return q2(Decimal(int(adults)) * Decimal(adult_price) + Decimal(int(children or 0)) * Decimal(child_price))


def mode_of(charge: WaterCharge) -> str:
    """这条水费是按人数录的还是直接填的金额。"""
    return MODE_PERSONS if charge.adults is not None else MODE_AMOUNT


def covers_period(lease: Lease, period: str) -> bool:
    """合同在该账期里有没有占用房间的日子（占用口径取 domain/occupancy.occupied_until）。

    取消的合同（从未入住）、起租前的账期、退租账期之后的账期都没有水费可录。
    """
    start, end = period_range(period)
    if lease.start_date > end:
        return False
    return occupancy.occupied_until(lease, end, end) >= max(lease.start_date, start)


# ---------------------------------------------------------------- 取数
def charge_amounts(db: Session, lease_ids: Iterable[int], period: str) -> dict[int, Decimal]:
    """{合同: 该账期水费记录金额}。"""
    ids = list(lease_ids)
    if not ids:
        return {}
    rows = (
        db.query(WaterCharge.lease_id, WaterCharge.amount)
        .filter(WaterCharge.lease_id.in_(ids), WaterCharge.billing_month == period)
        .all()
    )
    totals: dict[int, Decimal] = {}
    for lease_id, amount in rows:
        totals[lease_id] = q2(totals.get(lease_id, Decimal("0")) + Decimal(amount or 0))
    return totals


def utility_amounts(db: Session, lease_ids: Iterable[int], period: str) -> dict[tuple[int, str], Decimal]:
    """{(合同, 表类型): 当月金额}——某合同某月该收的水电。

    电 = 归属该合同那段电表读数的金额；水 = 归属该合同那段**历史**水表读数金额 + 水费记录
    金额。出账、联动同步、退租结算都只读这里：以前它们各自读 `meter_chain.lease_amounts`，
    水费按人计之后少读一处就会漏收（或在一处重复计）水费。
    """
    ids = list(lease_ids)
    totals = meter_chain.lease_amounts(db, ids, period)
    for lease_id, amount in charge_amounts(db, ids, period).items():
        key = (lease_id, "water")
        totals[key] = q2(totals.get(key, Decimal("0")) + amount)
    return totals


def find(db: Session, lease_id: int, period: str) -> WaterCharge | None:
    return (
        db.query(WaterCharge)
        .filter(WaterCharge.lease_id == lease_id, WaterCharge.billing_month == period)
        .first()
    )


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


def is_locked(db: Session, lease_id: int, period: str) -> bool:
    return (lease_id, period) in locked_keys(db, [lease_id], [period])


def serialize(charge: WaterCharge, locked: bool) -> dict:
    return {
        "id": charge.id,
        "lease_id": charge.lease_id,
        "room_id": charge.room_id,
        "billing_month": charge.billing_month,
        "adults": charge.adults,
        "children": charge.children,
        "adult_price": float(charge.adult_price) if charge.adult_price is not None else None,
        "child_price": float(charge.child_price) if charge.child_price is not None else None,
        "amount": float(charge.amount),
        "mode": mode_of(charge),
        "locked": locked,
    }


# ---------------------------------------------------------------- 写入
def _check_input(adults: int | None, children: int | None, amount) -> None:
    """人数（大人 + 可省略的小孩）与金额二选一。小孩数只跟大人数一起出现。"""
    if (adults is None) == (amount is None):
        raise AppError(400, "水费请填写人数或金额（二选一）", WATER_CHARGE_INPUT_INVALID)
    if adults is None and children is not None:
        raise AppError(400, "填小孩数时请同时填大人数；直接填金额时不填人数", WATER_CHARGE_INPUT_INVALID)
    if adults is not None and not ADULTS_MIN <= int(adults) <= ADULTS_MAX:
        raise AppError(400, f"大人数应在 {ADULTS_MIN}-{ADULTS_MAX} 之间", WATER_CHARGE_INPUT_INVALID)
    if children is not None and not CHILDREN_MIN <= int(children) <= CHILDREN_MAX:
        raise AppError(400, f"小孩数应在 {CHILDREN_MIN}-{CHILDREN_MAX} 之间", WATER_CHARGE_INPUT_INVALID)
    if amount is not None and not Decimal("0") <= Decimal(amount) <= MONEY_MAX:
        raise AppError(400, "水费金额不能为负数或超过上限", WATER_CHARGE_INPUT_INVALID)


def upsert(
    db: Session,
    lease: Lease,
    period: str,
    *,
    adults: int | None = None,
    children: int | None = None,
    amount=None,
    operator_id: int | None = None,
) -> WaterCharge:
    """写/更新该合同该账期的水费记录，**不同步账单、不查锁定**。

    退租结算直接调它：结算自己会把承载账单重算到公平值（已收的单多退少补），不该被
    「承载单已结清」挡住。页面录入走 `save()`。

    单价快照：按人数录时，已有记录且带快照价的沿用快照（与读数改值沿用首次录入单价
    同一口径）；新记录或从「直接填金额」改成按人数时取当前单价。小孩数省略 = 0。
    """
    _check_input(adults, children, amount)
    record = find(db, lease.id, period)
    if adults is not None:
        if record is not None and record.adult_price is not None and record.child_price is not None:
            adult_price, child_price = record.adult_price, record.child_price
        else:
            adult_price, child_price = prices(db)
        kids = int(children or 0)
        values = {
            "adults": int(adults), "children": kids,
            "adult_price": q2(adult_price), "child_price": q2(child_price),
            "amount": amount_of(adults, kids, adult_price, child_price),
        }
    else:
        values = {"adults": None, "children": None, "adult_price": None, "child_price": None, "amount": q2(amount)}
    if record is None:
        record = WaterCharge(room_id=lease.room_id, lease_id=lease.id, billing_month=period)
        db.add(record)
    for key, value in values.items():
        setattr(record, key, value)
    if operator_id is not None:
        record.operator_id = operator_id
    db.flush()
    return record


def _sync(db: Session, lease: Lease, period: str) -> None:
    from .bill_service import sync_combined_bill_after_reading  # 见模块 docstring「依赖方向」

    sync_combined_bill_after_reading(db, lease.room_id, period, lease.id, subject=SYNC_SUBJECT)


def save(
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
    _check_input(adults, children, amount)
    if not covers_period(lease, period):
        raise AppError(
            400, f"合同 {lease.lease_no} 在 {period} 没有占用房间，不能录水费", WATER_CHARGE_PERIOD_INVALID
        )
    existing = find(db, lease.id, period)
    charges_money = adults is not None or (amount is not None and Decimal(amount) > 0)
    if (existing is not None or charges_money) and is_locked(db, lease.id, period):
        raise AppError(400, f"合同 {lease.lease_no} {period} 账单已结清，不能修改水费", WATER_CHARGE_LOCKED)
    record = upsert(db, lease, period, adults=adults, children=children, amount=amount, operator_id=operator_id)
    _sync(db, lease, period)
    return record


def delete(db: Session, record: WaterCharge) -> None:
    """删除水费记录并同步承载账单。承载账单已有收款（部分或结清）时拒绝。**不提交。**"""
    from .bill_service import utility_carrier_bills  # 见模块 docstring「依赖方向」

    lease = db.get(Lease, record.lease_id)
    carriers = utility_carrier_bills(db, record.room_id, record.billing_month, record.lease_id, ("partial", "paid"))
    if any(q2(b.amount_received or 0) > 0 for b in carriers):
        raise AppError(
            400, f"{record.billing_month} 账单已有收款，不能删除水费，请改为修改金额", WATER_CHARGE_LOCKED
        )
    period = record.billing_month
    db.delete(record)
    db.flush()
    if lease is not None:
        _sync(db, lease, period)


def purge_after(db: Session, lease_id: int, period: str) -> list[str]:
    """删除该合同退租账期（`period`）**之后**的全部水费记录，返回被删记录的账期（D6）。

    补办退租（退租日早于已录的后续账期水费）时，那些账期人已经不在了，水费记录留着
    就没有承载账单（退租会作废未来账期的周期单），自检第 6 项永久报红。

    **不同步账单、不查锁定、不提交，只供退租结算在同一事务内调用**：结算随后统一作废
    未来账期的承载单；未来账期已收款的承载单不作废、只在结算提示里列出（预收款人工处理）。
    """
    records = (
        db.query(WaterCharge)
        .filter(WaterCharge.lease_id == lease_id, WaterCharge.billing_month > period)
        .order_by(WaterCharge.billing_month)
        .all()
    )
    months = [r.billing_month for r in records]
    for record in records:
        db.delete(record)
    db.flush()
    return months
