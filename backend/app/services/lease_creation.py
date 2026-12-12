"""签约：一处 guarded insert，页面签约与 Excel 批量导入共用。

这两条路径以前各自实现同一套签约规则，于是漂移出三处差异：

- **重叠查询**写了两遍（`api/v1/leases.py` 与 `api/v1/imports.py` 各一份，字段相同）
- **「房间可出租」判定**写了两遍（`not in ("vacant", "booked")`）
- **黑名单拦截**写了两遍
- **初始状态**写了两遍，而且**不一样**：导入可以创建一出生就是 `expired` 的合同，
  页面签约结构上做不到（只有 active / pending 两分支）。同一个问题两个答案。

现在它们都调 `create_lease()`。导入路径需要的「行级错误」通过捕获 `AppError` 得到，
所以错误文案与错误码也只有一份。

续约（`create_renewal()`）也是签约的一种，同样收在这里：同一把行锁、同一个重叠查询、
同一个初始状态。它以前在路由里自己插合同，只查「同房同客接续」，漏查与他人预订的重叠。

电费押金（ADR-0010）的开单规则也在这里——签约、续约、补开都是「给一份合同开押金单」：

- 签约：`electric_deposit` 不传取系统参数 `electric_deposit_default`，0 = 不收、不开单；
  单独开一张押金类账单（行项目 `electric_deposit`），与房屋押金单分开收款
- 续约：不传沿用原合同；上调只就差额在新合同上开单，下调不自动退（与房屋押金同规则）
- 补开（`backfill_electric_deposits`）：迁移前签的、仍占用房间的老合同补一张
- 实收、结转、退租合并抵扣与退还归 `deposit_settlement`，这里不碰

入住电表读数（新签才有）也在这里：签约时填的、这间房读数链上的**第一条**电表读数，
只当基数，让入住后第一次正式抄表有「上次读数」、当月电费照常能算。读数怎么入链
由 `meter_chain` 定位、`utility_billing` 写入并联动后续读数。
起租当日或之前已有读数就沿用。只有未来读数时可补更早的基数。

事务约定：**本函数不 commit、不 rollback**。是否提交、失败要不要回滚，由调用方决定——
页面签约要在同一个事务里建租客，导入要逐行收集错误后整批提交。
"""
from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from ..core.errors import (
    AppError,
    AMOUNT_INVALID,
    DATE_OUT_OF_RANGE,
    LEASE_CYCLE_UNSUPPORTED,
    LEASE_DATE_INVALID,
    LEASE_FIXED_FEE_UNSUPPORTED,
    LEASE_HAS_SUCCESSOR,
    LEASE_NOT_FOUND,
    LEASE_NOT_PENDING,
    LEASE_PENDING_NO_RENEW,
    INITIAL_READING_NOT_NEEDED,
    LEASE_OVERLAP,
    LEASE_TERMINATED_NO_RENEW,
    RENEW_DATE_INVALID,
    RENEW_DUPLICATE,
    ROOM_NOT_RENTABLE,
    ROOM_NOT_FOUND,
    TENANT_BLACKLISTED,
    TENANT_NOT_FOUND,
    TENANT_LEASE_OVERLAP,
)
from ..domain import bill_kind, limits, occupancy, periods
from ..domain.charges import Charges, positive_q2, q2
from ..domain.enums import LIVE_LEASE_STATUSES, OCCUPYING_LEASE_STATUSES
from ..domain.succession import successor_start
from ..models.models import Bill, Lease, Room, Tenant
from ..utils.seq import next_no
from ..utils.timez import today as _today
from . import bill_state
from . import deposit_settlement
from . import meter_chain, payment_service, water_fee
from . import locks
from . import succession
from .locks import lock_for_signing, lock_lease, lock_leases
from .bill_service import create_deposit_bill
from .overstay import hand_over_overstay, reprice_expiry_month
from . import utility_billing
from .occupancy import checked_out_clause, next_occupant, sync_rooms
from .settings import electric_deposit_default


