"""改账单：入口 `edit_bill`（`PATCH /bills/{id}` 只做鉴权与日志）。改额规则 D2（已部分收款可改额）、
D4（押金退还单改低 → 退租后追加扣款）与押金改额仅管理员（ADR-0007）都在这里。

**D2**：账单收了一部分、剩下的要抹零或补收时，允许改应收；新应收不得低于已收（否则
多收的钱无处安放），等于已收即结清。差额落成 discount（调低）或 surcharge（调高）行，
`amount_due` 仍只经 `Charges.apply_to` 写（ADR-0002）。

**D4**：押金退还单的金额是「退给租客多少钱」。管理员把它从 R 改低成 R'，意味着退租后
又决定从押金里多扣 R − R'（发现损坏、补算费用……）。以前只把退还单改小，差额永远留在
「在手押金」里：不转收入、没有单据、台账有一笔不知去向的钱。现在：

1. 开一张「退租后追加扣款」单（赔偿类，金额 R − R'，账期 = 当月，应缴日 = 今天），
   meta `refund_bill_id` 指回退还单；
2. 立即用押金抵扣结清（`pay_method=deposit` 流水，走 `register_payment`，幂等键用
   deposit_settlement 的保留前缀）——押金抵扣计入当天收入、从在手押金扣掉；
3. 退还单里先扣押金部分、押金部分不够才动多缴（与退租结算 `plan_offsets` 同一顺序）：
   动到多缴的那部分记 `ovp-deduct` 流水，同步调小退还单的 `overpaid` meta。决定 C（G3）：
   整笔扣款都计改单当天的「其他」收入——押金部分是押金转收入，多缴部分是原本要退给租客的钱
   改成留下；退租账期的多缴冲回按结算时的值（`overpaid_settled`）不变，不改写已过去的月份。
   退还单可以改到 0（全部扣下，决定 B），押金退还单不能作废。

改高：不得超过退租结算算出的应退额（退还单的 `deposit_refund` 行），并按**后进先出**
撤销此前的追加扣款（作废扣款单、用负数流水冲回抵扣）——钱只能从撤销的扣款里回来，
不能凭空多退。撤销多了（最后一张扣款单只需撤一部分）就整张撤掉、再按差额重新开一张，
单据永远是「一张扣款单 = 一次完整的押金抵扣」。退还单改到「= 已退」后按 D2 结清，
但只要挂着追加扣款，改高照样允许（`reopens_settled_refund`），撤销后回到部分退款 / 未退。

依赖方向：本模块 import bill_service（建单）与 deposit_settlement（前缀、多缴口径）；
二者都不 import 本模块。
"""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..core.errors import (
    ADMIN_REQUIRED,
    AMOUNT_INVALID,
    AppError,
    BILL_ALREADY_VOIDED,
    BILL_AMOUNT_BELOW_RECEIVED,
    BILL_ONLY_UNPAID_EDITABLE,
    REFUND_RAISE_EXCEEDS_SETTLEMENT,
)
from ..domain import bill_kind, ledger_keys
from ..domain.charges import Charges, positive_q2, q2
from ..domain.enums import DEPOSIT_OFFSET_PAY_METHOD
from ..models.models import Bill, PaymentRecord
from ..utils.text import append_remark
from . import deposit_settlement, ledger as flows, payment_service
from .bill_service import create_bill

DEDUCTION_REMARK = "退租后追加扣款"
UNDO_SUFFIX = "undo"


def settle_status(bill: Bill, at: datetime | None = None) -> None:
    """改额后按已收与新应收重算状态：已收 ≥ 应收即结清（D2「等于已收即结清」）。"""
    received = q2(bill.amount_received)
    due = q2(bill.amount_due)
    # 应收 0 只可能是押金退还单改到 0（全部扣下，决定 B）：没有要退的钱，即结清
    if received >= due and (received > 0 or due <= 0):
        bill.status = "paid"
        bill.paid_at = bill.paid_at or at or payment_service.normalize_paid_at(None)
    elif received > 0:
        bill.status = "partial"
        bill.paid_at = None
    else:
        bill.status = "unpaid"
        bill.paid_at = None


def check_not_below_received(bill: Bill, new_amount: Decimal) -> None:
    received = q2(bill.amount_received)
    if q2(new_amount) < received:
        what = "已退" if bill_kind.is_refund(bill.type) else "已收"
        raise AppError(
            400, f"新应收不能低于{what}金额 {received}（{what}多少就至少改到多少）", BILL_AMOUNT_BELOW_RECEIVED
        )


