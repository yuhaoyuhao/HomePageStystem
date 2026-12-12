"""不变量自检：账务与房态的核心不变量，读时校验、只报告不修数。

ADR-0004 把合同状态改成了读时推进，本模块回答另一个问题：数据本身还对不对。
九条检查全部是聚合查询或只读遍历，不加锁、不改业务数据（除每日最多一条告警日志）。

检查的都是「多处写入点必须互相咬合」的地方，任何一处绕过单点入口直接改库，
这些等式就会先断：

1. 应收金额 = 费用行项目之和（ADR-0002：amount_due 只能由 Charges.apply_to 写）
2. 已收金额 = 该账单收付款流水之和（payment_service 的入账）
3. 已收不超过应收、作废单没有收款
   （金额非负不在这里查：`ck_bill_amount_due_nonneg` / `ck_bill_amount_received_nonneg`
   两个 CHECK 约束在数据库层已经挡住了，DB 拒绝的值这里根本查不到）
4. 房态 = 合同派生结果（ADR-0003：derive 是唯一答案，这里直接调它，不重推）
5. 每份合同：押金退款实收 ≤ 押金实收（房屋押金 + 电费押金）+ 退款单注明的多缴退还
6. 抄表或水费记录有金额但当月没有承载账单（漏收）
7. 已退租合同：退租账期之后没有完全没收到的周期单；押金够扣（开了退款单）时，
   结算时已存在的欠缴都已核销（含续约链前驱的欠缴，决定 A）
8. 计收入的流水都带入账时的收入分桶（到账月收入只认它，迁移 0019 起不再回算）
9. 同一房间同一账期的租金不能重复覆盖入住日期，同日交接除外

关于「规则由谁拥有」：检查器必须**独立复算**才有意义（自己判自己的卷子等于没判），
但复算的**输入**应当来自规则的所有者，而不是各处再抄一份。以前这里是 7 份独立推导，
于是和真实逻辑漂移出两处真实差异：

- 第 5 项按合同聚合时过滤掉了作废单，而 `deposit_settlement` 刻意把作废单算进来
  （退租会作废没收到的押金单，排除掉会凭空退钱）。这个差异曾逼得退租结算在写路径上
  加一个「把押金账单结转到接续合同」的补丁，注释写「自检的『退款 ≤ 押金实收』才对得上」
  ——检查器的口径反向塑形了生产代码。现在两边共用 DepositIndex 的同一套接续链口径。
- 第 6 项需区分「已承载水电」与「还能重算水电」：前者包含已结清账单；
  `utility_billing.utility_carrier_bill` 是写路径，只找未结清账单。把这两种口径混用会在收款后误报。

发现违规**不自动修**——自动修账目比账目错了更危险，这是留给人工介入的信号。
"""
import time as _time_module
from contextlib import contextmanager
from datetime import datetime, time
from decimal import Decimal
from threading import Lock

from sqlalchemy import Numeric, and_, cast, create_engine, exists, func, or_, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, aliased

from ..core.config import settings
from ..domain import bill_kind, enums, periods, overdue as overdue_rules
from ..domain.charges import AMOUNT_KEYS, Charges, q2
from ..domain.occupancy import MANUAL_STATUSES, derive
from ..models.models import Bill, Courtyard, Lease, MeterReading, OperationLog, PaymentRecord, Room, SysState, WaterCharge
from ..utils.timez import now, today
from . import bill_service, deposit_settlement, overdue
from .audit import log_op

ALERT_MODULE = "系统自检"
INTEGRITY_CACHE_VERSION_KEY = "invariants_cache_version"
# 第 6 项的条目里，对应合同该账期在出账时因金额超上限被跳过时追加的说明（T3u Q3）
OVER_LIMIT_SKIP_HINT = "该合同本账期因应收超过单张账单上限被出账跳过，请核对租金与读数"


def _check_bill_due(db, limit: int, offset: int = 0) -> tuple[int, list[str]]:
    """1) amount_due 必须等于明细行项目之和——求和在数据库里做，只把违规行带回。

    detail 是 JSON 列：整表拉回 Python 逐行反序列化再算，工作台每次加载都随账单量
    线性变慢（生产库几千张单就是几千次 JSON 解析）。SQL 端逐键 CAST 求和，只回违规行。
    每键经 to_detail 写入时已舍入到分，SQL 的 CAST(…,2) 与 Python 的 q2 口径一致。
    复刻 Charges.of 的兜底：detail 没有任何金额键的历史单用 amount_due 单行兜底，
    恒等于自身，不算违规。
    """
    detail_sum = None
    for key in AMOUNT_KEYS:
        part = func.coalesce(cast(func.json_extract(Bill.detail, f"$.{key}"), Numeric(12, 2)), 0)
        detail_sum = part if detail_sum is None else detail_sum + part
    has_key = func.json_contains_path(Bill.detail, "one", *[f"$.{k}" for k in AMOUNT_KEYS])
    criteria = and_(Bill.detail.isnot(None), Bill.amount_due != detail_sum, has_key)
    total = db.query(func.count(Bill.id)).filter(criteria).scalar() or 0
    samples = []
    if total and limit > 0:
        rows = db.query(Bill.bill_no, Bill.amount_due, detail_sum).filter(criteria).order_by(Bill.id).offset(offset).limit(limit).all()
        samples = [f"{r[0]} 应收 {q2(r[1])} ≠ 明细合计 {q2(r[2])}" for r in rows]
    return int(total), samples