def check_terms(
    *,
    payment_cycle: str | None = None,
    fixed_fees: list | None = None,
    dates: tuple[date | None, ...] = (),
    rent_price: Decimal | None = None,
) -> None:
    """新签 / 续约 / 导入共用的条款校验：只认月付（D1）、无固定费用（D8）、日期在合理范围、
    月租按分舍入后 > 0（BUG-NEW-02，口径在 `charges.positive_q2`；续约不传月租 = 沿用，不查）。

    页面入参在 schemas 已挡成 422；这里是签约所有者的最后一道，Excel 导入的行级错误
    也由它的 AppError 得到，文案只有一份。
    """
    if rent_price is not None and positive_q2(rent_price) is None:
        raise AppError(422, "月租必须大于 0（按分舍入后）", AMOUNT_INVALID)
    if payment_cycle is not None and payment_cycle not in periods.SIGNABLE_CYCLES:
        raise AppError(422, "仅支持月付（平房不设季付 / 半年付 / 年付）", LEASE_CYCLE_UNSUPPORTED)
    if fixed_fees:
        raise AppError(422, "不支持固定费用（网费等请手工开「其他」账单）", LEASE_FIXED_FEE_UNSUPPORTED)
    for value in dates:
        if not limits.date_in_range(value):
            raise AppError(422, f"日期 {value} 超出合理范围（{limits.DATE_RANGE_TEXT}）", DATE_OUT_OF_RANGE)


def find_overlaps(
    db: Session,
    room_id: int,
    tenant_id: int,
    start: date,
    end: date,
    exclude_ids: tuple[int, ...] = (),
):
    """该房间 / 该租客在所选时段是否已有生效中的合同。返回 (房间冲突, 租客冲突)。

    同一租客不能同时持有两份生效中的合同：到期未退租（expired）不算生效，
    租客换住房时可以先签新居，老房间走退租结算释放；老合同还没到期就想续约，
    应该走「续约」而不是新签。

    `exclude_ids`：续约时排除被续的原合同（它与接续合同首尾相接，本身不算冲突）。

    **房间**还要算上已退租合同占用到退租日的那段（U-08 / D5）：退租日当天按住满计入上一任，
    新合同起租日早于退租日就是两人同时占房、两份租金；起租日**等于**退租日是同日换租，允许。
    取消的合同（退租日早于起租日，从未入住）不占用。租客侧不算：同一租客退了旧房再签新房，
    新房起租早于旧房退租日是常见的交接，不构成重复占房。

    用加锁读（FOR SHARE）：调用方先拿房/客行锁再查重叠，但同一事务里在拿锁之前往往
    已经有过普通读（鉴权、取房间），InnoDB 的一致性快照停在那一刻——普通 SELECT 看不到
    并发签约方刚提交的合同，锁就白拿了。加锁读读的是最新已提交数据。
    """
    def _first(who):
        query = db.query(Lease).filter(
            who,
            Lease.status.in_(LIVE_LEASE_STATUSES),
            Lease.start_date <= end,
            Lease.end_date >= start,
        )
        if exclude_ids:
            query = query.filter(Lease.id.notin_(exclude_ids))
        return locks.for_update(db, query, locks.LEASE, read=True).first()

    def _checked_out_room():
        query = db.query(Lease).filter(
            Lease.room_id == room_id,
            Lease.status == "terminated",
            checked_out_clause(Lease),
            Lease.start_date <= end,
            Lease.checkout_date > start,
        )
        if exclude_ids:
            query = query.filter(Lease.id.notin_(exclude_ids))
        return locks.for_update(db, query, locks.LEASE, read=True).first()

    room_overlap = _first(Lease.room_id == room_id)
    if room_overlap is None:
        room_overlap = _checked_out_room()
    return room_overlap, _first(Lease.tenant_id == tenant_id)


