"""工作台取数：`/dashboard/stats` 要的各块数据，一块一个函数。

这是读模型，不定义规则——每个口径都取自所有者：账期应收 / 实收归 `income`，逾期与账龄归
`overdue`，接续与「要跟进的到期」归 `succession`，报修「没办完」的状态归 `domain/enums`，
押金台账归 `deposit_settlement`（路由直接调）。路由只做参数、组装与序列化。

以前这些查询直接写在路由函数里（一个函数 13 条查询、248 行），其中两条规则只有路由一份。
"""
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import and_, case, func
from sqlalchemy.orm import Session, joinedload

from ..domain.charges import q2
from ..domain.enums import OPEN_REPAIR_STATUSES
from ..models.models import Bill, Courtyard, Lease, PaymentRecord, RepairOrder, Room
from . import income, overdue, succession

# 工作台各列表的条数上限：首屏只要「最该看的几条」，完整清单在各自的列表页
EXPIRING_LIST_DAYS = 90
EXPIRING_LIST_LIMIT = 10
OVERDUE_LIST_LIMIT = 10
RECENT_PAYMENT_LIMIT = 8
OPEN_REPAIR_LIMIT = 6


def period_collection(db: Session, period: str) -> tuple[Decimal, Decimal, list]:
    """本账期的应收 / 实收（账期口径，押金是负债不算收入）与按院落拆开的同口径行。

    返回 `(应收, 实收, [(院落 id, 院落名, 应收, 实收), ...])`。实收每张单只计 least(已收, 应收)：
    退租截断后多出来的是要退给租客的多缴，不是收入，直接 sum(amount_received) 会让回收率超过
    100%（口径在 services/income）。外连接保留本期没有账单的院落。
    """
    income_filter = (Bill.period == period, *income.income_bill_clause())
    capped = income.capped_received()
    month_row = (
        db.query(func.coalesce(func.sum(Bill.amount_due), 0), func.coalesce(func.sum(capped), 0))
        .filter(*income_filter)
        .first()
    )
    rows = (
        db.query(Courtyard.id, Courtyard.name, func.coalesce(func.sum(Bill.amount_due), 0), func.coalesce(func.sum(capped), 0))
        .outerjoin(Room, Room.courtyard_id == Courtyard.id)
        .outerjoin(Bill, and_(Bill.room_id == Room.id, *income_filter))
        .group_by(Courtyard.id, Courtyard.name)
        .order_by(Courtyard.id)
        .all()
    )
    return q2(month_row[0] or 0), q2(month_row[1] or 0), rows


def overdue_summary(db: Session, limit_date: date) -> tuple[int, Decimal]:
    """(逾期账单数, 逾期未收合计)。"""
    row = (
        overdue.overdue_filter(
            db.query(func.count(Bill.id), func.coalesce(func.sum(Bill.amount_due - Bill.amount_received), 0)),
            limit_date,
        )
        .first()
    )
    return int(row[0]), q2(row[1] or 0)


def aging(db: Session, limit_date: date, today_: date, grace: int) -> list[dict]:
    """账龄分桶，在 SQL 里聚合，不把全部逾期账单加载进进程。

    分桶边界取 `overdue.AGING_BUCKETS`（与 `domain.overdue.aging` 同一份）。
    """
    days = func.datediff(today_, Bill.due_date) - max(grace, 0)
    cases = []
    for bucket_label, minimum, maximum in overdue.AGING_BUCKETS:
        condition = days >= minimum
        if maximum < 10**9:
            condition = and_(condition, days <= maximum)
        cases.append((condition, bucket_label))
    label = case(*cases, else_=None)
    rows = (
        overdue.overdue_filter(
            db.query(label.label("label"), func.count(Bill.id), func.coalesce(func.sum(Bill.amount_due - Bill.amount_received), 0)),
            limit_date,
        )
        .filter(days > 0)
        .group_by(label)
        .all()
    )
    by_label = {row[0]: (int(row[1]), q2(row[2] or 0)) for row in rows if row[0] is not None}
    return [
        {
            "label": bucket_label,
            "min": lo,
            "max": hi,
            "count": by_label.get(bucket_label, (0, Decimal("0")))[0],
            "amount": float(by_label.get(bucket_label, (0, Decimal("0")))[1]),
        }
        for bucket_label, lo, hi in overdue.AGING_BUCKETS
    ]