def _check_received_sum(db, limit: int, offset: int = 0) -> tuple[int, list[str]]:
    """2) amount_received 必须等于该账单全部流水之和（in/out 两个方向都累加）。

    分组后直接在 HAVING 里筛违规：全量拉回 Python 判等，工作台首屏会随账单量线性变慢。
    """
    flow_sum = func.coalesce(func.sum(PaymentRecord.amount), 0)
    grouped = (
        db.query(Bill.id, Bill.bill_no, Bill.amount_received, flow_sum)
        .outerjoin(PaymentRecord, PaymentRecord.bill_id == Bill.id)
        .group_by(Bill.id)
        .having(Bill.amount_received != flow_sum)
    )
    total = db.query(func.count()).select_from(grouped.subquery()).scalar() or 0
    samples = []
    if total and limit > 0:
        samples = [f"账单 {r[1]} 账面已收/已退 {q2(r[2])} 元 ≠ 收退款流水合计 {q2(r[3])} 元" for r in grouped.order_by(Bill.id).offset(offset).limit(limit).all()]
    return int(total), samples


def _check_amount_bounds(db, limit: int, offset: int = 0) -> tuple[int, list[str]]:
    """3) 未退租合同的已收不超过应收；作废单不得有收款。

    **金额非负不在这里查**：models.py 的 `ck_bill_amount_due_nonneg` /
    `ck_bill_amount_received_nonneg` 两个 CHECK 约束已经在数据库层挡住了，DB 拒绝的
    值这里查不到。以前这一项还查一遍，是一条永远不可能报红的死规则。

    已退租合同（checkout_date 已定）豁免「已收 > 应收」：退租折算
    会把已收单的应收降到实收之下，多缴部分从押金退还单退给租客——这是正常业务，
    报出来只会让自检永久红灯。未退租合同仍严格检查：收款接口本身不允许超收，
    出现即说明有人绕过接口直接改了库。

    唯一例外是**记了多缴的单**（G2）：超期补续约降租时，部分收款单的应收落到新公平值，
    已收高出的部分记在该单 `detail.overpaid_out`（交人工退还或抵扣）。超出额不大于
    `overpaid_out` 的放行；人工退掉之后已收回到应收以内，自然不再触发。
    """
    overpaid_out = func.coalesce(
        cast(func.json_extract(Bill.detail, "$.overpaid_out"), Numeric(12, 2)), 0
    )
    rows = (
        db.query(Bill.id, Bill.bill_no, Bill.amount_due, Bill.amount_received, Bill.status)
        .join(Lease, Lease.id == Bill.lease_id)
        .filter(
            or_(
                and_(
                    Bill.amount_received > Bill.amount_due,
                    Lease.checkout_date.is_(None),
                    Bill.amount_received - Bill.amount_due > overpaid_out,
                ),
                and_(Bill.status == "voided", Bill.amount_received > 0),
            )
        )
        .order_by(Bill.id).all()
    )
    samples = [
        f"账单 {r[1]} 已作废，但仍有 {q2(r[3])} 元收退款"
        if r[4] == "voided" else f"账单 {r[1]} 已登记 {q2(r[3])} 元，超过应收 {q2(r[2])} 元"
        for r in rows[offset:offset + limit]
    ]
    return len(rows), samples


