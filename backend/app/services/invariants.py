"""不变量自检：账务与房态的核心不变量，读时校验、只报告不修数。

ADR-0004 把合同状态改成了读时推进，本模块回答另一个问题：数据本身还对不对。
五条检查全部是聚合查询或只读遍历，不加锁、不改业务数据（除每日最多一条告警日志）。

检查的都是「多处写入点必须互相咬合」的地方，任何一处绕过单点入口直接改库，
这些等式就会先断：

1. 应收金额 = 费用行项目之和（ADR-0002：amount_due 只能由 Charges.apply_to 写）
2. 已收金额 = 该账单收付款流水之和（register_payment 的两处入账）
3. 金额非负、已收不超过应收、作废单没有收款
4. 房态 = 合同派生结果（ADR-0003：derive 是唯一答案）
5. 每份合同：押金退款实收 ≤ 押金实收（押金是负债，退多了就是账错了）

发现违规**不自动修**——自动修账目比账目错了更危险，这是留给人工介入的信号。
"""
from datetime import datetime, time

from sqlalchemy import and_, case, func, or_

from ..domain import bill_kind
from ..domain.charges import Charges, q2
from ..domain.occupancy import MANUAL_STATUSES, derive
from ..models.models import Bill, Lease, MeterReading, OperationLog, PaymentRecord, Room
from ..utils.timez import now, today
from .audit import log_op

ALERT_MODULE = "系统自检"


def _check_bill_due(db, limit: int) -> tuple[int, list[str]]:
    """1) amount_due 必须等于明细行项目之和。"""
    rows = db.query(Bill.id, Bill.bill_no, Bill.type, Bill.detail, Bill.amount_due).filter(Bill.detail.isnot(None)).all()
    violations, samples = 0, []
    for b in rows:
        # 没有明细行的历史账单会兜底成单行，total() 恒等于 amount_due，不构成违规
        if Charges.of(b).total() == q2(b.amount_due):
            continue
        violations += 1
        if len(samples) < limit:
            samples.append(f"{b.bill_no} 应收 {q2(b.amount_due)} ≠ 明细合计 {Charges.of(b).total()}")
    return violations, samples


def _check_received_sum(db, limit: int) -> tuple[int, list[str]]:
    """2) amount_received 必须等于该账单全部流水之和（in/out 两个方向都累加）。"""
    flow_sum = func.coalesce(func.sum(PaymentRecord.amount), 0)
    rows = (
        db.query(Bill.id, Bill.bill_no, Bill.amount_received, flow_sum)
        .outerjoin(PaymentRecord, PaymentRecord.bill_id == Bill.id)
        .group_by(Bill.id, Bill.bill_no, Bill.amount_received)
        .all()
    )
    bad = [r for r in rows if q2(r[2]) != q2(r[3])]
    return len(bad), [f"{r[1]} 已收 {q2(r[2])} ≠ 流水合计 {q2(r[3])}" for r in bad[:limit]]


def _check_amount_bounds(db, limit: int) -> tuple[int, list[str]]:
    """3) 金额非负、已收不超过应收、作废单不得有收款。"""
    rows = (
        db.query(Bill.id, Bill.bill_no, Bill.amount_due, Bill.amount_received, Bill.status)
        .filter(
            or_(
                Bill.amount_due < 0,
                Bill.amount_received < 0,
                Bill.amount_received > Bill.amount_due,
                and_(Bill.status == "voided", Bill.amount_received > 0),
            )
        )
        .all()
    )
    samples = [f"{r[1]} 应收 {r[2]} / 已收 {r[3]}（{r[4]}）" for r in rows[:limit]]
    return len(rows), samples


def _check_room_status(db, limit: int) -> tuple[int, list[str]]:
    """4) 房态必须等于 occupancy.derive 的派生结果（人工态：维修中/停用 跳过）。"""
    by_room: dict[int, list[str]] = {}
    for room_id, status in db.query(Lease.room_id, Lease.status).all():
        by_room.setdefault(room_id, []).append(status)

    violations, samples = 0, []
    for room_id, room_no, status in db.query(Room.id, Room.room_no, Room.status).all():
        if status in MANUAL_STATUSES:
            continue
        wanted = derive(by_room.get(room_id, []))
        if status == wanted:
            continue
        violations += 1
        if len(samples) < limit:
            samples.append(f"房间 {room_no} 房态 {status} ≠ 合同派生 {wanted}")
    return violations, samples