# ---------------------------------------------------------------- D4
def settlement_ceiling(bill: Bill) -> Decimal:
    """退租结算算出的应退额：退还单的 deposit_refund 行（改额只动 discount / surcharge 行）。"""
    gross = Charges.of(bill).get(bill_kind.DEPOSIT_REFUND_CODE)
    return q2(gross) if gross > 0 else q2(bill.amount_due)


def deductions_of(db: Session, refund_bill: Bill) -> list[Bill]:
    """这张退还单名下未作废的追加扣款单，新的在前（撤销按后进先出）。"""
    rows = (
        db.query(Bill)
        .filter(
            Bill.lease_id == refund_bill.lease_id,
            Bill.type == bill_kind.COMPENSATION_CODE,
            Bill.status != "voided",
            or_(Bill.refund_source_bill_id == refund_bill.id, Bill.refund_source_bill_id.is_(None)),
        )
        .order_by(Bill.id.desc())
        .all()
    )
    return [b for b in rows if (b.refund_source_bill_id or _refund_bill_id(b.detail)) == refund_bill.id]


def _refund_bill_id(detail) -> int:
    """追加扣款单 meta 里指回的退还单 id；没有或无法解析为 0。"""
    if not isinstance(detail, dict):
        return 0
    try:
        return int(detail.get("refund_bill_id") or 0)
    except (TypeError, ValueError):
        return 0


def settled_refunds_with_deductions(db: Session, bills: list[Bill]) -> set[int]:
    """这一批账单里「已结清、但挂着未作废追加扣款」的押金退还单 id：它们还能改高撤销扣款
    （`reopens_settled_refund`）。账单列表一次查完，前端据此放出调整入口，不自己推这条规则。"""
    refunds = {b.id: b.lease_id for b in bills if bill_kind.is_refund(b.type) and b.status == "paid"}
    if not refunds:
        return set()
    rows = (
        db.query(Bill.refund_source_bill_id, Bill.detail)
        .filter(
            Bill.lease_id.in_(set(refunds.values())),
            Bill.type == bill_kind.COMPENSATION_CODE,
            Bill.status != "voided",
            or_(Bill.refund_source_bill_id.in_(refunds), Bill.refund_source_bill_id.is_(None)),
        )
        .all()
    )
    return {source_id or _refund_bill_id(detail) for source_id, detail in rows} & set(refunds)


def reopens_settled_refund(db: Session, bill: Bill, new_amount: Decimal) -> bool:
    """已结清的押金退还单能否改额：**改高**且其上挂着可撤销的追加扣款（T2u 待确认 3）。

    退还单改低到「= 已退」时按 D2 结清（paid），之后一般不能再改额。但这时差额已经开成了
    追加扣款，管理员发现扣错了得能撤回：改高按后进先出撤销扣款，退还单回到 partial / unpaid，
    差额照常登记退款。上限仍是结算应退额（`adjust_refund_bill` 里的 `settlement_ceiling`）。
    没有追加扣款的已结清退还单（正常全额退款）照旧不能改额——钱已经全退出去了。
    """
    if not bill_kind.is_refund(bill.type) or bill.status != "paid":
        return False
    return q2(new_amount) > q2(bill.amount_due) and bool(deductions_of(db, bill))


def _set_refund_amount(refund_bill: Bill, amount: Decimal, overpaid: Decimal) -> None:
    charges = Charges.of(refund_bill).adjust_total_to(amount)
    new_over = q2(max(overpaid, Decimal("0")))
    current_over = deposit_settlement.overpaid(refund_bill.detail)
    if new_over != current_over and "overpaid_settled" not in charges.meta:
        # 第一次动到多缴前记下结算时随单退回的多缴：退租账期的收入冲回按它，不随 D4 改写（决定 C）
        charges.set_meta(overpaid_settled=float(current_over))
    charges.set_meta(overpaid=float(new_over))
    charges.apply_to(refund_bill)
    settle_status(refund_bill)