def _check_overlapping_rent(db, limit: int, offset: int = 0) -> tuple[int, list[str]]:
    """从实际租金单独立查重。已退租按退租日截止，同日交接允许双方计一天。"""
    b, other = aliased(Bill), aliased(Lease)
    # 同房同月只有一张租金单时不可能有重叠。先用覆盖索引缩小范围，再核对金额、状态和日期。
    multiple = (
        db.query(Bill.room_id, Bill.period)
        .filter(Bill.type == "rent")
        .group_by(Bill.room_id, Bill.period)
        .having(func.count() > 1)
        .subquery()
    )
    pairs = (
        db.query(Bill, Lease, b).select_from(Bill)
        .join(multiple, and_(multiple.c.room_id == Bill.room_id, multiple.c.period == Bill.period))
        .join(Lease, Bill.lease_id == Lease.id)
        .join(b, and_(b.room_id == Bill.room_id, b.period == Bill.period, b.id != Bill.id))
        .join(other, b.lease_id == other.id)
        .filter(
            Bill.type == "rent", b.type == "rent", Bill.status != "voided", b.status != "voided",
            Bill.amount_due > 0, b.amount_due > 0,
            Lease.start_date < other.start_date,
            func.date_format(other.start_date, "%Y-%m") <= Bill.period,
            or_(other.checkout_date.is_(None), and_(
                other.checkout_date >= other.start_date,
                func.date_format(other.checkout_date, "%Y-%m") >= Bill.period,
            )),
            or_(
                and_(Lease.checkout_date.isnot(None), Lease.checkout_date > other.start_date,
                     func.date_format(Lease.checkout_date, "%Y-%m") >= Bill.period),
                and_(Lease.checkout_date.is_(None), or_(
                    Lease.status == "expired", and_(Lease.end_date >= other.start_date,
                                                   func.date_format(Lease.end_date, "%Y-%m") >= Bill.period),
                )),
            ),
        ).order_by(Bill.id, b.id)
    )
    count, samples = 0, []
    for left, lease, right in pairs.yield_per(100):
        rent = Charges.of(left).get("rent")
        if rent <= 0 or Charges.of(right).get("rent") <= 0:
            continue
        # 到期前已出过的折算单可能只收到原到期日，未把剩余日期计入。
        if periods.is_overstaying(lease) and lease.end_date.strftime("%Y-%m") == left.period:
            if rent <= periods.month_rent(lease, left.period)[0]:
                continue
        if count >= offset and len(samples) < limit:
            samples.append(f"{left.period} 同房账单 {left.bill_no} 与 {right.bill_no} 的计租日期重叠")
        count += 1
    return count, samples


def _check_room_status(db, limit: int, offset: int = 0) -> tuple[int, list[str]]:
    """4) 房态必须等于 occupancy.derive 的派生结果（人工态：维修中/停用 跳过）。"""
    by_room: dict[int, list[str]] = {}
    for room_id, status in db.query(Lease.room_id, Lease.status).all():
        by_room.setdefault(room_id, []).append(status)

    violations, samples = 0, []
    for room_id, room_no, status, courtyard in (
        db.query(Room.id, Room.room_no, Room.status, Courtyard.name)
        .outerjoin(Courtyard, Courtyard.id == Room.courtyard_id).order_by(Room.id).all()
    ):
        if status in MANUAL_STATUSES:
            continue
        wanted = derive(by_room.get(room_id, []))
        if status == wanted:
            continue
        violations += 1
        if offset < violations <= offset + limit:
            samples.append(f"{courtyard or '未命名院落'} · 房间 {room_no} 当前为「{enums.label(enums.ROOM_STATUS, status)}」，合同记录对应「{enums.label(enums.ROOM_STATUS, wanted)}」")
    return violations, samples


def _check_deposit_refund(db, limit: int, offset: int = 0) -> tuple[int, list[str]]:
    """5) 每份合同：押金退款实收不得超过「押金实收 + 退款单注明的多缴退还」。

    结算公式是「押金 - 欠缴 - 赔偿 + 多缴」：多缴（租金等多收的钱）随押金退还单
    一起退给租客，它不是押金却记在同一张单上——只比押金会把正常结算报成押金透支。
    多缴额由结算写进退款单 detail 的 overpaid meta，这里按合同取出来当上限。

    **押金那一侧用 `deposit_settlement` 的口径，不在这里重推。** 以前这一项自己写了一份
    聚合 SQL，过滤掉作废单；而生产口径刻意把作废单算进来（退租会作废没收到的押金单，
    排除掉会误判「这份合同没有押金账单」而凭空退钱）。两份口径不一致，于是退租结算不得
    不在写路径上加一个「把押金账单结转到接续合同」的补丁来对齐检查器——本末倒置。

    独立的部分是「退款实收 ≤ 上限」这个比较，以及退款侧的聚合；押金侧读所有者的定义。
    """
    refund_rows = (
        db.query(Lease, func.sum(Bill.amount_received))
        .join(Bill, Bill.lease_id == Lease.id)
        .filter(Bill.type.in_(bill_kind.REFUND_CODES), Bill.status != "voided")
        .group_by(Lease.id)
        .order_by(Lease.id).all()
    )
    if not refund_rows:
        return 0, []
    overpaid_by_lease: dict[int, Decimal] = {}
    for lease_id, detail in db.query(Bill.lease_id, Bill.detail).filter(
        Bill.type.in_(bill_kind.REFUND_CODES), Bill.status != "voided"
    ):
        over = deposit_settlement.overpaid(detail)
        if over:
            overpaid_by_lease[lease_id] = overpaid_by_lease.get(lease_id, Decimal("0")) + over

    # 只有开过退还单的合同需要比较，仍由押金索引取完整接续链。
    dep_index = deposit_settlement.index(db, [lease for lease, _ in refund_rows])

    bad = []
    for lease, refunded in refund_rows:
        held = dep_index.held(lease)
        over = overpaid_by_lease.get(lease.id, q2(0))
        ceiling = q2(held + over)
        if q2(refunded) > ceiling:
            bad.append((lease.lease_no, q2(refunded), held, over))
    return len(bad), [
        f"合同 {lease_no} 退款实收 {refunded} 超过押金实收 {held} + 多缴 {over}"
        for lease_no, refunded, held, over in bad[offset:offset + limit]
    ]