def _check_deposit_refund(db, limit: int) -> tuple[int, list[str]]:
    """5) 每份合同：押金退款实收不得超过押金实收。"""
    deposit_sum = func.coalesce(func.sum(case((Bill.type == "deposit", Bill.amount_received), else_=0)), 0)
    refund_sum = func.coalesce(func.sum(case((Bill.type.in_(bill_kind.REFUND_CODES), Bill.amount_received), else_=0)), 0)
    rows = (
        db.query(Lease.lease_no, deposit_sum, refund_sum)
        .join(Bill, Bill.lease_id == Lease.id)
        .filter(Bill.status != "voided")
        .group_by(Lease.lease_no)
        .all()
    )
    bad = [r for r in rows if q2(r[2]) > q2(r[1])]
    return len(bad), [f"合同 {r[0]} 押金实收 {q2(r[1])} < 退款实收 {q2(r[2])}" for r in bad[:limit]]


def _check_meter_without_bill(db, limit: int) -> tuple[int, list[str]]:
    """6) 抄表有金额但当月没有任何承载账单——水电已经用了，账单却没生成（漏收）。"""
    rows = (
        db.query(
            MeterReading.room_id,
            MeterReading.billing_month,
            func.coalesce(func.sum(MeterReading.amount), 0),
        )
        .filter(MeterReading.amount > 0)
        .group_by(MeterReading.room_id, MeterReading.billing_month)
        .all()
    )
    violations, samples = 0, []
    for room_id, month, amount in rows:
        carried = (
            db.query(Bill.id)
            .filter(
                Bill.room_id == room_id,
                Bill.period == month,
                Bill.type.in_(bill_kind.UTILITY_CARRIER_CODES),
                Bill.status != "voided",
            )
            .first()
        )
        if carried is not None:
            continue
        violations += 1
        if len(samples) < limit:
            room_no = db.query(Room.room_no).filter(Room.id == room_id).scalar() or room_id
            samples.append(f"房间 {room_no} {month} 抄表水电 {q2(amount)} 元没有承载账单")
    return violations, samples


def _check_terminated_with_unpaid(db, limit: int) -> tuple[int, list[str]]:
    """7) 已退租合同在退租账期之后还有未收账单——退租时该作废的没作废，会被当欠款追缴。"""
    rows = (
        db.query(Lease.lease_no, Lease.checkout_date, Bill.bill_no, Bill.period)
        .join(Bill, Bill.lease_id == Lease.id)
        .filter(
            Lease.status == "terminated",
            Lease.checkout_date.isnot(None),
            Bill.status.in_(["unpaid", "partial"]),
            Bill.period.isnot(None),
            func.substr(Bill.period, 1, 7) > func.substr(Lease.checkout_date, 1, 7),
        )
        .all()
    )
    samples = [f"合同 {r[0]}（退租 {str(r[1])[:10]}）账期 {r[3]} 的 {r[2]} 仍未收" for r in rows[:limit]]
    return len(rows), samples


# 顺序即返回顺序；key 稳定不变，前端与告警按它识别
CHECK_FUNCTIONS = (
    ("bill_due", "应收金额 = 费用行项目之和", _check_bill_due),
    ("received_sum", "已收金额 = 收付款流水之和", _check_received_sum),
    ("amount_bounds", "金额非负且已收不超过应收", _check_amount_bounds),
    ("room_status", "房态与合同派生一致", _check_room_status),
    ("deposit_refund", "押金退款不超过押金实收", _check_deposit_refund),
    ("meter_without_bill", "抄表水电都有承载账单", _check_meter_without_bill),
    ("terminated_unpaid", "已退租合同无残留未收账单", _check_terminated_with_unpaid),
)


def run_checks(db, sample_limit: int = 5) -> dict:
    """跑全部不变量检查，返回 {ok, checks:[{key,label,ok,violations,samples}], checked_at}。

    sample_limit=0 时只要计数不要样本（工作台每次加载都调，够轻但不留大字符串）。
    """
    checks = []
    for key, label, fn in CHECK_FUNCTIONS:
        count, samples = fn(db, sample_limit)
        checks.append({"key": key, "label": label, "ok": count == 0, "violations": count, "samples": samples})
    return {"ok": all(c["ok"] for c in checks), "checks": checks, "checked_at": str(now())}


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