def _deduct(db: Session, refund_bill: Bill, amount: Decimal, operator_id: int) -> Bill:
    """退还单改低 amount：开追加扣款单并用押金（先）/多缴（后）抵扣结清。不提交。"""
    current = q2(refund_bill.amount_due)
    over = deposit_settlement.overpaid(refund_bill.detail)
    deposit_part = q2(max(current - over, Decimal("0")))
    from_deposit = q2(min(amount, deposit_part))
    from_overpaid = q2(amount - from_deposit)
    _set_refund_amount(refund_bill, q2(current - amount), q2(over - from_overpaid))

    at = payment_service.normalize_paid_at(None)
    lease = refund_bill.lease
    charges = Charges.single(bill_kind.COMPENSATION_CODE, amount).set_meta(refund_bill_id=refund_bill.id)
    deduction = create_bill(
        db, lease, bill_kind.COMPENSATION_CODE, at.strftime("%Y-%m"), charges, at.date(),
        remark=f"{DEDUCTION_REMARK}：押金退还单 {refund_bill.bill_no} 应退 {current}→{refund_bill.amount_due}",
    )
    deduction.refund_source_bill_id = refund_bill.id
    db.flush()
    for prefix, part in (
        (ledger_keys.DEPOSIT_OFFSET_PREFIX, from_deposit),
        # 动用的多缴（决定 C）：ovp-deduct 流水计改单当天「其他」收入，不再「退租账期少冲回」
        (ledger_keys.OVERPAID_DEDUCT_PREFIX, from_overpaid),
    ):
        if part <= 0:
            continue
        label = "押金" if prefix == ledger_keys.DEPOSIT_OFFSET_PREFIX else "多缴"
        payment_service.register_payment(
            db,
            bill_id=deduction.id,
            amount=part,
            pay_method=DEPOSIT_OFFSET_PAY_METHOD,
            paid_at=at,
            operator_id=operator_id,
            direction="in",
            idempotency_key=ledger_keys.offset_key(prefix, lease.id, deduction.id),
            flow_kind=flows.kind_for_prefix(prefix),
            settlement_lease_id=lease.id,
            remark=f"{DEDUCTION_REMARK}：{label}抵扣",
            commit=False,
        )
    refund_bill.remark = append_remark(
        refund_bill.remark, f"应退 {current}→{refund_bill.amount_due}，差额转追加扣款 {deduction.bill_no}"
    )
    return deduction


def _undo(db: Session, refund_bill: Bill, deduction: Bill, operator_id: int) -> Decimal:
    """撤销一张追加扣款：冲回它的押金/多缴抵扣流水、作废它、把钱还给退还单。返回撤回额。"""
    lease_id = refund_bill.lease_id
    restored_overpaid = Decimal("0")
    legacy_overpaid = Decimal("0")
    records = db.query(PaymentRecord).filter(PaymentRecord.bill_id == deduction.id).all()
    for rec in records:
        kind = flows.flow_kind(rec)
        if (kind not in (flows.DEPOSIT, flows.OVERPAID, flows.DEDUCTION)
                or flows.settlement_lease_id(rec) != lease_id or q2(rec.amount) <= 0):
            continue
        payment_service.reverse_offset(
            db,
            record=rec,
            operator_id=operator_id,
            idempotency_key=f"{rec.idempotency_key}:{UNDO_SUFFIX}",
            remark=f"撤销{DEDUCTION_REMARK}：冲回抵扣",
        )
        if kind in (flows.DEDUCTION, flows.OVERPAID):
            restored_overpaid += q2(rec.amount)
        if kind == flows.OVERPAID:
            # 功能上线前的旧扣款：当时靠「退租账期少冲回」计的收入，撤销时冲回也要回到那里
            legacy_overpaid += q2(rec.amount)
    amount = q2(deduction.amount_due)
    deduction.status = "voided"
    deduction.remark = append_remark(deduction.remark, f"押金退还单 {refund_bill.bill_no} 改高，撤销本次扣款")
    over = deposit_settlement.overpaid(refund_bill.detail)
    _set_refund_amount(refund_bill, q2(refund_bill.amount_due + amount), q2(over + restored_overpaid))
    if legacy_overpaid > 0 and isinstance(refund_bill.detail, dict) and "overpaid_settled" in refund_bill.detail:
        charges = Charges.of(refund_bill)
        charges.set_meta(overpaid_settled=float(q2(deposit_settlement.settled_overpaid(refund_bill.detail) + legacy_overpaid)))
        charges.apply_to(refund_bill)
    return amount


