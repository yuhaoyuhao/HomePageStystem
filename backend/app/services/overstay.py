"""续约承接与到期月重算：超期占用的租金单在合同状态变化时怎么改。

合同到期不等于人搬走（CONTEXT「到期待退租」）。到期待退租期间按原月租整月逐月出账；之后
两件事会回头改这些单：

* 状态推进把合同转为到期待退租时，到期月从「折算到到期日」改成「住到月底」（`reprice_expiry_month`）；
* 补办续约时，到期月之后已出的超期单改挂到接续合同、按新条款重算，到期月拆给两份合同
  （`hand_over_overstay`）。

以前这四个函数住在 `bill_service`（出账）里，被 10 个提交反复修改，却没有出现在所有者表上。
建单仍走 `bill_service.create_bill`；多缴转抵走 `deposit_settlement.carry_overpaid`。
调用方：`lease_creation`（续约承接）、`lease_lifecycle`（到期月重算）。
"""
from decimal import Decimal

from sqlalchemy.orm import Session

from ..domain import bill_kind, periods
from ..domain.charges import Charges, q2
from ..models.models import Bill, Lease, MeterReading, WaterCharge
from ..utils.text import append_remark
from . import deposit_settlement, locks
from .bill_service import create_bill, has_payment_history


def _reprice_rent_line(db: Session, bill: Bill, rent: Decimal, *, basis: str, cut: str) -> str:
    """把租金单的租金行改成 `rent`，按已收推进状态，返回追加到备注里的说明。

    续约承接（月租可能调整）与到期月重算共用这一份：
    - 新应收为 0 且未收款：这个月并不占用，作废
    - 已预收结清、新应收低于已收：金额不动，差额交人工退（CONTEXT「超期占用」）
    - 部分收款、新应收低于已收：按 ADR-0005「不 floor」落到新公平值并结清，多缴记 `overpaid_out`
    - 其余：改额，按已收推进 paid / partial

    `basis` / `cut` 只进备注：「按{basis}应收…」「{cut}多缴…」（续约是「新合同」「续约降租后」）。
    """
    from ..utils.timez import now

    charges = Charges.of(bill)
    charges.set("rent", rent)
    received = q2(bill.amount_received or 0)
    total = charges.total()
    if total == 0 and received == 0:
        charges.apply_to(bill)
        history = has_payment_history(db, bill.id)
        bill.status = "paid" if history else "voided"
        return f"；{basis}该月无租期，" + ("保留收退款记录" if history else "作废")
    if total < received and bill.status == "paid":
        return f"；按{basis}应收 {total} 低于已收 {received}，金额未改，差额请人工退还"
    if total < received:
        out = q2(received - total)
        charges.set_meta(overpaid_out=out)
        charges.apply_to(bill)
        bill.status = "paid"
        bill.paid_at = bill.paid_at or now()
        return f"，按{basis}重算应收 {total}；{cut}多缴 {out}，退租结算时随押金退还或抵欠缴"
    charges.apply_to(bill)
    if received > 0 and received >= total:
        bill.status = "paid"
        bill.paid_at = bill.paid_at or now()
    elif received > 0:
        # 从结清退回部分收款：结清时间一并清掉（A-15，与 refund_adjustment.settle_status 同口径）
        bill.status = "partial"
        bill.paid_at = None
    return f"，按{basis}重算应收 {total}"


def reprice_expiry_month(db: Session, lease: Lease) -> None:
    """按 `periods.rent_for_period` 重算合同到期月那张租金单的租金行。

    到期月的口径随合同状态变：到期前按天折算到到期日；到期待退租（人还住着）住到月底；
    续约收口（退租日 = 到期日）又回到折算到到期日。到期月的账单通常在月初、合同还在租期内时
    就出了，状态变化时不重算，按时出账的合同到期月剩下的天数就白住（A-01）。
    状态推进把合同转为到期待退租时、续约承接时调用。已结清后口径变低的单金额不动（交人工退差）。
    """
    period = lease.end_date.strftime("%Y-%m")
    bill = locks.for_update(
        db,
        db.query(Bill)
        .filter(Bill.lease_id == lease.id, Bill.type == "rent", Bill.period == period, Bill.status != "voided")
        .order_by(Bill.id),
        locks.BILL,
    ).first()
    if bill is None:
        return
    target = periods.rent_for_period(lease, period)
    if q2(Charges.of(bill).get("rent")) == target:
        return
    bill.remark = append_remark(
        bill.remark, "到期月租金重算" + _reprice_rent_line(db, bill, target, basis="实际占用天数", cut="")
    )