def create_lease(
    db: Session,
    *,
    room: Room,
    tenant: Tenant,
    start_date: date,
    end_date: date,
    rent_price: Decimal,
    deposit: Decimal = Decimal("0"),
    payment_cycle: str | None = None,
    payment_day: int = 1,
    sign_date: date | None = None,
    fixed_fees: list | None = None,
    contract_files: list | None = None,
    remark: str | None = None,
    force: bool = False,
    today_: date | None = None,
    deposit_due_date: date | None = None,
    lock: bool = True,
    electric_deposit: Decimal | None = None,
    electric_deposit_unset: bool = False,
    adults: int = 1,
    children: int = 0,
    initial_electric_reading: Decimal | None = None,
    operator_id: int | None = None,
) -> Lease:
    """建一份合同。校验失败抛 `AppError`（错误码见 core/errors.py）。

    `lock=False` 只在调用方已经持有行锁时用（当前没有这种调用方，保留是为了让
    「这把锁是本函数的职责」这件事在签名上可见，而不是靠调用方记得）。

    `deposit_due_date` 覆盖押金账单的应缴日。默认是租期首月（见 create_deposit_bill）；
    导入历史合同时要落在导入日，否则一份 2025 年签的合同一建出来就落入逾期统计。
    电费押金单同样用它。

    `electric_deposit` 不传 = 系统参数 `electric_deposit_default`；0 = 不收、不开单。
    `electric_deposit_unset=True` 记为 NULL（未设定）、不开电费押金单：Excel 导入的是
    上线前就已签好的老合同，电费押金按「补开」流程统一处理，不在导入时静默开 300。

    `initial_electric_reading`：入住电表读数（度），None = 不记。只页面新签用，导入不传。
    在行锁内判：起租日或之前已有电表读数 → 400 `initial_reading_not_needed`；
    没有才记成链上第一条读数（`utility_billing.record_baseline`），与合同同事务，任一步失败整体回滚。
    """
    check_terms(
        payment_cycle=payment_cycle, fixed_fees=fixed_fees, dates=(start_date, end_date, sign_date),
        rent_price=rent_price,
    )
    if start_date >= end_date:
        raise AppError(400, "合同结束日期必须晚于开始日期", LEASE_DATE_INVALID)
    if lock:
        room, tenant = lock_for_signing(db, room.id, tenant.id)
        if room is None:
            raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
        if tenant is None:
            raise AppError(404, "租客不存在", TENANT_NOT_FOUND)

    if not occupancy.is_rentable(room.status):
        raise AppError(400, "房间当前状态不可出租（在租/维修中/停用）", ROOM_NOT_RENTABLE)
    if tenant.is_blacklist and not force:
        raise AppError(400, "该租客在黑名单中，如确认出租请勾选“强制签约”", TENANT_BLACKLISTED)

    room_overlap, tenant_overlap = find_overlaps(db, room.id, tenant.id, start_date, end_date)
    if room_overlap is not None:
        raise AppError(400, _room_overlap_message(room_overlap), LEASE_OVERLAP)
    if tenant_overlap is not None:
        raise AppError(
            400,
            f"该租客已有生效中的合同（{tenant_overlap.lease_no}），同一时段不能重复签约",
            TENANT_LEASE_OVERLAP,
        )
    initial_reading = _check_initial_reading(db, room, initial_electric_reading, start_date)

    today_ = today_ or _today()
    lease = Lease(
        lease_no=next_no(db, "HT"),
        room_id=room.id,
        tenant_id=tenant.id,
        start_date=start_date,
        end_date=end_date,
        rent_price=q2(rent_price),
        deposit=deposit,
        electric_deposit=None if electric_deposit_unset else electric_deposit_amount(db, electric_deposit),
        adults=adults,
        children=children,
        payment_day=payment_day,
        sign_date=sign_date or today_,
        contract_files=contract_files or [],
        remark=remark,
        status=occupancy.initial_lease_status(start_date, end_date, today_),
    )
    db.add(lease)
    db.flush()
    if initial_reading is not None:
        utility_billing.record_baseline(db, room, lease, initial_reading, operator_id)
    # 房态由合同派生（ADR-0003），房态与押金账单都不在路由里各写一遍
    sync_rooms(db, [room.id])
    # 押金账单：让押金和租金一样有应收 / 实收记录，退租时按实收金额退（ADR-0005）
    # 电费押金单独一张（ADR-0010）：与房屋押金分开收款，退租时合并结算
    for line, remark in (
        (bill_kind.HOUSE_DEPOSIT_LINE, "签约押金"),
        (bill_kind.ELECTRIC_DEPOSIT_LINE, "签约电费押金"),
    ):
        deposit_bill = create_deposit_bill(db, lease, remark=remark, line=line)
        if deposit_bill is not None and deposit_due_date is not None:
            deposit_bill.due_date = deposit_due_date
    return lease