def _check_meter_without_bill(db, limit: int, offset: int = 0) -> tuple[int, list[str]]:
    """6) 抄表有金额但当月没有任何承载账单——水电已经用了，账单却没生成（漏收）。

    存在性判断做成 correlated EXISTS 收进同一条 SQL：原来每组一查（N+1），
    抄表组多的库会把工作台首屏拖慢。

    自检查「是否已有有效承载单」，包含已结清账单、排除已作废账单。
    写路径 `utility_billing.utility_carrier_bill` 查的是「能否重算」，只接纳未结清单，两者不能混用。
    承载单 = 月付合同的租金单（含退租结算单），类型清单是 `bill_kind.UTILITY_CARRIER_CODES`。
    读数按归属合同匹配（`meter_chain`）；空置期读数没有归属合同，不进账单，也不算漏收。
    水费按人计（ADR-0010）的水费记录同样要有承载单，按 (房, 账期) 与读数合并报一条。
    补办退租（退租日早于已录的后续账期水费/读数）由退租结算清理：那些账期的水费记录删除、
    读数解除归属（D6），所以这里不为它开例外——还报红就是真漏收或清理失败。
    出账因应收超过单张账单上限跳过（U-11）的合同同样会在这里报红；那是同一件事，条目里追加
    `OVER_LIMIT_SKIP_HINT`（跳过记录取自出账日志，`bill_service.over_limit_skips`），计数与
    ok 判定不变（T3u Q3）。
    """
    def carried(room_col, lease_col, month_col):
        return (
            db.query(Bill.id)
            .filter(
                Bill.room_id == room_col,
                # 读数/水费只进它归属合同的承载单（meter_chain）：月中换租时同月两段各归各的
                Bill.lease_id == lease_col,
                Bill.period == month_col,
                Bill.type.in_(bill_kind.UTILITY_CARRIER_CODES),
                Bill.status != "voided",
            )
            .exists()
        )

    meter_rows = (
        db.query(
            MeterReading.room_id,
            MeterReading.billing_month,
            func.coalesce(func.sum(MeterReading.amount), 0),
            Room.room_no,
            Courtyard.name,
            MeterReading.lease_id,
        )
        .join(Room, Room.id == MeterReading.room_id)
        .outerjoin(Courtyard, Courtyard.id == Room.courtyard_id)
        # 空置期的读数（lease_id 为空）不进任何账单，不算漏收
        .filter(
            MeterReading.amount > 0,
            MeterReading.lease_id.isnot(None),
            ~carried(MeterReading.room_id, MeterReading.lease_id, MeterReading.billing_month),
        )
        .group_by(MeterReading.room_id, MeterReading.billing_month, Room.room_no, Courtyard.name, MeterReading.lease_id)
        .all()
    )
    # 水费按人计（ADR-0010）：水费记录与读数同一要求——有金额就必须有承载账单。
    # 独立复算：按记录自己的 (房, 合同, 账期) 找承载单，不调 water_fee 的写路径
    water_rows = (
        db.query(
            WaterCharge.room_id,
            WaterCharge.billing_month,
            func.coalesce(func.sum(WaterCharge.amount), 0),
            Room.room_no,
            Courtyard.name,
            WaterCharge.lease_id,
        )
        .join(Room, Room.id == WaterCharge.room_id)
        .outerjoin(Courtyard, Courtyard.id == Room.courtyard_id)
        .filter(
            WaterCharge.amount > 0,
            ~carried(WaterCharge.room_id, WaterCharge.lease_id, WaterCharge.billing_month),
        )
        .group_by(WaterCharge.room_id, WaterCharge.billing_month, Room.room_no, Courtyard.name, WaterCharge.lease_id)
        .all()
    )
    groups: dict[tuple, dict] = {}
    for source, rows in (("抄表水电", meter_rows), ("水费", water_rows)):
        for room_id, month, amount, room_no, courtyard, lease_id in rows:
            g = groups.setdefault(
                (month, room_id), {"room_no": room_no, "courtyard": courtyard, "parts": {}, "leases": set()}
            )
            # 同房同月两段都漏（极少）按来源合并成一个金额，条目与计数仍按 (房, 账期)
            g["parts"][source] = q2(g["parts"].get(source, Decimal("0")) + q2(amount))
            g["leases"].add(lease_id)
    ordered = sorted(groups.items(), key=lambda kv: kv[0])
    page = ordered[offset:offset + limit]
    # 出账因应收超过单张账单上限跳过的合同（T3u Q3）：漏单的根子在那里，说明里点明是同一件事。
    # 只补说明，不改变计数与 ok 判定——没出账就是没出账
    skipped = bill_service.over_limit_skips(db, [month for (month, _room_id), _g in page]) if page else set()
    samples = []
    for (month, _room_id), g in page:
        parts = "、".join(f"{source} {amount} 元" for source, amount in g["parts"].items())
        text_ = f"{g['courtyard'] or '未命名院落'} · 房间 {g['room_no']} · 账期 {month}：{parts}，未找到有效的月付综合账单"
        if any((lease_id, month) in skipped for lease_id in g["leases"]):
            text_ += f"；{OVER_LIMIT_SKIP_HINT}"
        samples.append(text_)
    return len(ordered), samples


