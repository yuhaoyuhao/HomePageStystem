"""退租结算：把一份在住合同收口成「已退租」，算清押金、欠缴与多缴。

流程（抄表快照 → 当期折算 → 作废未来账期 → 押金收尾 → 抵扣 → 开退还单 → 释放房间）在这里；
每一步的规则归各自的所有者：押金、欠缴范围、多缴、抵扣与退款算术归 `deposit_settlement`，
水费归 `water_fee`，终读归 `utility_billing`，折算归 `domain/periods`，房态归 `occupancy`。

入口只有 `checkout_settlement`，它按顺序调下面的步骤函数（`_final_utilities`、
`_settle_rent_bill`、`_cancel_future_bills`、`_close_deposit_bills`、`_absorb_pending_overpaid`、
`_open_compensation_bill`）。步骤之间的顺序是规则的一部分，只在入口里排，不要在步骤里互相调。

以前它是 `bill_service`（出账）里最大的一块（约 390 行），是那个文件改得最多的部分。
锁序：房间 → 合同 → 账单（与出账、抄表、收款同序，ADR-0004）。
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..core.errors import AMOUNT_INVALID, AppError, CHECKOUT_DATE_INVALID, LEASE_NOT_CHECKOUTABLE
from ..domain import bill_kind, overdue, periods
from ..domain import clock as clock_module
from ..domain.charges import UTILITY_KEYS, Charges, q2
from ..domain.clock import Clock
from ..domain.enums import OCCUPYING_LEASE_STATUSES
from ..models.models import Bill, Lease, PaymentRecord
from ..utils.text import append_remark
from . import (
    bill_state, deposit_settlement, income, locks, meter_chain, payment_service, succession, utility_billing, water_fee,
)
from .bill_service import create_bill
from .occupancy import sync_rooms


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
    out = {"discount": Decimal("0"), "surcharge": Decimal("0"), "refund_discount": Decimal("0")}
    if original is None:
        return out
    out["refund_discount"] = original.get("refund_discount")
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


def _unpaid_without_payment_history(db: Session, bill: Bill) -> bool:
    if bill.status != "unpaid" or bill.amount_received != 0:
        return False
    return not bill_state.has_payment_history(db, bill.id)


@dataclass
class _Created:
    """本次结算新开的账单：单号给结果，id 用来标「本次新开」。"""

    bill_nos: list[str] = field(default_factory=list)
    ids: set[int] = field(default_factory=set)

    def add(self, bill: Bill) -> None:
        self.bill_nos.append(bill.bill_no)
        self.ids.add(bill.id)


@dataclass
class _RentSettlement:
    """第 2 步的结果：折算口径，以及退租账期租金单重算出的多缴。"""

    prorated: Decimal
    occupied_days: int
    # 退租账期原有的那张租金单（作废重开的也算）；没有为 None
    rent_bill: Bill | None
    overpaid: Decimal = Decimal("0")
    # {来源单 id: 这张单贡献的多缴}，交给 payment_service.reserve_checkout_cash 标记占用
    reserved_sources: dict[int, Decimal] = field(default_factory=dict)


def _check_checkoutable(lease: Lease, checkout: date, today_: date) -> None:
    if checkout < lease.start_date:
        raise AppError(400, "退租日期不能早于合同开始日期", CHECKOUT_DATE_INVALID)
    if checkout > today_:
        raise AppError(400, "退租日期不能晚于今天", CHECKOUT_DATE_INVALID)
    # 可办理退租结算的合同状态 = OCCUPYING_LEASE_STATUSES：到期未退约的也必须能走结算，
    # 否则押金退不了、超期租金收不到。
    if lease.status not in OCCUPYING_LEASE_STATUSES:
        raise AppError(400, "该合同已退租或状态异常，无法办理退租", LEASE_NOT_CHECKOUTABLE)


def _successor_note(db: Session, lease: Lease) -> str:
    """已续约出待生效的接续合同：退租照办（租客可能先离开一段、到起租日再回来，房间转「已预订」），
    但接续合同到起租日会照常生效、每月出账。不提示的话，人不回来了还在收租（A-07）"""
    successor = succession.successor_of(db, lease)
    if successor is None or successor.status != "pending":
        return ""
    return (
        f"该合同已续约出待生效合同 {successor.lease_no}（{successor.start_date} 起），退租后它仍会按期生效、出账；"
        "租客不再续住的话，请到该合同取消"
    )


def _final_utilities(
    db: Session,
    lease: Lease,
    checkout: date,
    period: str,
    *,
    electric_reading: Decimal | None,
    water_adults: int | None,
    water_children: int | None,
    water_amount: Decimal | None,
    operator_id: int,
) -> tuple[Charges, str]:
    """第 1 步，退租抄表快照：返回 `(退租账期的水电金额, 水费来源)`。只有电表抄读数；水费按人计。"""
    final = Charges()
    if electric_reading is not None:
        final.set("electric", utility_billing.record_final_reading(db, lease, checkout, "electric", electric_reading, operator_id))
    # 退租账期的水费：给了人数/金额就写进水费记录（不查锁定——下面的结算会把已收的承载单
    # 重算到公平值，多退少补）。之后统一按 water_fee 的口径取：历史水表读数 + 水费记录
    water_given = water_adults is not None or water_children is not None or water_amount is not None
    if water_given:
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
    # 本月水费从哪来：这次填的 / 抄表页已录的 / 没有。退租弹窗据此在预览里列出水费，
    # 并在已录过时默认不另录（另录会覆盖已录的金额）
    water_source = "input" if water_given else ("recorded" if (lease.id, "water") in recorded else "none")
    if electric_reading is None:
        final.set("electric", q2(recorded.get((lease.id, "electric"), Decimal("0"))))
    return final, water_source


def _settle_rent_bill(
    db: Session, lease: Lease, checkout: date, period: str, final: Charges, created: _Created,
) -> _RentSettlement:
    """第 2 步，当期租金按住满天数折算（与出账同一个 prorate 口径），落到退租账期的租金单上。

    三种情况：没有当期单 → 应收大于 0 就新开；有单且没收过钱 → 作废重开；
    已收 / 部分收 → 行项目改写成结算构成，已收高出的部分是多缴。
    """
    occupied_days, days_in_month = periods.occupied_days_in(period, lease.start_date, checkout)
    prorated = periods.prorate(lease.rent_price, occupied_days, days_in_month)
    result = _RentSettlement(prorated=prorated, occupied_days=occupied_days, rent_bill=None)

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
    result.rent_bill = rent_bill
    if rent_bill is None:
        if settle.total() > 0:
            created.add(create_bill(db, lease, "rent", period, settle, checkout, remark=checkout_remark))
        return result

    # 当期租金单上的手工减免 / 调增按折算比例带到结算应收：9 月租金手工减到 800、15 号退租，
    # 应收 400 而不是按原价折半的 500；调到 1200 则结 600（已收的调增不当多缴退回，见
    # `_carried_adjustments`）。作废重开与原单调整两条路径都用这个 settle。
    # 这里读的是结算改动之前的费用构成与已收：下面才开始改写这张单。
    for key, amount in _carried_adjustments(Charges.of(rent_bill), prorated, q2(rent_bill.amount_received)).items():
        settle.set(key, amount)
    if settle.total() < 0:
        raise AppError(400, "退款减免超过退租结算应收，请先核对账单", AMOUNT_INVALID)

    if _unpaid_without_payment_history(db, rent_bill):
        rent_bill.status = "voided"
        rent_bill.remark = append_remark(rent_bill.remark, "退租折算作废")
        if settle.total() > 0:
            created.add(create_bill(db, lease, "rent", period, settle, checkout, remark=checkout_remark))
        return result

    # 已收/部分收：租金按天折算、水电按终读重算，**行项目本身**改写成结算构成
    # （租金折算 + 水 + 电 + 按比例保留的减免），不再用 discount 行吸收差额
    # （U-04）。应收就是公平值，已收高出的部分是租客多缴，并入押金退还。
    old_total = q2(rent_bill.amount_due)
    # 保留说明性 meta；overpaid_out 按本次最终结果重写（不 floor，U-04；自检第 3 项对
    # 已退租合同豁免「已收 > 应收」，正是为这种单）
    meta = {k: v for k, v in Charges.of(rent_bill).meta.items() if k != "overpaid_out"}
    rewritten = Charges(settle.items(), meta=meta)
    income.record_checkout_adjustment(db, rent_bill, rewritten, checkout)
    current_overpaid = bill_state.reprice_keeping_overpaid(rent_bill, rewritten, checkout)
    result.reserved_sources[rent_bill.id] = current_overpaid
    result.overpaid = q2(current_overpaid)
    if rent_bill.amount_due != old_total:
        rent_bill.remark = append_remark(rent_bill.remark, f"退租折算调整：应收{old_total}→{rent_bill.amount_due}")
    return result


def _future_cycle_bills(lease_id: int, period: str) -> tuple:
    """退租账期之后的出账周期单（过滤条件）。作废未来应收与统计未来预收共用这个范围。"""
    return (
        Bill.lease_id == lease_id,
        Bill.type.in_(bill_kind.BILLING_CYCLE_CODES),
        Bill.period.isnot(None),
        Bill.period > period,
    )


def _cancel_future_bills(db: Session, lease: Lease, period: str, checkout: date) -> None:
    """第 3 步，作废退租日之后账期的未收**出账账单**（人已离开，不再追缴未来月份）。

    手工开的单（赔偿/其他等）不论账期都是真实债务，不作废，之后从押金抵扣（D3）。
    """
    future = (
        db.query(Bill, db.query(PaymentRecord.id).filter(PaymentRecord.bill_id == Bill.id).exists())
        .filter(*_future_cycle_bills(lease.id, period), Bill.status.in_(overdue.UNSETTLED))
    )
    for bill, has_history in future:
        # 取消尚未收的未来应收；有收退款记录的保留原单、预收余额及双向资金记录。
        kept = bill_state.cancel_remaining(db, bill, checkout, has_history=bool(has_history))
        bill.remark = append_remark(bill.remark, "退租取消未来应收，保留收退款记录" if kept else "退租作废")
    db.flush()


def _prepaid_future(db: Session, lease: Lease, period: str) -> Decimal:
    """未来账期已收的钱（预交的租金等）：不自动退，提示出来让人工决定。"""
    total = (
        db.query(func.coalesce(func.sum(Bill.amount_received), 0))
        .filter(
            *_future_cycle_bills(lease.id, period),
            Bill.amount_received > 0,
            Bill.status.in_(["partial", "paid"]),
        )
        .scalar()
    )
    return q2(total)


def _close_deposit_bills(db: Session, lease: Lease, checkout: date) -> None:
    """押金账单收尾（在结转之后做，前驱结转过来的押金单一并处理）：

    - 一分没收的作废：人都走了不会再交押金，留着会被当成欠款追缴
    - 收了一部分的把应收调到已收额并结清：退租按实收押金结算，没收到的那部分不再追缴
    """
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
        bill_state.settle(dep_bill, checkout)
        dep_bill.remark = append_remark(dep_bill.remark, f"退租按实收结清：应收{old_due}→{dep_bill.amount_due}")


def _absorb_pending_overpaid(
    db: Session, lease: Lease, checkout: date, rent: _RentSettlement, created: _Created,
) -> Decimal:
    """本合同与续约链前驱上记着、还没处理的多缴（续约降租、续约承接拆分到期月留下的）一并结算：
    先抵欠缴，余下随押金退还（A-05）。并入之后来源单的 overpaid_out 清零，不会被下一次结算再算一遍。

    返回本次结算的多缴合计（第 2 步的 + 这里并入的），并标记被占用的原收款。
    """
    overpaid = rent.overpaid
    reserved_sources = dict(rent.reserved_sources)
    settled_ids = {rent.rent_bill.id} if rent.rent_bill is not None else set()
    for src, amount in deposit_settlement.pending_overpaid(db, lease, settled_ids | created.ids):
        overpaid = q2(overpaid + amount)
        reserved_sources[src.id] = amount
        Charges.of(src).set_meta(overpaid_out=Decimal("0")).apply_to(src)
        src.remark = append_remark(src.remark, f"多缴 {amount} 随 {checkout} 退租结算并入押金退还（或抵欠缴）")
    payment_service.reserve_checkout_cash(db, lease.id, reserved_sources)
    return overpaid


def _open_compensation_bill(
    db: Session, lease: Lease, period: str, checkout: date, compensation: Decimal, remark: str | None,
    created: _Created,
) -> Bill | None:
    """结算参数里的赔偿落成一张赔偿单（账期 = 退租账期、应缴日 = 退租日），排在欠缴之后
    一起核销：押金够就全额抵扣并计入收入，不够的部分是租客真欠的钱，照常追缴。0 不开单。"""
    comp_charges = deposit_settlement.compensation_charges(compensation)
    if comp_charges is None:
        return None
    comp_bill = create_bill(
        db, lease, bill_kind.COMPENSATION_CODE, period, comp_charges, checkout,
        remark=deposit_settlement.COMPENSATION_REMARK + (f"：{remark}" if remark else ""),
    )
    created.add(comp_bill)
    return comp_bill


def _offset_lists(offset_plan, created: _Created, dry_run: bool) -> tuple[list[dict], list[dict]]:
    """抵扣计划 → `(offset_bills, manual_offset_bills)` 两份展示清单。"""
    offset_rows = deposit_settlement.offset_rows(offset_plan)
    for row in offset_rows:
        row["new"] = row["bill_id"] in created.ids
        if dry_run and row["new"]:
            row["bill_id"] = None  # 预览回滚后这张单不存在
    manual_rows = [
        {k: v for k, v in row.items() if k not in ("manual", "new")}
        for row in offset_rows
        if row["manual"] and not row["new"]
    ]
    offset_list = [{k: v for k, v in row.items() if k != "manual"} for row in offset_rows]
    return offset_list, manual_rows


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

    正式结算只 flush，由调用方将资金、合同和操作日志一起 commit；异常时整笔回滚。
    """
    locks.lock_room(db, lease.room_id)
    # 合同行锁：两个退租请求同时到达时，后到者在这里等前者提交，再读到 terminated 被拒。
    # 不锁的话两边都通过下面的状态判断，各开一张押金退还单（押金退两次）。
    # FOR UPDATE 是当前读；populate_existing 让会话里已加载的 lease 被最新值覆盖，
    # 否则状态判断读的还是锁之前的快照。
    lease = locks.lock_lease(db, lease.id)
    # 收款不持有合同写锁，必须在计算前锁定整条链的账单，并刷新已有 ORM 对象。
    deposit_settlement.lock_settlement_bills(db, lease)
    today_ = (clock or clock_module.current()).today()
    checkout = checkout or today_
    _check_checkoutable(lease, checkout, today_)
    successor_note = _successor_note(db, lease)

    period = checkout.strftime("%Y-%m")
    created = _Created()

    # 0. 补办退租（D6）：退租账期之后人已经不在了。该合同那些账期的水费记录删除、读数解除
    # 归属（读数链保留，按空置期处理）；承载账单随下面第 3 步「作废未来账期」一起作废。
    # 不清理的话水费/读数没有承载单，自检第 6 项永久报红。先于终读做：终读重算「下一条」
    # 读数时，已解除归属的下一条不再同步本合同的账单。
    purged_water = water_fee.purge_after(db, lease.id, period)
    detached_readings = meter_chain.detach_after(db, lease.id, period)

    # 1. 退租抄表快照（只有电表；水费按人计）
    final, water_source = _final_utilities(
        db, lease, checkout, period, electric_reading=electric_reading, water_adults=water_adults,
        water_children=water_children, water_amount=water_amount, operator_id=operator_id,
    )
    # 末月电费从哪来（只用于预览 / 结果里告诉人这笔电费算了没有，不参与计算）：
    # 这次填的终读 / 抄表页已录的读数 / 都没有（上次抄表之后的电费不收）
    electric_source = "input" if electric_reading is not None else (
        "recorded" if (lease.id, "electric") in water_fee.utility_amounts(db, [lease.id], period) else "none"
    )
    # 2. 当期租金折算，落到退租账期的租金单上
    rent = _settle_rent_bill(db, lease, checkout, period, final, created)
    # 3. 作废退租日之后账期的未收出账账单
    _cancel_future_bills(db, lease, period, checkout)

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
    _close_deposit_bills(db, lease, checkout)
    overpaid = _absorb_pending_overpaid(db, lease, checkout, rent, created)

    # 赔偿单排在欠缴之后一起核销；取欠缴清单在前、建单在后，两者不重叠
    offset_bills = list(arrears_bills)
    comp_bill = _open_compensation_bill(db, lease, period, checkout, compensation, remark, created)
    if comp_bill is not None:
        offset_bills.append(comp_bill)
        compensation = q2(comp_bill.amount_due)

    # 应退 = 押金 − 欠缴 − 赔偿单 + 多缴；赔偿项就是上面那张单的金额，不再是账外扣减
    refund, refund_charges, formula = deposit_settlement.refund_plan(
        deposit, unpaid_total, compensation, overpaid, electric_deposit=electric_deposit
    )
    # 押金（先）与多缴（后）核销到欠缴账单（含赔偿单）上，记「押金抵扣」流水。
    offset_plan = deposit_settlement.plan_offsets(offset_bills, deposit, overpaid)
    deposit_settlement.apply_offsets(db, lease, offset_plan, operator_id, checkout)
    offset_list, manual_rows = _offset_lists(offset_plan, created, dry_run)

    if refund > 0:
        for b in deposit_settlement.open_refund_bills(
            db, lease, period, refund_charges, checkout, remark=f"押金退还：{formula}", create_bill=create_bill,
        ):
            created.add(b)

    prepaid_future = _prepaid_future(db, lease, period)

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
        "occupied_days": rent.occupied_days,
        "prorated_rent": float(rent.prorated),
        "water": float(final.get("water")),
        "water_source": water_source,
        # 末月电费（终读或已录读数算出的那一笔；没有读数为 0），来源同上
        "electric": float(final.get("electric")),
        "electric_source": electric_source,
        "bills_created": created.bill_nos,
        "refund_bill_pending": refund > 0,
        # 本次被押金（先）与多缴（后）抵扣的全部账单与抵扣额；new = 本次结算新开的单
        "offset_bills": offset_list,
        # 其中退租前手工开的单（赔偿/其他/报修收费等），前端醒目提示（D3）
        "manual_offset_bills": manual_rows,
        "dry_run": dry_run,
        "note": "；".join(
            n
            for n in (
                successor_note,
                manual_note,
                f"未来账期还有预收款项 {prepaid_future}，不自动退还，请人工处理" if prepaid_future > 0 else "",
                f"押金不足以抵扣欠缴，租客还需另付 {q2(-refund)}" if refund < 0 and (unpaid_total > 0 or overpaid > 0 or compensation > 0) else "",
                ("补办退租：" + "，".join(cleanup)) if cleanup else "",
            )
            if n
        ),
    }
    if dry_run:
        # 预览：整个事务回滚——账单、流水、读数、水费、单号序列、合同状态全部退回
        db.rollback()
        return result
    db.flush()
    return result
