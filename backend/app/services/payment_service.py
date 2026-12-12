"""资金流水：收款与押金退款是同一件事的两个方向，规则在这里单点维护。

以前两条流程在 API 层各写一份约 80 行的副本（幂等、行锁、校验、入账、状态推进），
改一处很容易漏另一处——比如退款路径就漏了幂等键并发撞车的兜底。

入口按操作分开，每个只收自己用得到的参数：
- `receive`：接口登记收款（钱进）；
- `refund`：接口登记押金退还单的退款（钱出）；
- `refund_receipt`：普通退款，逐笔冲回一笔原收款；
- `record_offset`：系统流水，押金 / 多缴抵扣进一张欠缴单（不提交，调用方持锁统一提交）。

前三个共用同一套核心规则（`_register`），普通退款另有组装（`_register_ordinary_refund`）：

- 幂等键先查后撞：查询命中直接返回既有流水；并发撞唯一约束时回退再查
- FOR UPDATE 行锁：并发收款时后到者等前一笔提交后读到新的 amount_received，
  被「不超过剩余应缴」挡下
- 方向规则：in 只能收非退款单，out 只能登记押金退还单——押金是负债不是收入，
  口径由 bill_kind 判定，这里不写死类型清单

权限边界（ADR 0007）：收款是房管员的日常业务；退款（钱出）只允许管理员。
权限判断属于路由层，这里只管账务规则本身。

客户端入参的两条额外规则（`client=True`，收款/退款接口都传）：
- 幂等键：空串/纯空白当「没带键」（U-21，以前写进唯一列，第二笔撞约束 500）；以系统
  保留前缀开头的拒收（U-22，前缀清单归 domain/ledger_keys.RESERVED_KEY_PREFIXES）
- 收退款时间（E2）：带时区的先换算成业务时区；不早于下限、不晚于当前业务时间（U-06）。
  下限：收款 = min(签约日, 起租日)，退款 = 押金退还单开单日（退租日），见 `paid_at_floor`。微秒一律**截断**——payment_record.paid_at 是秒精度 DATETIME，MySQL 会把
  23:59:59.7 四舍五入成次日 00:00:00，月末最后半秒的收款跨月

撤销押金抵扣（`reverse_offset`）也在这里：amount_received 只在本模块改。
"""
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy.exc import IntegrityError
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..core.errors import (
    AppError,
    BILL_ALREADY_VOIDED,
    BILL_SETTLED,
    IDEMPOTENCY_KEY_CONFLICT,
    IDEMPOTENCY_KEY_RESERVED,
    NOT_A_REFUND_BILL,
    PAID_AT_INVALID,
    PAY_AMOUNT_INVALID,
    PAY_OVER_REMAINING,
    PAYMENT_USE_REFUND,
    PAYMENT_NOT_FOUND,
    REFUND_SOURCE_UNVERIFIED,
)
from ..domain import bill_kind, ledger_keys, occupancy, overdue
from ..domain.charges import Charges, q2
from ..domain.enums import DEPOSIT_OFFSET_PAY_METHOD
from ..models.models import Bill, Lease, PaymentRecord
from ..utils import timez
from ..utils.seq import issued_on, next_no
from ..utils.timez import now
from .locks import lock_bill, lock_lease_bills
from .ordinary_refund import RefundEffect, allocate_refund_buckets, plan_refund
from . import bill_state, ledger

# 方向 → (流水编号前缀, 校验文案前缀)
DIRECTION_RULES = {
    "in": {"voucher_prefix": "SJ", "settled": "该账单已结清", "amount_invalid": "收款金额必须大于 0", "over": "收款金额不能超过剩余应缴 {}"},
    "out": {"voucher_prefix": "TK", "settled": "该押金已退还完毕", "amount_invalid": "退款金额必须大于 0", "over": "退款金额不能超过待退 {}"},
}


