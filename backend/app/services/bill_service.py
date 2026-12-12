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
* **续约承接 / 到期月重算（超期占用单）** → `services/overstay.py`。
* **退租结算** → `services/lease_checkout.py`。
* **到账月收入（流水分桶、多缴冲回）** → `services/income.py`。
* **应缴日** → `domain/periods.due_date`，**账龄区间** → `domain/overdue.AGING_BUCKETS`。

剩下的这些都在这里，因为它们共享同一件事：读合同 → 写账单。
"""
from datetime import date
from decimal import Decimal
from typing import Iterable

from ..core.errors import (
    AppError,
    BILL_ALREADY_VOIDED,
    LEASE_OVERLAP,
    BILL_VOID_HAS_PAYMENTS,
    REFUND_BILL_VOID_FORBIDDEN,
)
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from ..domain import bill_kind, limits
from ..domain import periods
from ..domain.charges import UTILITY_KEYS, Charges, q2
from ..models.models import Bill, Lease, OperationLog
from ..utils.seq import next_no, next_numbers
from ..utils.text import append_remark
from ..domain.enums import LIVE_LEASE_STATUSES
from . import bill_state, locks, overdue, water_fee
from .audit import log_op
from .occupancy import checked_out_clause


# ---------------- 建单 ----------------
def _new_bill(
    lease: Lease,
    btype: str,
    period: str | None,
    charges: Charges,
    due_date: date,
    remark: str | None = None,
) -> Bill:
    """单张建单与月度批量出账共用，单号在写入前分配。"""
    bill = Bill(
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
    return bill


def create_bill(
    db: Session,
    lease: Lease,
    btype: str,
    period: str | None,
    charges: Charges,
    due_date: date,
    remark: str | None = None,
) -> Bill:
    bill = _new_bill(lease, btype, period, charges, due_date, remark)
    bill.bill_no = next_no(db, "ZD")
    db.add(bill)
    db.flush()
    return bill


def void_bill(db: Session, bill_id: int, *, operator_id: int, ip: str | None, reason: str | None = None) -> Bill:
    """人为作废一张账单：唯一实现，护栏只写在这里。

    调用方负责权限：账单页的作废只给管理员（ADR-0007）；报修工单改成房东承担 / 取消时
    作废它自己开出的维修费单（services/repair_billing），是房管员唯一能触发的作废。
    退租、取消合同、水电承载这些系统流程里的作废不走这里，它们各自在流程内收尾。
    """
    # 行锁内判「没有收款」：与并发收款互斥（locks.lock_bill），避免作废一张刚收到钱的账单
    bill = locks.lock_bill(db, bill_id)
    if bill.status == "voided":
        raise AppError(400, "账单已作废", BILL_ALREADY_VOIDED)
    if bill_kind.is_refund(bill.type):
        # 决定 B：作废会让押金滞留在「在手」、不转收入、没有单据（BUG-NEW-02），一律走改额
        raise AppError(400, "押金退还单不能作废，如需扣下押金请改额（改到 0 即全部扣下）", REFUND_BILL_VOID_FORBIDDEN)
    if bill.amount_received > 0 or bill_state.has_payment_history(db, bill.id):
        raise AppError(400, "该账单已有收款记录，不能作废", BILL_VOID_HAS_PAYMENTS)
    bill.status = "voided"
    detail = {"bill_no": bill.bill_no, "amount": float(bill.amount_due)}
    if reason:
        bill.remark = append_remark(bill.remark, f"{reason}，账单作废")
        detail["reason"] = reason
    log_op(db, operator_id, "账单", "作废", detail, ip=ip)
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


def _unpaid_clause() -> tuple:
    """「租客还欠多少」的口径：未结清的单，押金退还单除外（那是房东欠租客的，永远不算租客欠款），
    已退租合同退租账期之后的周期单也除外——它们不再追缴（`overdue.not_chased_clause`，A-13）。
    **需先 join Lease。**"""
    return (Bill.status.in_(overdue.UNSETTLED), Bill.type.notin_(bill_kind.REFUND_CODES), *overdue.not_chased_clause())


def lease_unpaid_totals(db: Session, lease_ids: Iterable[int]) -> dict[int, Decimal]:
    """{合同: 未收合计}：`lease_unpaid_total` 的批量版（合同列表一次查完），口径相同。没有欠款的合同不在结果里。"""
    ids = list(lease_ids)
    if not ids:
        return {}
    rows = (
        db.query(Bill.lease_id, func.coalesce(func.sum(Bill.amount_due - Bill.amount_received), 0))
        .join(Lease, Bill.lease_id == Lease.id)
        .filter(Bill.lease_id.in_(ids), *_unpaid_clause())
        .group_by(Bill.lease_id)
        .all()
    )
    return {lease_id: Decimal(total) for lease_id, total in rows}


def lease_unpaid_total(db: Session, lease_id: int) -> Decimal:
    """合同未收合计（合同列表与详情展示用）：仍在追缴的未结清单之和。

    退租结算从押金里扣的欠缴不用这个，用 `deposit_settlement.arrears`（口径不同：
    要算上续约链前驱、手工单不论账期）。
    """
    return (
        db.query(func.coalesce(func.sum(Bill.amount_due - Bill.amount_received), 0))
        .join(Lease, Bill.lease_id == Lease.id)
        .filter(Bill.lease_id == lease_id, *_unpaid_clause())
        .scalar()
    )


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
            if isinstance(item, dict) and item.get("code") == LEASE_OVERLAP:
                continue
            try:
                found.add((int(item["lease_id"]), str(detail["period"])))
            except (KeyError, TypeError, ValueError):
                continue
    return found


def generate_bills(db: Session, period: str, *, commit: bool = True) -> dict:
    """为某账期生成账单（幂等：同合同同账期同类型已存在则跳过）。

    - 租金每月一张（平房只有月付），首末月按实际天数折算；当月水电并入同一张综合账单。
    - 到期待退租（expired）的合同：到期月也住到月底（`periods.rent_for_period`）；之后每个月是「超期占用」，
      按原月租整月逐月出账（`periods.is_overstay_period`），直到办理退租结算。
    - 已退租的合同（含续约收口的旧合同）仍补出**退租日及之前**漏出的账期，按退租日
      折算（`periods.lease_occupied_end`）。退租账期本身已由退租结算出单，下面的
      「已存在」判断会跳过它；取消的合同（checkout_date 早于起租日，从未入住）不出账。

    并发：先按 id 锁房间，再锁待出账合同，与水电、退租的锁序相同。先查后插在两个会话
    同时出同一账期时会各插一份（没有唯一约束兜底），后到者等前者提交后才往下走；
    「已存在」判断用加锁读（FOR SHARE），读的是最新已提交的账单，而不是事务快照。
    """
    start, end = periods.period_range(period)
    candidates = (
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
                    checked_out_clause(Lease),
                    Lease.checkout_date >= start,
                ),
            ),
        )
    )
    room_ids = [rid for (rid,) in candidates.with_entities(Lease.room_id).distinct().order_by(Lease.room_id)]
    locks.lock_rooms(db, room_ids)
    leases = locks.for_update(db, candidates.order_by(Lease.id), locks.LEASE).populate_existing().all()
    if not leases:
        if commit:
            db.commit()
        return {"period": period, "created_count": 0, "created": [], "skipped_count": 0, "skipped": []}

    lease_ids = [lease.id for lease in leases]
    # 本账期的未作废账单：用来判「已存在」（同合同同账期已有租金单则跳过）
    rows = locks.for_update(
        db,
        db.query(Bill.lease_id, Bill.type).filter(
            Bill.lease_id.in_(lease_ids),
            Bill.period == period,
            Bill.status != "voided",
        ),
        locks.BILL,
        read=True,
    ).all()
    exist_map = {(lease_id, btype) for lease_id, btype in rows}
    # 读数按「段」归属合同（meter_chain）：月中换租时上一任的终读归上一任、新租客的
    # 月底读数归新租客，各收各的。以前按房间取整月读数、再用「月中退租的房间整月水电
    # 已并入结算单」的特例挡掉新租客，结果新租客那段水电整段漏收。
    # 水费按人计（ADR-0010）：水 = 历史水表读数金额 + 水费记录，口径归 water_fee
    reading_totals = water_fee.utility_amounts(db, lease_ids, period)

    pending: list[Bill] = []
    # 金额超过 DECIMAL(10,2) 的合同跳过并报告（U-11）：以前落库时 MySQL 报 1264 → 500，
    # 而且整批回滚，同账期其他合同的账单一起没出
    skipped: list[dict] = []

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

    conflicts = periods.overstay_conflicts(leases, period)
    for lease in leases:
        if other := conflicts.get(lease.id):
            skipped.append({
                "lease_id": lease.id, "lease_no": lease.lease_no, "room_id": lease.room_id,
                "type": "rent", "code": LEASE_OVERLAP,
                "reason": f"与合同 {other.lease_no} 存在超期占用冲突，请先核对退租和交接日期再出账",
            })
            continue
        if (lease.id, "rent") in exist_map:
            continue

        # ---- 租金（超期占用月按整月，其余按与租期重叠的天数折算）+ 当月水电 ----
        overstay = periods.is_overstay_period(lease, period)
        rent_total = periods.rent_for_period(lease, period)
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
                pending.append(_new_bill(lease, "rent", period, charges, periods.due_date(lease, period), head))

    # 只给未跳过的单据取号。月度结果不用自增 id，可在同一事务内批量写入，避免逐张 flush。
    if pending:
        for bill, number in zip(pending, next_numbers(db, "ZD", len(pending)), strict=True):
            bill.bill_no = number
        db.bulk_save_objects(pending)
    created = [
        {"bill_no": b.bill_no, "room_id": b.room_id, "type": b.type, "amount": float(b.amount_due)}
        for b in pending
    ]
    if commit:
        db.commit()
    else:
        db.flush()
    return {
        "period": period, "created_count": len(created), "created": created,
        "skipped_count": len(skipped), "skipped": skipped,
    }