def _fmt_reading(value: Decimal) -> str:
    """读数展示：去掉多余的尾零（1180.00 → 1180，1180.50 → 1180.5）。"""
    return format(Decimal(value).normalize(), "f")


def _check_initial_reading(db: Session, room: Room, value: Decimal | None, start_date: date) -> Decimal | None:
    """入住电表读数：该记就返回量化后的值，不记返回 None；不该填（起租日或之前已有读数）抛 400。

    调用方已持有该房行锁；这里用加锁读看最新已提交的读数链（理由同 find_overlaps：
    普通读停在拿锁之前的快照，看不到并发抄表刚提交的读数）。
    """
    if value is None:
        return None
    value = q2(value)
    if value < 0 or value > limits.READING_MAX:
        raise AppError(422, f"入住电表读数应在 0 ~ {limits.READING_MAX} 之间", AMOUNT_INVALID)
    if not limits.date_in_range(meter_chain.baseline_slot(start_date)[0]):
        # 入住读数记在起租日前一天，起租日已是范围下限时它会越界
        raise AppError(
            422, f"起租日 {start_date} 太早，入住读数的日期（前一天）超出合理范围（{limits.DATE_RANGE_TEXT}）",
            DATE_OUT_OF_RANGE,
        )
    last = meter_chain.latest(db, room.id, "electric", lock=True, through=start_date)
    if last is not None:
        raise AppError(
            400,
            f"该房间已有电表读数 {_fmt_reading(last.reading)}（{last.reading_date}），入住读数沿用，无需填写",
            INITIAL_READING_NOT_NEEDED,
        )
    return value


def _room_overlap_message(other: Lease) -> str:
    if other.status == "terminated" and other.checkout_date is not None:
        return (
            f"该房间上一份合同（{other.lease_no}）{other.checkout_date} 才退租，"
            f"新合同起租日不能早于退租日（同日换租可以）"
        )
    return f"该房间在所选时间段已有合同（{other.lease_no}），请先退租或调整日期"


def electric_deposit_amount(db: Session, requested: Decimal | None) -> Decimal:
    """签约电费押金：没填取系统参数默认值（`electric_deposit_default`），填了按填的。"""
    if requested is None:
        return electric_deposit_default(db)
    return q2(requested)


# 备注追加的所有者在 utils/text.py（bill_service 也要用，放这里会循环导入）；
# 这里保留名字，供 leases.py 等现有调用方使用。
from ..utils.text import append_remark  # noqa: E402,F401