def _check_terminated_with_unpaid(db, limit: int, offset: int = 0) -> tuple[int, list[str]]:
    """7) 已退租合同不该留着「本该处理却没处理」的未收账单。两种：

    a. 退租账期之后还有完全没收到的**出账周期单**——退租时该作废的没作废，会被当欠款追缴。
       只抓「一分没收」：预收了一部分又退租的单会保留（退租不自动退预收款，只提示人工
       处理），账本身是对的。退租后补开的赔偿/其他等手工单是真实债务、照常追缴，不在此列
       （与 `overdue.not_chased_clause` 严格互补，共用 `after_checkout_clause`）。
    b. 押金够扣（结算开出了押金退还单）却仍未结清的欠缴——押金扣了、账单没核销。
       「欠缴」的范围取所有者 `deposit_settlement.arrears_clause`（与结算核销同一份；D3 起含
       退租前手工开的赔偿/其他等单，不论账期）；
       只看退款单开出**之前**就存在的单（id 更小），退租后补开的单不算。
       押金不够扣（没开退款单）时剩下的欠缴是租客真欠的，照常追缴，不报。
    """
    rows = (
        db.query(Lease.lease_no, Lease.checkout_date, Bill.bill_no, Bill.period)
        .join(Bill, Bill.lease_id == Lease.id)
        .filter(
            Lease.status == "terminated",
            Lease.checkout_date.isnot(None),
            Bill.status.in_(overdue_rules.UNSETTLED),
            Bill.amount_received <= 0,
            Bill.period.isnot(None),
            # 「账期在退租账期之后」与 overdue.not_chased_clause 严格互补，共用同一份定义
            *overdue.after_checkout_clause(),
        )
        .order_by(Bill.id).all()
    )
    samples = [f"合同 {r[0]}（退租 {str(r[1])[:10]}）账期 {r[3]} 的 {r[2]} 仍未收" for r in rows]

    refund_bill = aliased(Bill)
    settled_by_deposit = exists().where(
        refund_bill.lease_id == Lease.id,
        refund_bill.type.in_(bill_kind.REFUND_CODES),
        refund_bill.status != "voided",
        refund_bill.id > Bill.id,
    )
    reopened_after_settlement = (
        db.query(func.coalesce(func.sum(PaymentRecord.amount), 0))
        .filter(
            PaymentRecord.bill_id == Bill.id,
            PaymentRecord.direction == "out",
            PaymentRecord.refund_effect == "restore_due",
            PaymentRecord.settlement_lease_id == Lease.id,
        )
        .correlate(Bill, Lease)
        .scalar_subquery()
    )
    settlement_remaining = Bill.amount_due - Bill.amount_received + reopened_after_settlement
    leftover = (
        db.query(Lease.lease_no, Lease.checkout_date, Bill.bill_no, Bill.period, settlement_remaining)
        .join(Bill, Bill.lease_id == Lease.id)
        .filter(
            Lease.status == "terminated",
            Lease.checkout_date.isnot(None),
            *deposit_settlement.arrears_clause(func.substr(Lease.checkout_date, 1, 7)),
            settled_by_deposit,
            settlement_remaining > 0,
        )
        .order_by(Bill.id).all()
    )
    samples += [
        f"合同 {r[0]}（退租 {str(r[1])[:10]}）押金已结算退还，但 {r[2]}（账期 {r[3] or '—'}）仍有 {q2(r[4])} 元未核销"
        for r in leftover
    ]
    # 续约链前驱的欠缴同样从押金扣（决定 A）：接续合同退租开了退款单，前驱在那之前已有的未结清
    # 应付单也必须已核销。范围（前驱链、各自的欠缴上限账期）取所有者 deposit_settlement
    chain_left = _chain_leftover(db)
    samples += [
        f"合同 {lease_no}（退租 {str(checkout)[:10]}）押金已结算退还，但续约前驱 {prev_no} 的 {bill_no}"
        f"（账期 {period or '—'}）仍有 {q2(amount)} 元未核销"
        for lease_no, checkout, prev_no, bill_no, period, amount in chain_left
    ]
    total = len(rows) + len(leftover) + len(chain_left)
    return total, samples[offset:offset + limit]