def client_idempotency_key(key: str | None) -> str | None:
    """客户端传来的幂等键：去首尾空白，空串当「没带键」，拒收系统保留前缀（不区分大小写——
    库的排序规则不区分大小写，`DEP-OFFSET:` 一样会撞上系统键、被台账的 LIKE 认成押金抵扣）。"""
    key = (key or "").strip()
    if not key:
        return None
    lowered = key.lower()
    for prefix in ledger_keys.RESERVED_KEY_PREFIXES:
        if lowered.startswith(prefix.lower()):
            raise AppError(400, f"幂等键不能以系统保留前缀「{prefix}」开头，请更换", IDEMPOTENCY_KEY_RESERVED)
    return key


def normalize_paid_at(paid_at: datetime | None) -> datetime:
    """收退款时间入库前的统一形态：业务时区、naive、秒精度（微秒截断，不四舍五入）。

    缺省取当前业务时间（同样截断微秒：冻结时钟停在 23:59:59.7 时也不能进位到次日）。
    """
    if paid_at is None:
        paid_at = now()
    elif paid_at.tzinfo is not None:
        paid_at = paid_at.astimezone(timez.tz()).replace(tzinfo=None)
    return paid_at.replace(microsecond=0)


def paid_at_floor(bill: Bill, direction: str) -> tuple[date, str] | None:
    """客户端指定收退款时间的下限 `(日期, 说法)`；没有合同的单不设下限。口径只在这里。

    - **收款**：min(合同签约日, 起租日)。签约当天就收待生效合同的押金（起租日在后）是正常业务，
      以前一律卡起租日，签约当天显式传 paid_at 被拒（T2u 待确认 5）。签约日为空的历史合同取起租日。
    - **退款**：该押金退还单的开单日。退租结算开的单 = 退租日（`lease.checkout_date`）；取消合同
      （退租日记在起租日前一天、早于起租日，从未入住）开的单 = 取消当天，取不可变的单号业务日期。
      退款不可能早于退还单存在（T2u 待确认 6：9/10 退租、退款填 9/5 以前也收）。
    """
    lease = bill.lease
    if lease is None:
        return None
    if direction == "in":
        if lease.sign_date is not None and lease.sign_date < lease.start_date:
            return lease.sign_date, "合同签约日"
        return lease.start_date, "合同起租日"
    if not occupancy.checked_out(lease):
        return issued_on(bill.bill_no, "ZD") or bill.created_at.date(), "押金退还单开单日"
    return lease.checkout_date, "押金退还单开单日（退租日）"


def _check_paid_at_range(bill: Bill, paid_at: datetime, direction: str) -> None:
    """客户端指定的收退款时间：不早于下限（`paid_at_floor`）、不晚于当前业务时间（E2）。

    早于下限的钱不属于这份合同 / 这张退还单；未来时间的收款在账期口径里算已收、在到账月
    口径里落在窗口之外，两个口径对不上。
    """
    what = "收款" if direction == "in" else "退款"
    floor = paid_at_floor(bill, direction)
    if floor is not None and paid_at.date() < floor[0]:
        raise AppError(400, f"{what}时间不能早于{floor[1]} {floor[0].isoformat()}", PAID_AT_INVALID)
    current = now().replace(microsecond=0)
    if paid_at > current:
        raise AppError(400, f"{what}时间不能晚于当前时间 {current.strftime('%Y-%m-%d %H:%M:%S')}", PAID_AT_INVALID)


def _idempotent_hit(
    db: Session, key: str, bill_id: int, *, current: bool = False
) -> PaymentRecord | None:
    """查幂等键命中。键的语义是「这次对这张账单的收款意图」——
    跨账单复用同一键是客户端缺陷，直接返回既有流水会把 A 账单的结果发给 B 的请求、
    让 B 分文未入账还显示成功，所以命中其他账单时按冲突拒绝，而不是重放。
    """
    query = db.query(PaymentRecord).filter(PaymentRecord.idempotency_key == key)
    if current:
        # 账单锁等待另一请求提交后，普通 SELECT 可能仍落在旧快照；锁内复查必须用当前读。
        query = query.with_for_update()
    record = query.first()
    if record is not None and record.bill_id != bill_id:
        raise AppError(409, "幂等键已被其他账单使用，请更换幂等键后重试", IDEMPOTENCY_KEY_CONFLICT)
    return record


AfterFlush = Callable[[Bill, PaymentRecord], None]