def create_renewal(
    db: Session,
    *,
    lease_id: int,
    end_date: date,
    rent_price: Decimal | None = None,
    deposit: Decimal | None = None,
    payment_cycle: str | None = None,
    payment_day: int | None = None,
    fixed_fees: list | None = None,
    remark: str | None = None,
    today_: date | None = None,
    electric_deposit: Decimal | None = None,
    adults: int | None = None,
    children: int | None = None,
    operator_id: int | None = None,
) -> tuple[Lease, Lease]:
    """续约：在原合同结束次日起接一份新合同。返回 `(原合同, 新合同)`。

    续约本质上也是签约，以前它在路由里自己插合同，只查「同房同客接续」，
    于是漏掉了签约的其余规则——与他人已签的预订重叠也能续成（双订双租）、
    连点两次能并发出两份接续合同、初始状态自己推（续到过去的日期也是 active）。
    现在与签约走同一组规则：同一把行锁、同一个重叠查询、同一个初始状态。

    锁顺序：先房后客（`lock_for_signing`，与签约一致），再锁原合同。原合同的状态与
    接续检查都在锁内重新读，并发重复续约的后到者会看到前者已建的接续合同。

    D1 / D8：合同一律月付、无固定费用，表里不再存这两项（迁移 0020）；入参里带了非月付
    或固定费用直接拒绝。

    到期未退、已出过超期占用单的原合同（U-03）：新合同起租日不在未来时原合同收口，
    其到期月之后已出的周期单、读数、水费记录改挂到新合同（`overstay.hand_over_overstay`），
    已收的钱跟着单据走，新合同出账按幂等跳过这些账期，同月不会两张租金单。

    事务约定与 `create_lease` 相同：不 commit、不 rollback。
    """
    check_terms(payment_cycle=payment_cycle, fixed_fees=fixed_fees, dates=(end_date,), rent_price=rent_price)
    lease = db.get(Lease, lease_id)
    if lease is None:
        raise AppError(404, "合同不存在", LEASE_NOT_FOUND)
    lock_for_signing(db, lease.room_id, lease.tenant_id)
    lease = lock_lease(db, lease_id)
    if lease.status == "pending":
        raise AppError(400, "待生效的合同不能续约", LEASE_PENDING_NO_RENEW)
    if lease.status not in OCCUPYING_LEASE_STATUSES:
        raise AppError(400, "已退租的合同不能续约", LEASE_TERMINATED_NO_RENEW)

    if lease.end_date >= limits.DATE_MAX:
        # 原合同结束日在范围上限（存量脏数据），+1 天会越界（U-24：9999-12-31 曾 500）
        raise AppError(422, f"原合同结束日期 {lease.end_date} 超出合理范围，不能续约", DATE_OUT_OF_RANGE)
    start_date = successor_start(lease.end_date)
    # 结束日必须晚于新合同起租日（= 原结束日次日），否则撞 ck_lease_end_after_start
    if end_date <= start_date:
        raise AppError(400, "续约结束日期必须晚于原合同结束日期的次日", RENEW_DATE_INVALID)

    successor = succession.successor_of(db, lease, lock=True)
    if successor is not None:
        raise AppError(400, f"该合同已续约（{successor.lease_no}），不能重复操作", RENEW_DUPLICATE)

    room_overlap, tenant_overlap = find_overlaps(
        db, lease.room_id, lease.tenant_id, start_date, end_date, exclude_ids=(lease.id,)
    )
    if room_overlap is not None:
        raise AppError(400, f"该房间在续约时段已有合同（{room_overlap.lease_no}），请调整续约结束日期", LEASE_OVERLAP)
    if tenant_overlap is not None:
        raise AppError(
            400,
            f"该租客在续约时段已有生效中的合同（{tenant_overlap.lease_no}），同一时段不能重复签约",
            TENANT_LEASE_OVERLAP,
        )

    today_ = today_ or _today()
    new_deposit = deposit if deposit is not None else lease.deposit
    # 不传沿用原合同；原合同为 NULL（上线前的老合同、未约定）时新合同也是 NULL，仍是补开候选
    if electric_deposit is not None:
        new_electric = q2(electric_deposit)
    else:
        new_electric = q2(lease.electric_deposit) if lease.electric_deposit is not None else None
    new_lease = Lease(
        lease_no=next_no(db, "HT"),
        room_id=lease.room_id,
        tenant_id=lease.tenant_id,
        start_date=start_date,
        end_date=end_date,
        rent_price=q2(rent_price) if rent_price is not None else lease.rent_price,
        deposit=new_deposit,
        electric_deposit=new_electric,
        adults=adults if adults is not None else (lease.adults or 1),
        children=children if children is not None else (lease.children or 0),
        payment_day=payment_day or lease.payment_day,
        sign_date=today_,
        remark=remark or f"由合同 {lease.lease_no} 续约",
        status=occupancy.initial_lease_status(start_date, end_date, today_),
    )
    if periods.is_overstaying(new_lease):
        later = next_occupant(db, new_lease, periods.period_range(today_.strftime("%Y-%m"))[1])
        if later:
            raise AppError(400, f"补续约将与同房合同 {later.lease_no} 的入住日期冲突，请先核对交接日期",
                           LEASE_OVERLAP)
    db.add(new_lease)
    db.flush()

    # 新合同已经开始（起租日不在未来）：原合同即刻收口并把房间交给新合同
    if start_date <= today_ and lease.status in ("active", "expiring", "expired"):
        lease.status = "terminated"
        lease.checkout_date = lease.end_date
        lease.remark = append_remark(lease.remark, f"已由 {new_lease.lease_no} 续约接续")
        hand_over_overstay(db, lease, new_lease, operator_id)
        payment_service.mark_renewal_cash(db, lease.id)

    # 押金沿接续链继承、不重复收取；续约上调押金时只就差额开一张押金单
    # （下调不自动退：退租时按实收押金结算，多收的押金在那时一并退还）
    # 电费押金同一规则（ADR-0010），各开各的差额单
    for line, label, old, new in (
        (bill_kind.HOUSE_DEPOSIT_LINE, "押金", lease.deposit, new_deposit),
        (bill_kind.ELECTRIC_DEPOSIT_LINE, "电费押金", lease.electric_deposit, new_electric),
    ):
        increase = q2(Decimal(new or 0) - Decimal(old or 0))
        if increase > 0:
            create_deposit_bill(
                db, new_lease, amount=increase, due_date=max(start_date, today_),
                remark=f"续约{label}差额：{q2(old or 0)}→{q2(new)}", line=line,
            )

    sync_rooms(db, [lease.room_id])
    return lease, new_lease