def _chain_leftover(db) -> list[tuple]:
    """第 7 项 b 的续约链部分：已退租且开了退款单的合同，其接续链前驱在退款单之前就有的欠缴仍未结清。"""
    refunded = (
        db.query(Lease, func.max(Bill.id))
        .join(Bill, Bill.lease_id == Lease.id)
        .filter(
            Lease.status == "terminated",
            Lease.checkout_date.isnot(None),
            Bill.type.in_(bill_kind.REFUND_CODES),
            Bill.status != "voided",
        )
        .group_by(Lease.id)
        .all()
    )
    if not refunded:
        return []
    idx = deposit_settlement.index(db)
    targets: list[tuple[int, str, object, int, str, int, str]] = []
    for lease, refund_id in refunded:
        for prev in idx.predecessors(lease.id):
            targets.append((
                lease.id,
                lease.lease_no,
                lease.checkout_date,
                refund_id,
                prev.lease_no,
                prev.id,
                deposit_settlement.arrears_period(prev),
            ))
    if not targets:
        return []

    # The old loop issued one Bill query per predecessor. Build one OR query for all
    # predecessor/refund pairs, then group in memory. The predicates remain owned by
    # deposit_settlement.arrears_clause, so batching does not redefine the business rule.
    limits_by_predecessor = {target[5]: target[6] for target in targets}
    conditions = [and_(Bill.lease_id == predecessor_id, *deposit_settlement.arrears_clause(period))
                  for predecessor_id, period in limits_by_predecessor.items()]
    bills = db.query(Bill).filter(or_(*conditions)).order_by(Bill.lease_id, Bill.id).all()
    by_predecessor: dict[int, list[Bill]] = {}
    for bill in bills:
        by_predecessor.setdefault(bill.lease_id, []).append(bill)

    bill_ids = [bill.id for bill in bills]
    settlement_lease_ids = {target[0] for target in targets}
    reopened = {}
    if bill_ids:
        reopened = {
            (bill_id, lease_id): Decimal(amount or 0)
            for bill_id, lease_id, amount in (
                db.query(
                    PaymentRecord.bill_id,
                    PaymentRecord.settlement_lease_id,
                    func.sum(PaymentRecord.amount),
                )
                .filter(
                    PaymentRecord.bill_id.in_(bill_ids),
                    PaymentRecord.settlement_lease_id.in_(settlement_lease_ids),
                    PaymentRecord.direction == "out",
                    PaymentRecord.refund_effect == "restore_due",
                )
                .group_by(PaymentRecord.bill_id, PaymentRecord.settlement_lease_id)
                .all()
            )
        }

    out = []
    for settlement_lease_id, lease_no, checkout, refund_id, prev_no, predecessor_id, _up_to_period in targets:
        for bill in by_predecessor.get(predecessor_id, []):
            if bill.id >= refund_id:
                continue
            remaining = Decimal(bill.amount_due) - Decimal(bill.amount_received)
            remaining += reopened.get((bill.id, settlement_lease_id), Decimal("0"))
            if remaining <= 0:
                continue
            out.append((lease_no, checkout, prev_no, bill.bill_no, bill.period, remaining))
    return out