def receive(
    db: Session, *, bill_id: int, amount: Decimal | float, pay_method: str, paid_at: datetime | None,
    operator_id: int, idempotency_key: str | None, remark: str | None = None,
    before_commit: AfterFlush | None = None, commit: bool = True,
) -> tuple[Bill, PaymentRecord, bool]:
    """接口登记一笔收款（钱进），返回 (账单, 流水, 是否幂等命中)。

    `before_commit`：新流水落库前、同一事务里调用（接口用它写操作日志）。以前日志在
    提交流水之后另起一次提交：那次提交失败、前端带同一幂等键重试时命中「已入账」，
    这笔收款就永远没有日志（B-07）。幂等命中时不调用——日志随首次入账一起写过了。

    `commit=False`：只 flush 不提交，由调用方在自己的事务里统一提交；此时幂等键撞唯一约束的
    兜底（回滚再查）不适用，IntegrityError 原样抛给调用方。
    """
    return _register(
        db, bill_id=bill_id, amount=amount, pay_method=pay_method, paid_at=paid_at, operator_id=operator_id,
        direction="in", idempotency_key=idempotency_key, client=True, remark=remark,
        before_commit=before_commit, commit=commit,
    )


def refund(
    db: Session, *, bill_id: int, amount: Decimal | float | None, pay_method: str, paid_at: datetime | None,
    operator_id: int, idempotency_key: str | None, remark: str | None = None,
    before_commit: AfterFlush | None = None,
) -> tuple[Bill, PaymentRecord, bool]:
    """接口登记押金退还单的一笔退款（钱出）。`amount=None` 按待退金额全额退还。

    只能登记在押金退还单上（`DIRECTION_RULES`）；仅管理员可调（ADR-0007，权限在路由）。
    """
    return _register(
        db, bill_id=bill_id, amount=amount, pay_method=pay_method, paid_at=paid_at, operator_id=operator_id,
        direction="out", idempotency_key=idempotency_key, client=True, remark=remark,
        before_commit=before_commit,
    )


def refund_receipt(
    db: Session, *, bill_id: int, source_payment_id: int, amount: Decimal | float, effect: RefundEffect,
    pay_method: str, paid_at: datetime | None, operator_id: int, idempotency_key: str | None,
    remark: str | None = None, before_commit: AfterFlush | None = None,
) -> tuple[Bill, PaymentRecord, bool]:
    """普通退款：逐笔冲回账单上的一笔原收款，`effect` 决定恢复待收还是同步减免。会提交。"""
    return _register_ordinary_refund(
        db, bill_id=bill_id, source_id=source_payment_id, amount=q2(amount), effect=effect,
        pay_method=pay_method, paid_at=paid_at, operator_id=operator_id,
        key=client_idempotency_key(idempotency_key), remark=remark, before_commit=before_commit,
    )


def record_offset(
    db: Session, *, bill_id: int, amount: Decimal, flow_kind: str, settlement_lease_id: int,
    operator_id: int | None, paid_at: datetime | None, idempotency_key: str, remark: str,
    carry_source_bill_id: int | None = None,
) -> tuple[Bill, PaymentRecord, bool]:
    """系统流水：把押金或多缴抵扣进一张欠缴单（`pay_method=deposit`）。**不提交**。

    退租结算、追加扣款、续约承接的多缴转抵都在持有合同行锁的事务里调它，中途提交会提前
    释放锁。幂等键用 `ledger_keys` 的保留前缀，不走客户端规则。
    """
    return _register(
        db, bill_id=bill_id, amount=amount, pay_method=DEPOSIT_OFFSET_PAY_METHOD, paid_at=paid_at,
        operator_id=operator_id, direction="in", idempotency_key=idempotency_key, remark=remark, commit=False,
        flow_kind=flow_kind, settlement_lease_id=settlement_lease_id, carry_source_bill_id=carry_source_bill_id,
    )