# ---------------------------------------------------------------- 补开电费押金
def electric_deposit_backfill_candidates(db: Session) -> list[Lease]:
    """该补开电费押金的老合同（ADR-0010）。

    - 仍占用房间：待生效 / 履行中 / 即将到期 / 到期待退租，且没办退租
    - 续约链只给最新那份：已有「仍占用的接续合同」的跳过（电费押金沿接续链继承，
      开在最新那份上，前驱的押金账单退租时会结转过来）
    - 只选**未约定**的老合同（`electric_deposit IS NULL`，迁移 0011 给存量合同留的空）。
      新签合同一律有数值，明确填 0 的也是约定过的，不补
    - 幂等：链上已有电费押金单（不论收没收、作废没作废）的跳过；执行后合同写入补开额，
      不再是 NULL——重复执行不重复开单
    """
    leases = (
        db.query(Lease)
        .filter(
            Lease.status.in_(OCCUPYING_LEASE_STATUSES),
            Lease.checkout_date.is_(None),
            Lease.electric_deposit.is_(None),
            ~succession.has_successor_clause(),
        )
        .order_by(Lease.id)
        .all()
    )
    if not leases:
        return []
    idx = deposit_settlement.index(db)
    return [l for l in leases if not idx.has_line(l, bill_kind.ELECTRIC_DEPOSIT_LINE)]


def backfill_electric_deposits(db: Session, *, dry_run: bool, today_: date | None = None) -> tuple[Decimal, list[Lease]]:
    """给老合同补开电费押金单：金额取系统参数 `electric_deposit_default`，应缴日 = 执行当天，
    账期 = 执行当月。返回 `(金额, 合同清单)`；dry_run 只列清单不开单。

    开单同时把合同上的约定金额（`electric_deposit`）记成补开额：续约按它判断差额，
    不记的话续约时会把补开过的电费押金当成「上调」再开一张。

    合同行加锁后再判一次候选，与签约 / 续约 / 并发补开互斥。**不提交。**
    """
    today_ = today_ or _today()
    amount = electric_deposit_default(db)
    if amount <= 0:
        return amount, []
    candidates = electric_deposit_backfill_candidates(db)
    if dry_run or not candidates:
        return amount, candidates
    ids = [l.id for l in candidates]
    lock_leases(db, ids)
    locked_ids = {l.id for l in electric_deposit_backfill_candidates(db)}
    done = []
    for lease in candidates:
        if lease.id not in locked_ids:
            continue
        lease.electric_deposit = amount
        create_deposit_bill(
            db, lease, amount=amount, due_date=today_, remark="补开电费押金",
            line=bill_kind.ELECTRIC_DEPOSIT_LINE, period=today_.strftime("%Y-%m"),
        )
        done.append(lease)
    db.flush()
    return amount, done