def _split_expiry_month(db: Session, old: Lease, new: Lease, operator_id: int | None) -> None:
    """续约承接时把原合同到期月拆给两份合同（A-01）。

    原合同超期期间，到期月租金单被重算成住到月底（`reprice_expiry_month`），租客可能已经按这个
    数交了钱。续约后接续合同从到期日次日起住，这个月要拆开：

    - 原合同的到期月回到按天折算到到期日；已收超出它这一份的部分是多缴，按 ADR-0005 不 floor，
      记在来源单 `overpaid_out`
    - 接续合同补出它在到期月的租金单（原合同的单早已出过，出账不会回头给它补）
    - 原合同的多缴其实就是接续合同这几天已交的租金：用多缴抵扣流水（`ovp-offset`，已计过收入、
      不重复计）抵到接续合同那张单上；抵不完的仍记在原单上交人工退还

    不这样拆的话，已交清的原单「金额不动」、接续合同再开一张，同几天收两次。
    """
    from ..utils.timez import now

    period = old.end_date.strftime("%Y-%m")
    old_bill = locks.for_update(
        db,
        db.query(Bill)
        .filter(Bill.lease_id == old.id, Bill.type == "rent", Bill.period == period, Bill.status != "voided")
        .order_by(Bill.id),
        locks.BILL,
    ).first()
    excess = Decimal("0")
    if old_bill is not None:
        charges = Charges.of(old_bill)
        charges.set("rent", periods.rent_for_period(old, period))
        received = q2(old_bill.amount_received or 0)
        total = charges.total()
        if total != q2(old_bill.amount_due):
            if received > total:
                excess = q2(received - total)
                charges.set_meta(overpaid_out=excess)
            charges.apply_to(old_bill)
            if received > 0 and received >= old_bill.amount_due:
                old_bill.status = "paid"
                old_bill.paid_at = old_bill.paid_at or now()
            elif received > 0:
                old_bill.status = "partial"
                old_bill.paid_at = None
            old_bill.remark = append_remark(
                old_bill.remark,
                f"续约承接：到期月折算到 {old.end_date}，应收 {total}"
                + (f"；已收超出的 {excess} 是接续合同 {new.lease_no} 的租金" if excess > 0 else ""),
            )

    if new.start_date.strftime("%Y-%m") != period:
        return
    rent = periods.rent_for_period(new, period)
    new_bill = (
        db.query(Bill)
        .filter(Bill.lease_id == new.id, Bill.type == "rent", Bill.period == period, Bill.status != "voided")
        .order_by(Bill.id)
        .first()
    )
    if new_bill is None and rent > 0:
        new_bill = create_bill(
            db, new, "rent", period, Charges.single("rent", rent), periods.due_date(new, period),
            remark=f"续约承接：原合同 {old.lease_no} 到期月 {old.end_date} 之后由本合同计租",
        )
    if new_bill is None or excess <= 0:
        return
    used = min(excess, q2(new_bill.amount_due) - q2(new_bill.amount_received or 0))
    if used <= 0:
        return
    deposit_settlement.carry_overpaid(
        db, src=old_bill, dst=new_bill, dst_lease=new, amount=used, operator_id=operator_id,
        remark=f"续约承接：原合同 {old.lease_no} 到期月已交的超期租金抵扣",
    )
    if old_bill is not None:
        # 来源单的多缴只记还没转抵掉的部分：接续合同退租时按它并入退还（pending_overpaid），
        # 记全额的话已经转抵过的那部分会再退一次
        Charges.of(old_bill).set_meta(overpaid_out=q2(excess - used)).apply_to(old_bill)
        old_bill.remark = append_remark(old_bill.remark, f"其中 {used} 已抵扣到 {new_bill.bill_no}")




def hand_over_overstay(db: Session, old: Lease, new: Lease, operator_id: int | None = None) -> list[Bill]:
    """续约承接（U-03 / D-01）：原合同到期月之后已出的出账周期单、读数、水费记录转给接续合同。

    到期未退的合同在超期占用月份逐月出了整月租金单（`periods.is_overstay_period`）；之后补办续约，
    接续合同从原到期日 + 1 起算，这些月份本该由它出账。以前续约只把原合同收口为已退租：

    - 原合同名下未收的超期单成了孤儿（已退租账期之后的周期单不追缴，自检第 7 项报红）
    - 给接续合同补出同一账期时看不到原合同那张，同月租金收两遍

    现在把这些单据**改挂**到接续合同名下，而不是作废重开：已收的钱连同流水留在原单上，
    不丢、不用退了再收；接续合同出账时按「同合同同账期已存在」幂等跳过，同月只有一张租金单。
    租金行按接续合同的条款重算（`periods.rent_for_period`：月租可能在续约时调整）；
    重算后应收低于已收的（续约降租）：已预收结清的单不动金额，只记备注，交人工退差；
    部分收款的单按「不 floor」（ADR-0005）落到新公平值并结清，多缴记 `detail.overpaid_out`，
    备注写明多缴额交人工退还或抵扣（G2，T1u 第二轮「待确认」1）。
    读数与水费记录随账单一起改挂，否则承载关系断开（自检第 6 项报红、同步写不到账单上）。

    改挂的只是账期**晚于原合同到期月**的单据。到期月由两份合同分摊（`_split_expiry_month`）：原合同回到按天折算到
    到期日，接续合同补出次日起的部分，原合同多收的转抵过去。
    手工开的赔偿 / 其他等单据属于租客与原合同的约定，不动。
    """
    end_month = old.end_date.strftime("%Y-%m")
    moved = locks.for_update(
        db,
        db.query(Bill)
        .filter(
            Bill.lease_id == old.id,
            Bill.period > end_month,
            Bill.type.in_(bill_kind.BILLING_CYCLE_CODES),
            Bill.status != "voided",
        )
        .order_by(Bill.period, Bill.id),
        locks.BILL,
    ).all()
    for bill in moved:
        bill.lease_id = new.id
        note = f"续约承接：原合同 {old.lease_no} 超期占用单转由 {new.lease_no} 承接"
        if bill.type == "rent":
            note += _reprice_rent_line(db, bill, periods.rent_for_period(new, bill.period), basis="新合同", cut="续约降租后")
        bill.remark = append_remark(bill.remark, note)
    # 到期月：原合同已收口（退租日 = 到期日），回到按天折算到到期日；接续合同从次日起住，
    # 补出它在到期月剩下的天数。原合同超期期间到期月被重算成住到月底（reprice_expiry_month），
    # 不拆回来的话这个月由原合同收整月、接续合同出账时又按「已存在」跳过或再收一遍
    _split_expiry_month(db, old, new, operator_id)
    for model in (MeterReading, WaterCharge):
        db.query(model).filter(model.lease_id == old.id, model.billing_month > end_month).update(
            {model.lease_id: new.id}, synchronize_session=False
        )
    db.flush()
    return moved