def _register(
    db: Session,
    *,
    bill_id: int,
    amount: Decimal | float | None,
    pay_method: str,
    paid_at: datetime | None,
    operator_id: int | None,
    direction: str,
    idempotency_key: str | None,
    remark: str | None = None,
    commit: bool = True,
    client: bool = False,
    before_commit: AfterFlush | None = None,
    flow_kind: str | None = None,
    settlement_lease_id: int | None = None,
    carry_source_bill_id: int | None = None,
) -> tuple[Bill, PaymentRecord, bool]:
    """收款、退还单退款、系统抵扣共用的核心：幂等、行锁、方向与金额校验、入账、状态推进。

    `client=True` 时幂等键与收退款时间按客户端规则校验（见模块 docstring）。
    """
    rules = DIRECTION_RULES[direction]
    if client:
        idempotency_key = client_idempotency_key(idempotency_key)
    paid_at_given = paid_at is not None
    paid_at = normalize_paid_at(paid_at)

    if idempotency_key:
        existing = _idempotent_hit(db, idempotency_key, bill_id)
        if existing:
            _match_regular(existing, direction)
            return db.get(Bill, existing.bill_id), existing, True

    bill = lock_bill(db, bill_id)
    if idempotency_key:
        # 锁前查询只作快速路径；锁内复查保证等待首个写入者的请求重放原流水，
        # 不会再插入一行，也不会误报账单已结清。
        existing = _idempotent_hit(db, idempotency_key, bill_id, current=True)
        if existing:
            _match_regular(existing, direction)
            return bill, existing, True
    if direction == "in":
        if bill.status == "voided":
            raise AppError(400, "已作废账单不能收款", BILL_ALREADY_VOIDED)
        if bill_kind.is_refund(bill.type):
            raise AppError(400, "押金退还请使用「登记退款」", PAYMENT_USE_REFUND)
        if client and not overdue.is_chased(bill):
            raise AppError(400, "退租后的未来账期不能收款", BILL_SETTLED)
    else:
        if not bill_kind.is_refund(bill.type):
            raise AppError(400, "只有押金退还单可以登记退款", NOT_A_REFUND_BILL)
        if bill.status == "voided":
            raise AppError(400, "该退款单已作废", BILL_ALREADY_VOIDED)

    remaining = Decimal(bill.amount_due) - Decimal(bill.amount_received)
    if remaining <= 0:
        # 并发窗口：拿行锁前对方可能刚好入账（我们的快照里还没有那笔流水）。
        # 带幂等键的请求做一次当前读重查——命中就按幂等重放返回，而不是误报「已结清」
        if idempotency_key:
            fresh = _idempotent_hit(db, idempotency_key, bill_id)
            if fresh is not None:
                _match_regular(fresh, direction)
                return db.get(Bill, bill_id), fresh, True
        raise AppError(400, rules["settled"], BILL_SETTLED)

    final_amount = q2(amount) if amount is not None else q2(remaining)
    if final_amount <= 0:
        raise AppError(400, rules["amount_invalid"], PAY_AMOUNT_INVALID)
    if final_amount > remaining:
        raise AppError(400, rules["over"].format(remaining), PAY_OVER_REMAINING)
    if client and paid_at_given:
        _check_paid_at_range(bill, paid_at, direction)
    record = PaymentRecord(
        bill_id=bill.id,
        amount=final_amount,
        pay_method=pay_method,
        direction=direction,
        paid_at=paid_at,
        operator_id=operator_id,
        voucher_no=next_no(db, rules["voucher_prefix"]),
        idempotency_key=idempotency_key,
        remark=(remark or "").strip() or None,
        flow_kind=flow_kind,
        settlement_lease_id=settlement_lease_id,
        carry_source_bill_id=carry_source_bill_id,
    )
    if direction == "in" and bill_kind.of(bill.type).counts_as_income:
        # 延迟导入：到账报表依赖押金结算，押金结算反过来走本模块登记流水。
        from .income import payment_allocation
        record.income_allocation = payment_allocation(bill, final_amount, bill.amount_received)
        if pay_method != "deposit" and bill.lease is not None and bill.lease.checkout_date is not None:
            record.settlement_reserved = Decimal("0")
            record.settlement_lease_id = bill.lease_id
    db.add(record)
    bill.amount_received = Decimal(bill.amount_received) + final_amount
    bill_state.settle(bill, paid_at, restamp=True)
    try:
        # 流水 flush、审计回调和 commit 放在同一个 IntegrityError 边界里。
        # 带 API 回调时，并发重复键通常在第一次 flush 就失败，而不是等到 commit。
        db.flush()
        if before_commit is not None:
            before_commit(bill, record)
        if not commit:
            db.flush()
            return bill, record, False
        db.commit()
    except IntegrityError:
        # commit=False 属于外层事务，回滚必须由调用方决定；这里回滚会抹掉同一事务里的
        # 退租结算等其他工作。commit=True 才由本函数拥有事务并负责恢复。
        if not commit:
            raise
        # 幂等键并发撞车：另一个请求已入账，返回既有结果而不是报错。
        # 以前只有收款路径有这段兜底，退款路径漏了。
        db.rollback()
        existing = _idempotent_hit(db, idempotency_key, bill_id) if idempotency_key else None
        if existing is None:
            raise
        _match_regular(existing, direction)
        return db.get(Bill, bill_id), existing, True
    db.refresh(bill)
    return bill, record, False