def cancel_pending(db: Session, lease: Lease) -> dict:
    """取消未生效（pending）的合同：签约的撤销。调用方已对合同加行锁，**不提交**。

    合同没生效，收的钱都不是收入：

    - 未收款的账单作废
    - 押金类账单（房屋押金与电费押金，ADR-0010）收多少退多少：应收改成已收、按已收结清，
      未收的部分不再追缴
    - 其余已收款的账单应收改成 0，已收全部作为多缴退回
    - 押金与多缴合计按 `deposit_settlement.refund_plan` 开一张押金退还单（账期记在取消当月：
      取消日一定早于起租日，退还单不会落在「退租账期之后」被自检当成残留）
    - 合同 terminated，退租日记在起租日前一天 = 从未入住（`occupancy.never_occupied_checkout`），
      记成起租日会被入住率、出账当成住了 1 天；房态随之重算

    返回 {"refund": 退还额, "overpaid": 其中多缴部分}。
    """
    if lease.status != "pending":
        raise AppError(400, "只有未生效的合同可以取消，已生效的请走退租结算", LEASE_NOT_PENDING)
    successor = succession.successor_of(db, lease, lock=True)
    if successor is not None:
        raise AppError(
            409,
            f"该合同有接续合同 {successor.lease_no}（{successor.start_date} 起），请先取消接续合同",
            LEASE_HAS_SUCCESSOR,
        )
    before_start = periods.month_add(lease.start_date.strftime("%Y-%m"), -1)
    water_fee.purge_after(db, lease.id, before_start)
    meter_chain.detach_after(db, lease.id, before_start)
    meter_chain.discard_unused_baseline(db, lease)
    today_ = _today()
    deposit_received = Decimal("0")
    overpaid = Decimal("0")
    bills = locks.for_update(
        db,
        db.query(Bill).filter(Bill.lease_id == lease.id, Bill.status != "voided").order_by(Bill.id),
        locks.BILL,
    ).all()
    for bill in bills:
        if bill_kind.is_refund(bill.type):
            continue
        received = q2(bill.amount_received)
        if received <= 0:
            kept = bill_state.cancel_remaining(db, bill)
            bill.remark = append_remark(bill.remark, "合同取消，保留收退款记录" if kept else "合同取消作废")
            continue
        old_total = q2(bill.amount_due)
        if bill.type == bill_kind.DEPOSIT_CODE:
            deposit_received = q2(deposit_received + received)
            target = received
        else:
            overpaid = q2(overpaid + received)
            target = Decimal("0")
        Charges.of(bill).adjust_total_to(target).apply_to(bill)
        bill_state.settle(bill)
        if q2(bill.amount_due) != old_total:
            bill.remark = append_remark(bill.remark, f"合同取消：应收{old_total}→{bill.amount_due}")

    refund, refund_charges, formula = deposit_settlement.refund_plan(
        deposit_received, Decimal("0"), Decimal("0"), overpaid
    )
    if refund > 0:
        deposit_settlement.open_refund_bills(
            db, lease, today_.strftime("%Y-%m"), refund_charges, today_, remark=f"合同取消退还：{formula}",
        )
    lease.status = "terminated"
    lease.checkout_date = occupancy.never_occupied_checkout(lease.start_date)
    lease.remark = append_remark(lease.remark, "合同取消（未生效）")
    sync_rooms(db, [lease.room_id])
    # 若先前因这份预订而暂停了同月到期单的重算，撤订后重新核对其余交接。
    first, _ = periods.period_range(lease.start_date.strftime("%Y-%m"))
    for previous in db.query(Lease).filter(
        Lease.room_id == lease.room_id, Lease.status == "expired",
        Lease.end_date >= first, Lease.end_date < lease.start_date,
    ):
        reprice_expiry_month(db, previous)
    return {"refund": refund if refund > 0 else Decimal("0"), "overpaid": overpaid}