def room_counts(db: Session) -> dict[str, int]:
    """{房态: 间数}。"""
    return dict(db.query(Room.status, func.count(Room.id)).group_by(Room.status).all())


def lease_follow_up(db: Session, today_: date, remind_days: int) -> tuple[int, int]:
    """(提醒天数内到期、要跟进续约的合同数, 到期未办退租的合同数)。

    前一个数不含已续约的（`succession.needs_renewal_follow_up`）。后一个：房间仍被占用但合同
    已过期，属于必须跟进的待办。
    """
    expiring_soon = int(
        db.query(func.count(Lease.id))
        .filter(*succession.needs_renewal_follow_up(today_, remind_days))
        .scalar()
    )
    expired_pending = int(db.query(func.count(Lease.id)).filter(Lease.status == "expired").scalar() or 0)
    return expiring_soon, expired_pending


def repair_summary(db: Session, today_: date) -> tuple[int, Decimal]:
    """(没办完的报修单数, 今年房东承担的维修费)。"""
    open_count = (
        db.query(func.count(RepairOrder.id)).filter(RepairOrder.status.in_(OPEN_REPAIR_STATUSES)).scalar()
    )
    year_cost = (
        db.query(func.coalesce(func.sum(RepairOrder.cost), 0))
        .filter(
            RepairOrder.status == "done",
            RepairOrder.cost_bearer == "landlord",
            RepairOrder.finished_at >= today_.replace(month=1, day=1),
        )
        .scalar()
    )
    return int(open_count or 0), Decimal(year_cost or 0)


def expiring_leases(db: Session, today_: date) -> list[Lease]:
    """最先到期的几份合同（含到期待退租），已续约的不列。"""
    return (
        db.query(Lease)
        .options(
            joinedload(Lease.room).joinedload(Room.courtyard),
            joinedload(Lease.tenant),
        )
        .filter(
            Lease.status.in_(["active", "expiring", "expired"]),
            Lease.end_date <= today_ + timedelta(days=EXPIRING_LIST_DAYS),
            ~succession.has_successor_clause(),
        )
        .order_by(Lease.end_date)
        .limit(EXPIRING_LIST_LIMIT)
        .all()
    )


def overdue_bills(db: Session, limit_date: date) -> list[Bill]:
    """逾期最久的几张账单。"""
    return (
        overdue.overdue_filter(
            db.query(Bill)
            .options(
                joinedload(Bill.room).joinedload(Room.courtyard),
                joinedload(Bill.lease).joinedload(Lease.tenant),
            ),
            limit_date,
        )
        .order_by(Bill.due_date)
        .limit(OVERDUE_LIST_LIMIT)
        .all()
    )


def recent_payments(db: Session) -> list[PaymentRecord]:
    return (
        db.query(PaymentRecord)
        .options(joinedload(PaymentRecord.bill).joinedload(Bill.room))
        .order_by(PaymentRecord.paid_at.desc())
        .limit(RECENT_PAYMENT_LIMIT)
        .all()
    )


def open_repairs(db: Session) -> list[RepairOrder]:
    return (
        db.query(RepairOrder)
        .options(joinedload(RepairOrder.room).joinedload(Room.courtyard))
        .filter(RepairOrder.status.in_(OPEN_REPAIR_STATUSES))
        .order_by(RepairOrder.id.desc())
        .limit(OPEN_REPAIR_LIMIT)
        .all()
    )