def _match_regular(record: PaymentRecord, direction: str) -> None:
    if record.refund_of_payment_id is not None or record.direction != direction:
        raise AppError(409, "幂等键已用于另一项收退款操作", IDEMPOTENCY_KEY_CONFLICT)


def _cash_receipt(record: PaymentRecord) -> bool:
    return record.direction == "in" and record.pay_method != "deposit" and record.amount > 0


def _unreleased_reserve(bill: Bill) -> Decimal:
    reserved = sum((record.settlement_reserved or Decimal("0") for record in bill.payments), Decimal("0"))
    released = sum((record.amount for record in bill.payments if record.flow_kind == ledger.RELEASE), Decimal("0"))
    return q2(max(reserved + released, Decimal("0")))


def refundable_receipts(bill: Bill) -> dict[int, Decimal]:
    """只返回能追溯到原收款且未被退租结算占用的余额。"""
    if not bill_kind.of(bill.type).counts_as_income or bill.status == "voided":
        return {}
    paid_back: dict[int, Decimal] = {}
    for record in bill.payments:
        if record.refund_of_payment_id is not None:
            sid = record.refund_of_payment_id
            paid_back[sid] = paid_back.get(sid, Decimal("0")) - record.amount
    closed = bill.lease is not None and bill.lease.checkout_date is not None
    available = max(q2(bill.amount_received - _unreleased_reserve(bill)), Decimal("0"))
    # 已退租的单，原收款要有结算占用记录（settlement_reserved 非空）才能核实可退余额。
    return {
        record.id: min(available, max(
            q2(record.amount - (record.settlement_reserved or 0) - paid_back.get(record.id, 0)), Decimal("0")
        ))
        for record in bill.payments if _cash_receipt(record)
        and not (closed and record.settlement_reserved is None)
    }


def mark_renewal_cash(db: Session, lease_id: int) -> None:
    """续约收口时，未参与转抵的可追溯原收款仍可退款。保留已有占用额。"""
    db.flush()
    bills = lock_lease_bills(db, [lease_id])
    ids = [b.id for b in bills if bill_kind.of(b.type).counts_as_income and b.status != "voided"]
    if not ids:
        return
    for record in db.query(PaymentRecord).filter(
        PaymentRecord.bill_id.in_(ids), PaymentRecord.settlement_reserved.is_(None)
    ):
        if _cash_receipt(record) and record.income_allocation is not None:
            record.settlement_reserved = Decimal("0")
    db.flush()


