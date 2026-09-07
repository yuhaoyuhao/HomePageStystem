import calendar
import io
from datetime import date, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.deps import get_current_user, require_admin
from ...models.models import Bill, Lease, PaymentRecord, RepairOrder, Room
from ...services.bill_service import NON_INCOME_TYPES, split_payment
from ...services.common import ok
from ...utils.timez import today

router = APIRouter(prefix="/reports", tags=["统计报表"])

REPAIR_CATEGORY_LABELS = {
    "water_electric": "水电",
    "door_window": "门窗",
    "appliance": "家电",
    "furniture": "家具",
    "other": "其他",
}


def _month_window(n: int) -> tuple[list[str], date, date]:
    """返回最近 n 个月（含当月）的账期列表与窗口起止日期。"""
    anchor = today().replace(day=1)
    months = []
    cursor = anchor
    for _ in range(n):
        months.append(cursor.strftime("%Y-%m"))
        prev = cursor.month - 1 or 12
        cursor = date(cursor.year if cursor.month > 1 else cursor.year - 1, prev, 1)
    months.reverse()
    start = date.fromisoformat(months[0] + "-01")
    y, m = map(int, months[-1].split("-"))
    end = date(y, m, calendar.monthrange(y, m)[1])
    return months, start, end


def _month_days(month: str) -> int:
    y, m = map(int, month.split("-"))
    return calendar.monthrange(y, m)[1]


def _lease_occupied_end(lease: Lease, horizon: date) -> date:
    """合同实际占用房间的截止日。

    已退租取退租日；到期但没办退租的，人还住着，按今天算，否则入住率会被低估。
    """
    if lease.checkout_date:
        return lease.checkout_date
    if lease.status == "expired":
        return max(lease.end_date, min(horizon, today()))
    return lease.end_date


@router.get("/income")
def income(months: int = 12, db: Session = Depends(get_db), user=Depends(get_current_user)):
    months_list, start, end = _month_window(min(max(months, 1), 36))
    due_rows = dict(
        db.query(Bill.period, func.sum(Bill.amount_due))
        .filter(Bill.period.in_(months_list), Bill.status != "voided", Bill.type.notin_(NON_INCOME_TYPES))
        .group_by(Bill.period)
        .all()
    )
    received = {m: {"rent": 0.0, "utility": 0.0, "other": 0.0} for m in months_list}
    pay_rows = (
        db.query(PaymentRecord.paid_at, PaymentRecord.amount, Bill.type, Bill.detail, Bill.amount_due)
        .join(Bill, PaymentRecord.bill_id == Bill.id)
        .filter(
            PaymentRecord.paid_at >= start,
            PaymentRecord.paid_at < end + timedelta(days=1),
            PaymentRecord.direction == "in",
            Bill.type.notin_(NON_INCOME_TYPES),
        )
        .all()
    )
    for paid_at, amount, btype, bdetail, bdue in pay_rows:
        m = paid_at.strftime("%Y-%m")
        if m not in received:
            continue
        rent, utility, other = split_payment(btype, bdetail, bdue, amount)
        received[m]["rent"] += rent
        received[m]["utility"] += utility
        received[m]["other"] += other

    # 维修成本（房东承担的部分）按完成月归集
    cost_rows = db.query(RepairOrder).filter(
        RepairOrder.status == "done",
        RepairOrder.cost_bearer == "landlord",
        RepairOrder.finished_at >= start,
    ).all()
    cost_by_month: dict[str, float] = {}
    for o in cost_rows:
        if not o.finished_at:
            continue
        m = o.finished_at.strftime("%Y-%m")
        if m in received:
            cost_by_month[m] = cost_by_month.get(m, 0.0) + float(o.cost or 0)

    rows = []
    for m in months_list:
        r = received[m]
        total = round(r["rent"] + r["utility"] + r["other"], 2)
        cost = round(cost_by_month.get(m, 0.0), 2)
        rows.append(
            {
                "month": m,
                "due": float(due_rows.get(m, 0)),
                "rent_received": round(r["rent"], 2),
                "utility_received": round(r["utility"], 2),
                "other_received": round(r["other"], 2),
                "received": total,
                "cost": cost,
                "net": round(total - cost, 2),
            }
        )
    total = {
        "due": round(sum(r["due"] for r in rows), 2),
        "received": round(sum(r["received"] for r in rows), 2),
        "rent": round(sum(r["rent_received"] for r in rows), 2),
        "utility": round(sum(r["utility_received"] for r in rows), 2),
        "other": round(sum(r["other_received"] for r in rows), 2),
        "cost": round(sum(r["cost"] for r in rows), 2),
        "net": round(sum(r["net"] for r in rows), 2),
    }
    return ok({"rows": rows, "total": total})