def adjust_refund_bill(db: Session, refund_bill: Bill, new_amount: Decimal, operator_id: int) -> dict:
    """管理员改押金退还单金额（调用方已加行锁、已校验管理员）。不提交。

    返回 {"deduction_bill": {...} | None, "undone_bills": [单号…]} 给接口响应。
    """
    target = q2(new_amount)
    check_not_below_received(refund_bill, target)
    ceiling = settlement_ceiling(refund_bill)
    if target > ceiling:
        raise AppError(
            400, f"押金退还单金额不能超过退租结算时算出的应退 {ceiling}", REFUND_RAISE_EXCEEDS_SETTLEMENT
        )
    result: dict = {"deduction_bill": None, "undone_bills": []}
    current = q2(refund_bill.amount_due)
    if target > current:
        # 后进先出撤销追加扣款，直到退还单回到 ≥ 目标
        for deduction in deductions_of(db, refund_bill):
            if q2(refund_bill.amount_due) >= target:
                break
            _undo(db, refund_bill, deduction, operator_id)
            result["undone_bills"].append(deduction.bill_no)
        current = q2(refund_bill.amount_due)
        if current < target:
            # 撤完了仍不够：剩下的是功能上线前的旧改低（差额一直留在在手押金里，没转过收入），
            # 退还单直接回调；上限已被结算应退额挡住，不会凭空多退
            over = deposit_settlement.overpaid(refund_bill.detail)
            _set_refund_amount(refund_bill, target, over)
            current = target
    if target < current:
        deduction = _deduct(db, refund_bill, q2(current - target), operator_id)
        result["deduction_bill"] = {
            "bill_id": deduction.id,
            "bill_no": deduction.bill_no,
            "amount": float(deduction.amount_due),
        }
    return result


def edit_bill(
    db: Session, bill: Bill, *, amount_due, due_date, remark, role: str, operator_id: int
) -> dict:
    """改账单（应收金额、应缴日、备注）的全部规则；调用方已对账单加行锁（与收款互斥），**不提交**。

    - **已部分收款也能改额**（D2，「收一部分、剩下抹零」）：新应收不得低于已收
      （`bill_amount_below_received`），等于已收即结清。已结清 / 已作废的单不能改额。
    - 应缴日与备注：未作废的单都能改（含已收款、已结清）。
    - 押金单与押金退还单改额仅管理员（ADR-0007）。押金退还单改低 → 差额开「退租后追加
      扣款」单并用押金抵扣，改高 → 按后进先出撤销追加扣款、不超过结算应退额（D4）。
      退还单改到「= 已退」结清后，只要挂着追加扣款，仍可改高撤销（`reopens_settled_refund`）。

    返回押金退还单改额的结果（`deduction_bill` / `undone_bills`），其它情况为空 dict。
    """
    if bill.status == "voided":
        raise AppError(400, "已作废的账单不能修改", BILL_ALREADY_VOIDED)
    # 前端保存时总会带上 amount_due（只改日期 / 备注也带原值）：与现值相同（按分）就当没改，
    # 不触发任何改额规则——否则已结清单改不了备注、房管员改不了押金单的应缴日、
    # 押金退还单会凭空走一遍追加扣款流程
    amount_changed = amount_due is not None and q2(amount_due) != q2(bill.amount_due)
    # 例外：已结清的押金退还单改高、且挂着可撤销的追加扣款（D4 撤销扣款，T2u 待确认 3）
    if (
        amount_changed
        and bill.status not in ("unpaid", "partial")
        and not reopens_settled_refund(db, bill, amount_due)
    ):
        raise AppError(400, "已结清的账单不能修改金额", BILL_ONLY_UNPAID_EDITABLE)
    # 押金与押金退还的金额是押金负债本身：退还单的金额决定退给租客多少钱（钱出），
    # 押金单的金额决定退租时要退多少——两者改额都按「退款仅管理员」处理（ADR-0007）。
    # 改应缴日与备注不动钱，房管员照常可改。
    if amount_changed and bill.type in bill_kind.DEPOSIT_CODES and role != "admin":
        raise AppError(403, "押金与押金退还单的金额只有管理员可以修改", ADMIN_REQUIRED)
    adjustment: dict = {}
    if amount_changed:
        # 先舍入到分再判（U-18，口径在 charges.positive_q2）：0.004 会被舍成 0.00
        if bill_kind.is_refund(bill.type):
            # 押金退还单可以改到 0（决定 B）：全部扣下，差额照常开「退租后追加扣款」
            adjustment = adjust_refund_bill(db, bill, q2(amount_due), operator_id)
        elif (amount := positive_q2(amount_due)) is None:
            raise AppError(400, "金额必须大于 0（按分舍入后）", AMOUNT_INVALID)
        else:
            check_not_below_received(bill, amount)
            # 调低记 discount、调高记 surcharge：后续抄表只重算水电行，调整不会被冲掉
            Charges.of(bill).adjust_total_to(amount).apply_to(bill)
            settle_status(bill)
    if due_date is not None:
        bill.due_date = due_date
    if remark is not None:
        bill.remark = remark
    return adjustment