def _check_income_allocation(db, limit: int, offset: int = 0) -> tuple[int, list[str]]:
    """8) 计收入的流水都带入账时写下的收入分桶（`income_allocation`）。

    到账月收入只认这份分桶（`income.income_payments`）；缺分桶的流水会按账单当前构成
    临时折算，后来改单就把过去月份的分类悄悄改了。哪些流水算收入取所有者 `income` 的条件。
    """
    from .income import income_record_clause

    criteria = and_(PaymentRecord.income_allocation.is_(None), income_record_clause())
    base = db.query(PaymentRecord).join(Bill, PaymentRecord.bill_id == Bill.id).filter(criteria)
    total = base.with_entities(func.count(PaymentRecord.id)).scalar() or 0
    samples = []
    if total and limit > 0:
        rows = (
            base.with_entities(Bill.bill_no, PaymentRecord.voucher_no, PaymentRecord.amount)
            .order_by(PaymentRecord.id).offset(offset).limit(limit).all()
        )
        samples = [f"账单 {r[0]} 流水 {r[1]}（{q2(r[2])} 元）没有收入分桶" for r in rows]
    return int(total), samples


# 顺序即返回顺序；key 稳定不变，前端与告警按它识别
CHECK_FUNCTIONS = (
    ("bill_due", "应收金额 = 费用行项目之和", _check_bill_due),
    ("received_sum", "已收金额 = 收付款流水之和", _check_received_sum),
    ("amount_bounds", "金额非负且未退租合同已收不超应收", _check_amount_bounds),
    ("room_status", "房态与合同派生一致", _check_room_status),
    ("deposit_refund", "押金退款不超过押金实收", _check_deposit_refund),
    ("meter_without_bill", "抄表水电与水费都有承载账单", _check_meter_without_bill),
    ("terminated_unpaid", "已退租合同无残留未收账单", _check_terminated_with_unpaid),
    ("income_allocation", "计收入的流水都有收入分桶", _check_income_allocation),
    ("overlapping_rent", "同房租金不重复计收", _check_overlapping_rent),
)


CHECK_GUIDANCE = {
    "overlapping_rent": ("同房租金重复计收", "请核对两份合同的实际交接日和租金明细，处理前暂停收款。"),
    "bill_due": ("账单应收金额与费用明细不一致", "按账单编号核对费用明细及调整记录，确认原因前不要继续核销这张账单。"),
    "received_sum": ("账面收退款金额与流水不一致", "核对该账单的收款、退款流水与账面金额，不要直接修改实收金额。"),
    "amount_bounds": ("账单超收或作废后仍有收退款", "核对是否重复登记收退款、是否误作废已有流水的账单，由管理员确认处理。"),
    "room_status": ("房间状态与合同记录不一致", "查看该房间的合同及起止日期，核对实际入住、续约和退租情况。"),
    "deposit_refund": ("合同退款超过实收押金与多缴余额", "核对这份合同的押金收取、退款和多缴记录，确认前暂停该合同的退款。"),
    "meter_without_bill": ("抄表或水费已有金额，但未找到对应账单", "核对列出的院落、房间和账期是否已出账；若刚完成抄表或录水费尚未出账，请先确认月度账单生成流程。"),
    "terminated_unpaid": ("退租后仍有本该处理的未收账单", "未来账期的周期单核对是否应作废；押金已退仍未核销的欠缴核对退租结算是否漏记押金抵扣。不要重复出账或直接修改账面金额。"),
    "income_allocation": ("收入流水缺少入账时的分类", "核对这些流水是否绕过收款入口直接写库；到账月收入会按账单当前构成临时折算，不要直接补写分类，先确认来源。"),
}


_summary_cache: dict[tuple[object, int], tuple[str, float, dict]] = {}
_summary_locks: dict[tuple[object, int], Lock] = {}
_snapshot_engines: dict[object, Engine] = {}


@contextmanager
def _consistent_snapshot(db):
    """Run read-only checks in a private REPEATABLE READ transaction.

    Production write sessions stay READ COMMITTED. A separate connection gives all
    checks one database snapshot, so a checkout committing halfway through a
    multi-query self-check cannot produce a mixed-era false positive.
    """
    bind = db.get_bind()
    # Tests and callers that already provide a bound Connection keep their
    # existing seam. Production sessions are Engine-bound, and must use a
    # separate one-connection pool so DB_POOL_SIZE=1 cannot self-deadlock while
    # the request's primary Session still holds its connection.
    if isinstance(bind, Connection) or not isinstance(bind, Engine):
        yield db
        return
    if bind.url.get_backend_name() == "sqlite":
        # SQLite test doubles do not provide the MySQL snapshot semantics this
        # adapter is intended to verify; keep their injected Session intact.
        yield db
        return
    snapshot_engine = _snapshot_engines.get(bind.url)
    if snapshot_engine is None:
        snapshot_engine = create_engine(
            bind.url,
            pool_size=1,
            max_overflow=0,
            pool_pre_ping=True,
        )
        _snapshot_engines[bind.url] = snapshot_engine
    connection = snapshot_engine.connect().execution_options(isolation_level="REPEATABLE READ")
    snapshot = Session(bind=connection, autoflush=False, expire_on_commit=False)
    try:
        yield snapshot
    finally:
        snapshot.rollback()
        snapshot.close()
        connection.close()


