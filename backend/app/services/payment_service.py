"""资金流水：收款与押金退款是同一件事的两个方向，规则在这里单点维护。

以前两条流程在 API 层各写一份约 80 行的副本（幂等、行锁、校验、入账、状态推进），
改一处很容易漏另一处——比如退款路径就漏了幂等键并发撞车的兜底。现在统一走
register_payment：

- 幂等键先查后撞：查询命中直接返回既有流水；并发撞唯一约束时回退再查
- FOR UPDATE 行锁：并发收款时后到者等前一笔提交后读到新的 amount_received，
  被「不超过剩余应缴」挡下
- 方向规则：in 只能收非退款单，out 只能登记押金退还单——押金是负债不是收入，
  口径由 bill_kind 判定，这里不写死类型清单

权限边界（ADR 0007）：收款是房管员的日常业务；退款（钱出）只允许管理员。
权限判断属于路由层，这里只管账务规则本身。

客户端入参的两条额外规则（`client=True`，收款/退款接口都传）：
- 幂等键：空串/纯空白当「没带键」（U-21，以前写进唯一列，第二笔撞约束 500）；以系统
  保留前缀开头的拒收（U-22，前缀清单归 deposit_settlement.RESERVED_KEY_PREFIXES）
- 收退款时间（E2）：带时区的先换算成业务时区；不早于下限、不晚于当前业务时间（U-06）。
  下限：收款 = min(签约日, 起租日)，退款 = 押金退还单开单日（退租日），见 `paid_at_floor`。微秒一律**截断**——payment_record.paid_at 是秒精度 DATETIME，MySQL 会把
  23:59:59.7 四舍五入成次日 00:00:00，月末最后半秒的收款跨月

撤销押金抵扣（`reverse_offset`）也在这里：amount_received 只在本模块改。
"""
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.errors import (
    AppError,
    BILL_ALREADY_VOIDED,
    BILL_NOT_FOUND,
    BILL_SETTLED,
    IDEMPOTENCY_KEY_CONFLICT,
    IDEMPOTENCY_KEY_RESERVED,
    NOT_A_REFUND_BILL,
    PAID_AT_INVALID,
    PAY_AMOUNT_INVALID,
    PAY_OVER_REMAINING,
    PAYMENT_USE_REFUND,
)
from ..domain import bill_kind, occupancy
from ..domain.charges import q2
from ..models.models import Bill, PaymentRecord
from ..utils import timez
from ..utils.seq import next_no
from ..utils.timez import now
# 模块引用而非 from-import：deposit_settlement 在顶层 import 本模块（循环依赖），
# 属性在调用时才取
from . import deposit_settlement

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
    for prefix in deposit_settlement.RESERVED_KEY_PREFIXES:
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
      （退租日记在起租日前一天、早于起租日，从未入住）开的单 = 取消当天，即单子的应缴日。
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
        return bill.due_date, "押金退还单开单日"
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


def lock_bill(db: Session, bill_id: int) -> Bill:
    """取账单并加行锁：并发收退款时先到先得，避免两笔同时通过「不超过剩余应缴」的校验。

    改额、作废这些「要求还没收过钱」的写操作也用这一把锁（api/v1/bills.py），
    锁内看到的 amount_received 才是判断依据——否则可能作废一张刚收到钱的账单。

    若调用方已经在会话里准备了账单字段，先定向 flush 该 Bill 再刷新；调用方应只在锁前
    准备 amount_due/detail，amount_received/status 由拿锁后的资金服务推进。
    """
    # 长会话可能在另一请求提交收款前已经读过账单，需用 ``populate_existing`` 刷新。
    # 若调用方已准备 amount_due/detail，先只 flush 这个已加载对象：这样合法修改先落库并
    # 取得行锁，随后刷新能拿到最新 amount_received/status，也不会把本地修改覆盖掉。
    identity = db.identity_map.get((Bill, (bill_id,), None))
    if identity is not None and inspect(identity).modified:
        # 所有现有调用方都在拿锁后改 amount_received/status；锁前 dirty 只允许调用方
        # 准备自身账单字段（尤其 amount_due/detail），因此 flush 不会覆盖并发收款。
        db.flush([identity])

    with db.no_autoflush:
        bill = (
            db.query(Bill)
            .filter(Bill.id == bill_id)
            .with_for_update()
            .populate_existing()
            .first()
        )
    if bill is None:
        raise AppError(404, "账单不存在", BILL_NOT_FOUND)
    return bill


def register_payment(
    db: Session,
    *,
    bill_id: int,
    amount: Decimal | float | None,
    pay_method: str,
    paid_at: datetime | None,
    operator_id: int,
    direction: str,
    idempotency_key: str | None,
    remark: str | None = None,
    commit: bool = True,
    client: bool = False,
    before_commit: Callable[[Bill, PaymentRecord], None] | None = None,
) -> tuple[Bill, PaymentRecord, bool]:
    """登记一笔资金流水并推进账单状态，返回 (账单, 流水, 是否幂等命中)。

    退款（direction="out"）的 amount 传 None 表示按待退金额全额退还。

    `commit=False`：只 flush 不提交，由调用方在自己的事务里统一提交——退租结算要在
    持有合同行锁的同一个事务里登记押金抵扣，中途提交会提前释放锁。此时幂等键撞
    唯一约束的兜底（回滚再查）不适用，IntegrityError 原样抛给调用方。

    `client=True`：入参来自收款/退款接口——幂等键与收退款时间按客户端规则校验
    （见模块 docstring）。系统内部流水（押金抵扣）用保留前缀的键，不传它。

    `before_commit`：新流水落库前、同一事务里调用（接口用它写操作日志）。以前日志在
    提交流水之后另起一次提交：那次提交失败、前端带同一幂等键重试时命中「已入账」，
    这笔收退款就永远没有日志（B-07）。幂等命中时不调用——日志随首次入账一起写过了。
    """
    rules = DIRECTION_RULES[direction]
    if client:
        idempotency_key = client_idempotency_key(idempotency_key)
    paid_at_given = paid_at is not None
    paid_at = normalize_paid_at(paid_at)

    if idempotency_key:
        existing = _idempotent_hit(db, idempotency_key, bill_id)
        if existing:
            return db.get(Bill, existing.bill_id), existing, True

    bill = lock_bill(db, bill_id)
    if idempotency_key:
        # 锁前查询只作快速路径；锁内复查保证等待首个写入者的请求重放原流水，
        # 不会再插入一行，也不会误报账单已结清。
        existing = _idempotent_hit(db, idempotency_key, bill_id, current=True)
        if existing:
            return bill, existing, True
    if direction == "in":
        if bill.status == "voided":
            raise AppError(400, "已作废账单不能收款", BILL_ALREADY_VOIDED)
        if bill_kind.is_refund(bill.type):
            raise AppError(400, "押金退还请使用「登记退款」", PAYMENT_USE_REFUND)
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
    )
    db.add(record)
    bill.amount_received = Decimal(bill.amount_received) + final_amount
    if bill.amount_received >= bill.amount_due:
        bill.status = "paid"
        bill.paid_at = paid_at
    else:
        bill.status = "partial"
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
        return db.get(Bill, bill_id), existing, True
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
    )
    db.add(reversal)
    bill.amount_received = q2(Decimal(bill.amount_received) - amount)
    if bill.amount_received <= 0:
        bill.status = "unpaid"
        bill.paid_at = None
    elif bill.amount_received < bill.amount_due:
        bill.status = "partial"
        bill.paid_at = None
    db.flush()
    return reversal
