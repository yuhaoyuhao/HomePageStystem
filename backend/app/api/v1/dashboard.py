from datetime import date, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.deps import get_current_user
from ...domain import bill_kind, overdue
from ...models.models import Bill, Lease, PaymentRecord, RepairOrder, Room
from ...services.bill_service import overdue_aging, overdue_cutoff, split_payment
from ...core.response import ok
from ...services.invariants import run_checks
from ...services.settings import reminder_days
from ...utils.timez import today

router = APIRouter(prefix="/dashboard", tags=["工作台"])

OPEN_REPAIR_STATUSES = ["pending", "processing"]


def _integrity(db: Session) -> dict:
    """数据一致性结论（不带样本）：工作台每次加载都跑，输出保持小。"""
    result = run_checks(db, sample_limit=0)
    return {"ok": result["ok"], "broken": [c["label"] for c in result["checks"] if not c["ok"]]}


def _last_months(n: int, anchor: date | None = None) -> list[str]:
    anchor = anchor or today().replace(day=1)
    months = []
    cursor = anchor
    for _ in range(n):
        months.append(cursor.strftime("%Y-%m"))
        prev = cursor.month - 1 or 12
        cursor = date(cursor.year if cursor.month > 1 else cursor.year - 1, prev, 1)
    return list(reversed(months))