def _cache_version(db) -> str:
    row = db.query(SysState.value).filter(SysState.key == INTEGRITY_CACHE_VERSION_KEY).scalar()
    return str(row or "0")


def cached_summary(db, sample_limit: int = 3) -> dict:
    """工作台用的全量自检：INTEGRITY_CACHE_SECONDS 秒内复用上一次结果（B-20）。

    按库名分开缓存（多库测试互不串）；每个 worker 进程各一份，过期最多晚一个周期发现问题。
    管理员在系统设置里「重新检查」走 run_checks 并调 forget_summary，下次打开工作台即是新结果。
    """
    ttl = settings.INTEGRITY_CACHE_SECONDS
    if ttl <= 0:
        return run_checks(db, sample_limit=sample_limit)
    key = (db.get_bind().url, sample_limit)

    def current():
        version = _cache_version(db)
        hit = _summary_cache.get(key)
        if hit is not None and hit[0] == version and hit[1] > _time_module.monotonic():
            return version, hit[2]
        return version, None

    _, result = current()
    if result is not None:
        return result

    # 同一进程并发打开工作台时，只让首个请求做全量自检。等锁期间可能有管理员强制刷新，
    # 进锁后再核对一次共享版本。禁用缓存、管理员主动检查均不走这把锁。
    with _summary_locks.setdefault(key, Lock()):
        version, result = current()
        if result is None:
            result = run_checks(db, sample_limit=sample_limit)
            _summary_cache[key] = (version, _time_module.monotonic() + ttl, result)
        return result


def forget_summary(db) -> None:
    database = db.get_bind().url
    for key in [k for k in _summary_cache if k[0] == database]:
        _summary_cache.pop(key, None)

    # SysState is shared by all workers. Changing this version invalidates each
    # worker's local cache on its next dashboard request without another service.
    version = str(_time_module.time_ns())
    bind = db.get_bind()
    if getattr(getattr(bind, "dialect", None), "name", None) == "mysql":
        db.execute(text(
            "INSERT INTO sys_state (`key`, `value`) VALUES (:key, :value) "
            "ON DUPLICATE KEY UPDATE `value` = VALUES(`value`)"
        ), {"key": INTEGRITY_CACHE_VERSION_KEY, "value": version})
    else:
        row = db.get(SysState, INTEGRITY_CACHE_VERSION_KEY)
        if row is None:
            db.add(SysState(key=INTEGRITY_CACHE_VERSION_KEY, value=version))
        else:
            row.value = version
    db.commit()


def _run_checks(db, sample_limit: int = 5, sample_offset: int = 0, check_key: str | None = None) -> dict:
    """跑全部或指定检查，提供问题位置、数量及处理建议；样本可按类别分页。

    sample_limit=0 时只返回计数。分页不改变异常总数和校验结论。
    """
    if check_key is not None and check_key not in CHECK_GUIDANCE:
        raise ValueError("未知自检项")
    checks = []
    for key, label, fn in CHECK_FUNCTIONS:
        if check_key is not None and key != check_key:
            continue
        count, samples = fn(db, sample_limit, sample_offset)
        title, advice = CHECK_GUIDANCE[key]
        checks.append({
            "key": key, "label": label, "title": title, "advice": advice,
            "ok": count == 0, "violations": count, "samples": samples,
            "has_more": sample_offset + len(samples) < count,
        })
    return {"ok": all(c["ok"] for c in checks), "checks": checks, "checked_at": str(now())}


def run_checks(db, sample_limit: int = 5, sample_offset: int = 0, check_key: str | None = None) -> dict:
    """Run all checks against one consistent snapshot without mutating business data."""
    with _consistent_snapshot(db) as snapshot:
        return _run_checks(snapshot, sample_limit=sample_limit, sample_offset=sample_offset, check_key=check_key)


def alert_once(db, user_id: int, result: dict, ip: str | None = None) -> bool:
    """发现违规时写一条操作日志；当天已有告警就不再写。

    自检可能被反复调用（工作台、管理员手动刷新），不设防的话日志会被同一条违规刷屏。
    """
    day_start = datetime.combine(today(), time.min)
    already = (
        db.query(OperationLog.id)
        .filter(OperationLog.module == ALERT_MODULE, OperationLog.created_at >= day_start)
        .first()
    )
    if already is not None:
        return False
    broken = {c["label"]: c["violations"] for c in result["checks"] if not c["ok"]}
    log_op(db, user_id, ALERT_MODULE, "发现数据不一致", broken, ip=ip)
    db.commit()
    return True