def reserve_checkout_cash(db: Session, lease_id: int | None, used: dict[int, Decimal]) -> None:
    """在已有账单锁内标明退租或续约使用的原收款。超出部分先归较晚收款。"""
    scope = Bill.id.in_(used)
    if lease_id is not None:
        scope = or_(scope, Bill.lease_id == lease_id)
    rows = db.query(PaymentRecord).join(Bill, Bill.id == PaymentRecord.bill_id).filter(
        scope, Bill.type.notin_(bill_kind.NON_INCOME_CODES),
        PaymentRecord.direction == "in", PaymentRecord.pay_method != "deposit", PaymentRecord.amount > 0,
    ).order_by(PaymentRecord.paid_at.desc(), PaymentRecord.id.desc()).all()
    if not rows:
        return
    refunds = dict(db.query(PaymentRecord.refund_of_payment_id, -func.sum(PaymentRecord.amount)).filter(
        PaymentRecord.refund_of_payment_id.in_([record.id for record in rows])
    ).group_by(PaymentRecord.refund_of_payment_id).all())
    remaining = dict(used)
    for record in rows:
        reserved = record.settlement_reserved or Decimal("0")
        take = min(max(record.amount - reserved - refunds.get(record.id, 0), Decimal("0")),
                   remaining.get(record.bill_id, Decimal("0")))
        record.settlement_reserved = q2(reserved + take)
        if lease_id is not None:
            record.settlement_lease_id = lease_id
        remaining[record.bill_id] = q2(remaining.get(record.bill_id, 0) - take)


def _register_ordinary_refund(
    db: Session, *, bill_id: int, source_id: int, amount: Decimal, effect: RefundEffect,
    pay_method: str, paid_at: datetime | None, operator_id: int, key: str | None,
    remark: str | None, before_commit: Callable[[Bill, PaymentRecord], None] | None,
) -> tuple[Bill, PaymentRecord, bool]:
    from .income import BUCKETS, bill_allocations, settled_refund_buckets

    if key is None:
        raise AppError(400, "普通退款必须提供幂等键", PAY_AMOUNT_INVALID)
    timestamp = normalize_paid_at(paid_at)

    def match(record: PaymentRecord) -> None:
        if (record.refund_of_payment_id != source_id or record.amount != -amount
                or record.refund_effect != effect or record.pay_method != pay_method
                or (paid_at is not None and record.paid_at != timestamp)):
            raise AppError(409, "幂等键已用于不同的退款请求", IDEMPOTENCY_KEY_CONFLICT)

    bill = lock_bill(db, bill_id)
    hit = _idempotent_hit(db, key, bill_id, current=True)
    if hit is not None:
        match(hit)
        return bill, hit, True
    source = db.get(PaymentRecord, source_id)
    if source is None or source.bill_id != bill_id:
        raise AppError(404, "原收款不存在", PAYMENT_NOT_FOUND)
    if bill.status == "voided":
        raise AppError(400, "已作废账单不能退款", BILL_ALREADY_VOIDED)
    balances = refundable_receipts(bill)
    if source_id not in balances:
        raise AppError(400, "无法核实这笔原收款在结算后的可退余额", REFUND_SOURCE_UNVERIFIED)
    if amount <= 0 or amount > balances[source_id]:
        raise AppError(400, f"退款金额不能超过可退余额 {balances[source_id]}", PAY_OVER_REMAINING)
    if timestamp < source.paid_at or timestamp > normalize_paid_at(None):
        raise AppError(400, "退款时间必须介于原收款时间与现在之间", PAID_AT_INVALID)
    if source.settlement_lease_id is not None:
        settled = db.get(Lease, source.settlement_lease_id)
        if settled is not None and settled.checkout_date is not None and timestamp.date() < settled.checkout_date:
            raise AppError(400, "结算后的退款调整不能早于原退租结算日期", PAID_AT_INVALID)
    if effect == "restore_due" and not overdue.is_chased(bill):
        raise AppError(400, "该账期退租后不再追缴，请选择同步减免", REFUND_SOURCE_UNVERIFIED)
    reserve = _unreleased_reserve(bill)
    net_received = q2(bill.amount_received - reserve)
    splits = list(bill_allocations(db, bill))
    parts = next(parts.copy() for record, parts, _ in splits if record.id == source_id)
    already = Decimal("0")
    for record, refund_parts, _ in splits:
        if record.refund_of_payment_id == source_id:
            already -= record.amount
            for bucket in BUCKETS:
                parts[bucket] += refund_parts[bucket]
    if source.settlement_lease_id is not None:
        parts = settled_refund_buckets(db, bill, splits)
    try:
        allocated = allocate_refund_buckets(parts, amount)
        plan = plan_refund(
            Charges.of(bill), received=net_received, original_amount=source.amount,
            already_refunded=already + (source.settlement_reserved or 0), amount=amount, effect=effect,
        )
    except ValueError as exc:
        raise AppError(400, str(exc), PAY_OVER_REMAINING) from exc
    record = PaymentRecord(
        bill_id=bill_id, amount=-amount, pay_method=pay_method, direction="out", paid_at=timestamp,
        operator_id=operator_id, voucher_no=next_no(db, "TK"), idempotency_key=key,
        refund_of_payment_id=source_id, refund_effect=effect, remark=(remark or "").strip() or None,
        flow_kind=ledger.ORDINARY_REFUND, income_allocation={bucket: str(-value) for bucket, value in allocated.items()},
        settlement_lease_id=source.settlement_lease_id or (
            bill.lease_id if bill.lease is not None and bill.lease.checkout_date is not None else None
        ),
    )
    if reserve:
        # 原结算已把这笔多缴划给退款单或抵欠；把仍留在原单的数另记非现金调整。
        # 不改原结算，报表也不再冲一次收入。恢复待收只从实际尚留在原单的收入算。
        db.add(PaymentRecord(
            bill_id=bill_id, amount=-reserve, pay_method="deposit", direction="in", paid_at=timestamp,
            operator_id=operator_id, voucher_no=next_no(db, "SJ"), flow_kind=ledger.RELEASE,
            settlement_lease_id=source.settlement_lease_id or bill.lease_id,
            remark="普通退款前结转已被结算占用的收款",
        ))
    pending_overpayment = Decimal(str(plan.charges.meta.get("overpaid_out") or 0))
    adjusted_pending = (source.settlement_lease_id is None and pending_overpayment > 0
                        and plan.overpayment_reduction > 0)
    if adjusted_pending:
        # 未办结的续约多缴可以被现金退款消耗；已结算历史的构成则保留。
        plan.charges.set_meta(overpaid_out=q2(max(pending_overpayment - plan.overpayment_reduction, 0)))
    if effect == "discount" or adjusted_pending:
        plan.charges.apply_to(bill)
    bill.amount_received = plan.received
    bill_state.settle(bill, timestamp)
    db.add(record)
    try:
        db.flush()
        if before_commit is not None:
            before_commit(bill, record)
        db.commit()
    except IntegrityError:
        db.rollback()
        hit = _idempotent_hit(db, key, bill_id)
        if hit is None:
            raise
        match(hit)
        return db.get(Bill, bill_id), hit, True
    db.refresh(bill)
    return bill, record, False