@router.get("/stats")
def stats(db: Session = Depends(get_db), user=Depends(get_current_user)):
    today_ = today()
    period = today_.strftime("%Y-%m")
    overdue_limit = overdue_cutoff(db, today_)
    remind_days = reminder_days(db)

    # ---------- KPI（应收/实收/回收率采用同一账单口径：本账期账单；押金是负债不算收入） ----------
    income_filter = (Bill.period == period, Bill.type.notin_(bill_kind.NON_INCOME_CODES), Bill.status != "voided")
    month_row = (
        db.query(func.coalesce(func.sum(Bill.amount_due), 0), func.coalesce(func.sum(Bill.amount_received), 0))
        .filter(*income_filter)
        .first()
    )
    month_due, month_received = float(month_row[0]), float(month_row[1])
    recovery_rate = round(month_received / month_due * 100, 1) if month_due > 0 else None

    overdue_row = (
        db.query(func.count(Bill.id), func.coalesce(func.sum(Bill.amount_due - Bill.amount_received), 0))
        .filter(*overdue.sql_clause(overdue_limit))
        .first()
    )
    overdue_count, overdue_amount = int(overdue_row[0]), float(overdue_row[1])

    room_counts = dict(db.query(Room.status, func.count(Room.id)).group_by(Room.status).all())
    total_rooms = sum(room_counts.values())
    rentable = total_rooms - room_counts.get("disabled", 0)
    occupancy_rate = round(room_counts.get("rented", 0) / rentable * 100, 1) if rentable else None

    expiring_soon = int(
        db.query(func.count(Lease.id))
        .filter(
            Lease.status.in_(["active", "expiring"]),
            Lease.end_date >= today_,
            Lease.end_date <= today_ + timedelta(days=remind_days),
        )
        .scalar()
    )
    # 到期未办退租：房间仍被占用但合同已过期，属于必须跟进的待办
    expired_pending = int(db.query(func.count(Lease.id)).filter(Lease.status == "expired").scalar() or 0)

    repair_row = (
        db.query(func.count(RepairOrder.id)).filter(RepairOrder.status.in_(OPEN_REPAIR_STATUSES)).scalar()
    )
    repair_cost = (
        db.query(func.coalesce(func.sum(RepairOrder.cost), 0))
        .filter(
            RepairOrder.status == "done",
            RepairOrder.cost_bearer == "landlord",
            RepairOrder.finished_at >= today_.replace(month=1, day=1),
        )
        .scalar()
    )
    # 待退押金：退租已结算但房东还没把钱退给租客
    refund_row = (
        db.query(func.coalesce(func.sum(Bill.amount_due - Bill.amount_received), 0))
        .filter(Bill.type.in_(bill_kind.REFUND_CODES), Bill.status.in_(["unpaid", "partial"]))
        .scalar()
    )

    # ---------- 近12个月收入趋势（按收款流水，排除押金收退） ----------
    months = _last_months(12, today_.replace(day=1))
    trend_start = date.fromisoformat(months[0] + "-01")
    trend = {m: {"rent": 0.0, "utility": 0.0, "other": 0.0} for m in months}
    pay_rows = (
        db.query(PaymentRecord.paid_at, PaymentRecord.amount, Bill.type, Bill.detail, Bill.amount_due)
        .join(Bill, PaymentRecord.bill_id == Bill.id)
        .filter(
            PaymentRecord.paid_at >= trend_start,
            PaymentRecord.direction == "in",
            Bill.type.notin_(bill_kind.NON_INCOME_CODES),
        )
        .all()
    )
    for paid_at, amount, btype, bdetail, bdue in pay_rows:
        m = paid_at.strftime("%Y-%m")
        if m not in trend:
            continue
        rent, utility, other = split_payment(btype, bdetail, bdue, amount)
        trend[m]["rent"] += rent
        trend[m]["utility"] += utility
        trend[m]["other"] += other

    # ---------- 近6个月应收 vs 实收（按账单账期） ----------
    recent_months = months[-6:]
    due_vs_received = {m: {"due": 0.0, "received": 0.0} for m in recent_months}
    bill_rows = (
        db.query(Bill.period, func.sum(Bill.amount_due), func.sum(Bill.amount_received))
        .filter(
            Bill.status != "voided",
            Bill.type.notin_(bill_kind.NON_INCOME_CODES),
            Bill.period.in_(recent_months),
        )
        .group_by(Bill.period)
        .all()
    )
    for p, d, r in bill_rows:
        if p in due_vs_received:
            due_vs_received[p]["due"] = float(d)
            due_vs_received[p]["received"] = float(r)

    # ---------- 列表 ----------
    expiring_leases = (
        db.query(Lease)
        .options(
            joinedload(Lease.room).joinedload(Room.courtyard),
            joinedload(Lease.tenant),
        )
        .filter(
            Lease.status.in_(["active", "expiring", "expired"]),
            Lease.end_date <= today_ + timedelta(days=90),
        )
        .order_by(Lease.end_date)
        .limit(10)
        .all()
    )
    overdue_bills = (
        db.query(Bill)
        .options(
            joinedload(Bill.room).joinedload(Room.courtyard),
            joinedload(Bill.lease).joinedload(Lease.tenant),
        )
        .filter(*overdue.sql_clause(overdue_limit))
        .order_by(Bill.due_date)
        .limit(10)
        .all()
    )
    recent_payments = (
        db.query(PaymentRecord)
        .options(joinedload(PaymentRecord.bill).joinedload(Bill.room))
        .order_by(PaymentRecord.paid_at.desc())
        .limit(8)
        .all()
    )
    open_repairs = (
        db.query(RepairOrder)
        .options(joinedload(RepairOrder.room).joinedload(Room.courtyard))
        .filter(RepairOrder.status.in_(OPEN_REPAIR_STATUSES))
        .order_by(RepairOrder.id.desc())
        .limit(6)
        .all()
    )

    return ok(
        {
            # 数据一致性：与管理员的 /system/invariants 同一套检查，这里只要结论
            # （前端据此置顶红条——账目对不上时先别做资金操作）
            "integrity": _integrity(db),
            "kpi": {
                "month_due": month_due,
                "month_received": month_received,
                "recovery_rate": recovery_rate,
                "occupancy_rate": occupancy_rate,
                "vacant_rooms": room_counts.get("vacant", 0),
                "total_rooms": total_rooms,
                "expiring_30": expiring_soon,
                "reminder_days": remind_days,
                "expired_pending": expired_pending,
                "overdue_count": overdue_count,
                "overdue_amount": overdue_amount,
                "repair_open": int(repair_row or 0),
                "repair_year_cost": float(repair_cost or 0),
                "deposit_refund_pending": float(refund_row or 0),
            },
            "income_trend": {
                "months": months,
                "rent": [trend[m]["rent"] for m in months],
                "utility": [trend[m]["utility"] for m in months],
                "other": [trend[m]["other"] for m in months],
            },
            "room_status": room_counts,
            "due_vs_received": {
                "months": recent_months,
                "due": [due_vs_received[m]["due"] for m in recent_months],
                "received": [due_vs_received[m]["received"] for m in recent_months],
            },
            "expiring_leases": [
                {
                    "id": l.id,
                    "lease_no": l.lease_no,
                    "room_no": l.room.room_no if l.room else None,
                    "courtyard_name": l.room.courtyard.name if l.room and l.room.courtyard else None,
                    "tenant_name": l.tenant.name if l.tenant else None,
                    "tenant_phone": l.tenant.phone if l.tenant else None,
                    "end_date": str(l.end_date),
                    "days_left": (l.end_date - today_).days,
                    "status": l.status,
                }
                for l in expiring_leases
            ],
            "overdue_bills": [
                {
                    "id": b.id,
                    "bill_no": b.bill_no,
                    "type": b.type,
                    "period": b.period,
                    "room_no": b.room.room_no if b.room else None,
                    "courtyard_name": b.room.courtyard.name if b.room and b.room.courtyard else None,
                    "tenant_name": b.lease.tenant.name if b.lease and b.lease.tenant else None,
                    "tenant_phone": b.lease.tenant.phone if b.lease and b.lease.tenant else None,
                    "amount_remaining": float(b.amount_due - b.amount_received),
                    "due_date": str(b.due_date),
                    "days_overdue": (today_ - b.due_date).days,
                }
                for b in overdue_bills
            ],
            "aging": overdue_aging(db),
            "recent_payments": [
                {
                    "id": p.id,
                    "amount": float(p.amount),
                    "direction": p.direction or "in",
                    "pay_method": p.pay_method,
                    "paid_at": str(p.paid_at),
                    "bill_no": p.bill.bill_no if p.bill else None,
                    "room_no": p.bill.room.room_no if p.bill and p.bill.room else None,
                }
                for p in recent_payments
            ],
            "open_repairs": [
                {
                    "id": r.id,
                    "order_no": r.order_no,
                    "room_no": r.room.room_no if r.room else None,
                    "courtyard_name": r.room.courtyard.name if r.room and r.room.courtyard else None,
                    "title": r.title,
                    "category": r.category,
                    "status": r.status,
                    "created_at": str(r.created_at or ""),
                }
                for r in open_repairs
            ],
        }
    )