@router.get("/deposit")
def deposit_report(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """押金台账：收了多少、退了多少、还押在手里多少（押金是负债，不进收入报表）。"""
    collected = (
        db.query(func.coalesce(func.sum(Bill.amount_received), 0))
        .filter(Bill.type == "deposit", Bill.status != "voided")
        .scalar()
    )
    refunded = (
        db.query(func.coalesce(func.sum(Bill.amount_received), 0))
        .filter(Bill.type == "deposit_refund", Bill.status != "voided")
        .scalar()
    )
    pending_refund = (
        db.query(func.coalesce(func.sum(Bill.amount_due - Bill.amount_received), 0))
        .filter(Bill.type == "deposit_refund", Bill.status.in_(["unpaid", "partial"]))
        .scalar()
    )
    unpaid_deposit = (
        db.query(func.coalesce(func.sum(Bill.amount_due - Bill.amount_received), 0))
        .filter(Bill.type == "deposit", Bill.status.in_(["unpaid", "partial"]))
        .scalar()
    )
    rows = (
        db.query(Bill)
        .options(joinedload(Bill.room).joinedload(Room.courtyard), joinedload(Bill.lease).joinedload(Lease.tenant))
        .filter(Bill.type.in_(["deposit", "deposit_refund"]), Bill.status != "voided")
        .order_by(Bill.id.desc())
        .limit(200)
        .all()
    )
    return ok(
        {
            "summary": {
                "collected": float(collected or 0),
                "refunded": float(refunded or 0),
                "holding": float((collected or 0) - (refunded or 0)),
                "pending_refund": float(pending_refund or 0),
                "unpaid_deposit": float(unpaid_deposit or 0),
            },
            "rows": [
                {
                    "id": b.id,
                    "bill_no": b.bill_no,
                    "kind": "退还" if b.type == "deposit_refund" else "收取",
                    "room_no": b.room.room_no if b.room else None,
                    "courtyard_name": b.room.courtyard.name if b.room and b.room.courtyard else None,
                    "tenant_name": b.lease.tenant.name if b.lease and b.lease.tenant else None,
                    "amount_due": float(b.amount_due),
                    "amount_received": float(b.amount_received),
                    "status": b.status,
                    "due_date": str(b.due_date),
                }
                for b in rows
            ],
        }
    )


@router.get("/cost")
def cost_report(months: int = 12, db: Session = Depends(get_db), user=Depends(require_admin)):
    """维修成本报表：按分类与按月统计房东承担的维修支出。"""
    months_list, start, _end = _month_window(min(max(months, 1), 36))
    orders = (
        db.query(RepairOrder)
        .options(joinedload(RepairOrder.room).joinedload(Room.courtyard))
        .filter(RepairOrder.status == "done", RepairOrder.cost_bearer == "landlord", RepairOrder.finished_at >= start)
        .all()
    )
    by_category: dict[str, dict] = {}
    by_month = {m: 0.0 for m in months_list}
    for o in orders:
        cost = float(o.cost or 0)
        entry = by_category.setdefault(o.category, {"category": o.category, "label": REPAIR_CATEGORY_LABELS.get(o.category, o.category), "count": 0, "amount": 0.0})
        entry["count"] += 1
        entry["amount"] = round(entry["amount"] + cost, 2)
        if o.finished_at:
            m = o.finished_at.strftime("%Y-%m")
            if m in by_month:
                by_month[m] = round(by_month[m] + cost, 2)
    tenant_billed = (
        db.query(func.coalesce(func.sum(RepairOrder.cost), 0))
        .filter(RepairOrder.status == "done", RepairOrder.cost_bearer == "tenant", RepairOrder.finished_at >= start)
        .scalar()
    )
    return ok(
        {
            "months": months_list,
            "by_month": [by_month[m] for m in months_list],
            "by_category": sorted(by_category.values(), key=lambda x: x["amount"], reverse=True),
            "total": round(sum(by_month.values()), 2),
            "tenant_billed": float(tenant_billed or 0),
            "order_count": len(orders),
        }
    )


@router.get("/occupancy")
def occupancy(months: int = 12, db: Session = Depends(get_db), user=Depends(get_current_user)):
    months_list, start, end = _month_window(min(max(months, 1), 36))
    rooms = db.query(Room).filter(Room.status != "disabled").all()
    leases = db.query(Lease).all()
    leases_by_room: dict[int, list[Lease]] = {}
    for lease in leases:
        leases_by_room.setdefault(lease.room_id, []).append(lease)

    def occupied_days(room_id: int, m_start: date, m_end: date) -> int:
        total = 0
        for lease in leases_by_room.get(room_id, []):
            lease_end = _lease_occupied_end(lease, m_end)
            s = max(lease.start_date, m_start)
            e = min(lease_end, m_end)
            if e >= s:
                total += (e - s).days + 1
        return min(total, (m_end - m_start).days + 1)

    rows = []
    for m in months_list:
        y, mm = map(int, m.split("-"))
        m_start = date(y, mm, 1)
        m_end = date(y, mm, calendar.monthrange(y, mm)[1])
        total_room_days = _month_days(m) * len(rooms) if rooms else 0
        occupied = sum(occupied_days(r.id, m_start, m_end) for r in rooms)
        rate = round(occupied / total_room_days * 100, 1) if total_room_days else None
        rows.append({"month": m, "rate": rate, "occupied_room_days": occupied, "total_room_days": total_room_days})
    return ok({"rows": rows})


@router.get("/vacancy")
def vacancy(months: int = 12, db: Session = Depends(get_db), user=Depends(get_current_user)):
    months_list, start, end = _month_window(min(max(months, 1), 36))
    window_days = sum(_month_days(m) for m in months_list)
    rooms = db.query(Room).options(joinedload(Room.courtyard)).filter(Room.status != "disabled").all()
    leases = db.query(Lease).all()
    leases_by_room: dict[int, list[Lease]] = {}
    for lease in leases:
        leases_by_room.setdefault(lease.room_id, []).append(lease)

    rows = []
    for room in rooms:
        occupied = 0
        for lease in leases_by_room.get(room.id, []):
            lease_end = _lease_occupied_end(lease, end)
            s = max(lease.start_date, start)
            e = min(lease_end, end)
            if e >= s:
                occupied += (e - s).days + 1
        occupied = min(occupied, window_days)
        vacant_days = window_days - occupied
        loss = round(float(room.rent_price) * vacant_days / 30, 2)
        rows.append(
            {
                "room_id": room.id,
                "room_no": room.room_no,
                "courtyard_name": room.courtyard.name if room.courtyard else None,
                "status": room.status,
                "rent_price": float(room.rent_price),
                "occupied_days": occupied,
                "vacant_days": vacant_days,
                "vacancy_rate": round(vacant_days / window_days * 100, 1),
                "estimated_loss": loss,
            }
        )
    rows.sort(key=lambda r: r["estimated_loss"], reverse=True)
    return ok({"window_days": window_days, "rows": rows})


@router.get("/income/export")
def export_income(months: int = 12, db: Session = Depends(get_db), user=Depends(get_current_user)):
    data = income(months, db, user)["data"]
    wb = Workbook()
    ws = wb.active
    ws.title = "收入统计"
    ws.append(["月份", "应收", "实收", "租金实收", "水电实收", "其他实收", "维修成本", "净收入"])
    for row in data["rows"]:
        ws.append(
            [
                row["month"],
                row["due"],
                row["received"],
                row["rent_received"],
                row["utility_received"],
                row["other_received"],
                row["cost"],
                row["net"],
            ]
        )
    t = data["total"]
    ws.append(["合计", t["due"], t["received"], t["rent"], t["utility"], t["other"], t["cost"], t["net"]])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote('income_report.xlsx')}"},
    )