def reverse_offset(
    db: Session,
    *,
    record: PaymentRecord,
    operator_id: int,
    idempotency_key: str,
    remark: str,
) -> PaymentRecord:
    """撤销一笔押金/多缴抵扣流水：记一笔**负数**的同前缀流水，已收同步减回。**不提交**。

    只给「退租后追加扣款」的撤销用（押金退还单改高，D4，services/refund_adjustment）。
    不删原流水（资金记录只增不删）；负数流水与原流水同前缀，所以：
    - 自检第 2 项「已收 = 流水之和」照样成立（X + (−X) = 0）
    - 押金台账 applied 按前缀求和，自动减回，在手押金恢复
    收款接口永远收不到负数（金额必须大于 0），负数流水只可能来自这里。
    """
    bill = lock_bill(db, record.bill_id)
    amount = q2(record.amount)
    from .income import bill_allocations
    allocation = next(parts for row, parts, _ in bill_allocations(db, bill) if row.id == record.id)
    reversal = PaymentRecord(
        bill_id=bill.id,
        amount=-amount,
        pay_method=record.pay_method,
        direction=record.direction,
        paid_at=normalize_paid_at(None),
        operator_id=operator_id,
        voucher_no=next_no(db, DIRECTION_RULES[record.direction]["voucher_prefix"]),
        idempotency_key=idempotency_key,
        remark=remark,
        flow_kind=record.flow_kind,
        settlement_lease_id=record.settlement_lease_id,
        income_allocation={bucket: str(-value) for bucket, value in allocation.items()},
    )
    db.add(reversal)
    bill.amount_received = q2(Decimal(bill.amount_received) - amount)
    bill_state.settle(bill)
    db.flush()
    return reversal
