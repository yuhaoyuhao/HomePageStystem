import calendar
import io
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import quote

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.deps import get_current_user, require_admin
from ...domain import bill_kind, enums, overdue
from ...domain import occupancy as occupancy_rules  # 路由函数也叫 occupancy，模块需别名
from ...domain.charges import q2
from ...models.models import Bill, Lease, RepairOrder, Room
from ...services.bill_service import income_payments
from ...services import deposit_settlement
from ...services.deposit_settlement import ledger as deposit_ledger
from ...services.deposit_settlement import overpaid as refund_overpaid
from ...core.response import ok
from ...utils.timez import today

router = APIRouter(prefix="/reports", tags=["统计报表"])

# 与报修接口共用同一份，改造前这里是个独立副本
REPAIR_CATEGORY_LABELS = enums.REPAIR_CATEGORY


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


def _window_days(months: list[str]) -> int:
    """窗口实际覆盖的天数：当月只算到今天。

    把还没发生的日子算成「已占用」，当月的空置天数与损失会天然偏低，环比曲线的
    末端会出现假性改善。
    """
    now = today()
    total = 0
    for m in months:
        y, mm = map(int, m.split("-"))
        total += now.day if (y, mm) == (now.year, now.month) else calendar.monthrange(y, mm)[1]
    return total


def _room_since(room: Room, leases: list[Lease]) -> date:
    """房间进入统计的第一天：建档日与最早合同起租日取早者。

    窗口里房间还不存在的日子不能算「空置」：今天新建的房间，空置报表曾按 12 个月
    全空置计损失（vacant_days=364）。取早者是因为历史合同可能是建档后补录的，
    起租日早于建档日的那段确实在租。
    """
    candidates = [lease.start_date for lease in leases]
    if room.created_at is not None:
        candidates.append(room.created_at.date() if hasattr(room.created_at, "date") else room.created_at)
    return min(candidates) if candidates else date.min


@router.get("/income")
def income(months: int = 12, db: Session = Depends(get_db), user=Depends(get_current_user)):
    months_list, start, end = _month_window(min(max(months, 1), 36))
    # due 侧与 period_received 侧同一口径（按账期），两列相减才有意义；
    # received 是收付实现制（按到账日），预收的账单会落在收款那一月，与 due 天然错月。
    income_filter = (
        Bill.period.in_(months_list), Bill.status != "voided", Bill.type.notin_(bill_kind.NON_INCOME_CODES)
    )
    due_rows = dict(db.query(Bill.period, func.sum(Bill.amount_due)).filter(*income_filter).group_by(Bill.period).all())
    # 每张单只计 least(已收, 应收)：退租截断后「已收 > 应收」的部分是要退给租客的多缴，
    # 不是这一期的收入（口径在 deposit_settlement）
    period_received = dict(
        db.query(Bill.period, func.sum(deposit_settlement.capped_received()))
        .filter(*income_filter).group_by(Bill.period).all()
    )
    # 金额一律用 Decimal 累加、出口再转 float（U-28）：float 逐笔累加会出现
    # 809.5200000000001 这类噪声，导出与第三方对账能看见
    zero = Decimal("0")
    received = {m: {"rent": zero, "utility": zero, "other": zero} for m in months_list}
    # 流水查询与分桶口径在 bill_service.income_payments（与工作台收入趋势共用）：
    # 一笔收款落在应收以内的部分按行项目分桶，超出应收的多缴记租金桶（D-04）
    for paid_at, rent, utility, other in income_payments(db, start, end):
        m = paid_at.strftime("%Y-%m")
        if m not in received:
            continue
        received[m]["rent"] += q2(rent)
        received[m]["utility"] += q2(utility)
        received[m]["other"] += q2(other)
    # 退给租客的多缴在退租当月冲回（它作为租金收进来时计过收入）。多缴几乎都是预收租金，
    # 冲在租金桶里；单列 overpaid_returned 便于对账。口径在 deposit_settlement。
    returned = deposit_settlement.overpaid_returned_by_period(db, months_list)
    for m, amount in returned.items():
        received[m]["rent"] -= q2(amount)

    # 维修成本（房东承担的部分）按完成月归集
    cost_rows = db.query(RepairOrder).filter(
        RepairOrder.status == "done",
        RepairOrder.cost_bearer == "landlord",
        RepairOrder.finished_at >= start,
    ).all()
    cost_by_month: dict[str, Decimal] = {}
    for o in cost_rows:
        if not o.finished_at:
            continue
        m = o.finished_at.strftime("%Y-%m")
        if m in received:
            cost_by_month[m] = cost_by_month.get(m, zero) + q2(o.cost or 0)

    rows, sums = [], {}
    for m in months_list:
        r = received[m]
        # 「其他」= 赔偿、报修收费、手工开的其他单、退租后追加扣款等（E3）。
        # 租金 + 水电 + 其他 = 到账月实收；再减维修成本 = 净收入，四个数恒等
        total = r["rent"] + r["utility"] + r["other"]
        cost = q2(cost_by_month.get(m, zero))
        row = {
            "month": m,
            "due": q2(due_rows.get(m) or 0),
            "period_received": q2(period_received.get(m) or 0),
            "rent_received": q2(r["rent"]),
            "utility_received": q2(r["utility"]),
            "other_received": q2(r["other"]),
            "overpaid_returned": q2(returned.get(m, zero)),
            "received": q2(total),
            "cost": cost,
            "net": q2(total - cost),
        }
        for k, v in row.items():
            if k != "month":
                sums[k] = sums.get(k, zero) + v
        rows.append({k: (v if k == "month" else float(v)) for k, v in row.items()})
    total = {
        "due": float(sums.get("due", zero)),
        "period_received": float(sums.get("period_received", zero)),
        "received": float(sums.get("received", zero)),
        "rent": float(sums.get("rent_received", zero)),
        "utility": float(sums.get("utility_received", zero)),
        "other": float(sums.get("other_received", zero)),
        "overpaid_returned": float(sums.get("overpaid_returned", zero)),
        "cost": float(sums.get("cost", zero)),
        "net": float(sums.get("net", zero)),
    }
    return ok({"rows": rows, "total": total})


@router.get("/deposit")
def deposit_report(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """押金台账：收了多少、退了多少、还押在手里多少（押金是负债，不进收入报表）。

    退款单一并承载「押金退还」与「多缴退还」（detail.overpaid），两者性质不同：
    多缴不是押金。台账把它们拆开，否则在手押金会被多缴扣成负数。
    """
    ledger = deposit_ledger(db)
    unpaid_deposit = (
        db.query(func.coalesce(func.sum(Bill.amount_due - Bill.amount_received), 0))
        .filter(Bill.type == bill_kind.DEPOSIT_CODE, Bill.status.in_(overdue.UNSETTLED))
        .scalar()
    )
    # 明细只给最近 200 条而汇总是全量：把总数一并返回，页面能提示是否被截断
    total_count = (
        db.query(func.count(Bill.id))
        .filter(Bill.type.in_(bill_kind.DEPOSIT_CODES), Bill.status != "voided")
        .scalar()
    )
    rows = (
        db.query(Bill)
        .options(joinedload(Bill.room).joinedload(Room.courtyard), joinedload(Bill.lease).joinedload(Lease.tenant))
        .filter(Bill.type.in_(bill_kind.DEPOSIT_CODES), Bill.status != "voided")
        .order_by(Bill.id.desc())
        .limit(200)
        .all()
    )
    return ok(
        {
            "summary": {
                "collected": float(ledger["collected"]),
                "refunded": float(ledger["refunded"]),
                "refunded_overpaid": float(ledger["refunded_overpaid"]),
                # 退租时押金抵扣欠缴的部分：押金转成了租金等收入，不再押在手里
                "applied": float(ledger["applied"]),
                # 押金不够时多缴挪去抵欠的合计（ovp-offset 流水净额）：那是已计过收入的钱，
                # 不是押金，不影响在手押金；单列出来，台账才看得到这笔去向（T2u 待确认 8）
                "applied_overpaid": float(ledger["applied_overpaid"]),
                "holding": float(ledger["holding"]),
                "pending_refund": float(ledger["pending_refund"]),
                "pending_overpaid": float(ledger["pending_overpaid"]),
                "unpaid_deposit": float(unpaid_deposit or 0),
            },
            "total_count": int(total_count or 0),
            "rows": [
                {
                    "id": b.id,
                    "bill_no": b.bill_no,
                    "kind": "退还" if bill_kind.is_refund(b.type) else "收取",
                    "room_no": b.room.room_no if b.room else None,
                    "courtyard_name": b.room.courtyard.name if b.room and b.room.courtyard else None,
                    "tenant_name": b.lease.tenant.name if b.lease and b.lease.tenant else None,
                    "amount_due": float(b.amount_due),
                    "amount_received": float(b.amount_received),
                    "overpaid": float(refund_overpaid(b.detail)) if bill_kind.is_refund(b.type) else 0.0,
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
    months_list, start, end = _month_window(min(max(months, 1), 36))
    # 上界不能丢：分类合计收了窗口之外的工单、总计只收窗口内的，两者天然对不上
    orders = (
        db.query(RepairOrder)
        .options(joinedload(RepairOrder.room).joinedload(Room.courtyard))
        .filter(
            RepairOrder.status == "done",
            RepairOrder.cost_bearer == "landlord",
            RepairOrder.finished_at >= start,
            RepairOrder.finished_at < end + timedelta(days=1),
        )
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
        .filter(
            RepairOrder.status == "done",
            RepairOrder.cost_bearer == "tenant",
            RepairOrder.finished_at >= start,
            RepairOrder.finished_at < end + timedelta(days=1),
        )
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

    now = today()
    since = {r.id: _room_since(r, leases_by_room.get(r.id, [])) for r in rooms}
    rows = []
    for m in months_list:
        y, mm = map(int, m.split("-"))
        m_start = date(y, mm, 1)
        # 当月只统计到今天：把没发生的日子算成占用，入住率会假性偏高
        m_end = min(date(y, mm, calendar.monthrange(y, mm)[1]), now) if m == now.strftime("%Y-%m") else date(y, mm, calendar.monthrange(y, mm)[1])
        # 分母按房逐个算：房间建档（或最早起租）之前的日子不属于这间房
        total_room_days = sum(
            max((m_end - max(m_start, since[r.id])).days + 1, 0) for r in rooms
        )
        # 每间房按天取占用区间的并集（同日换租那天只算一天，D-03），口径在 domain/occupancy
        occupied = sum(
            occupancy_rules.occupied_days(leases_by_room.get(r.id, []), max(m_start, since[r.id]), m_end, now)
            for r in rooms if since[r.id] <= m_end
        )
        rate = round(occupied / total_room_days * 100, 1) if total_room_days else None
        rows.append({"month": m, "rate": rate, "occupied_room_days": occupied, "total_room_days": total_room_days})
    return ok({"rows": rows})


@router.get("/vacancy")
def vacancy(months: int = 12, db: Session = Depends(get_db), user=Depends(get_current_user)):
    months_list, start, end = _month_window(min(max(months, 1), 36))
    # 窗口末端收敛到今天：合同期还没走完的日子不算占用，空置损失才不会被低估
    window_end = min(end, today())
    window_days = _window_days(months_list)
    rooms = db.query(Room).options(joinedload(Room.courtyard)).filter(Room.status != "disabled").all()
    leases = db.query(Lease).all()
    leases_by_room: dict[int, list[Lease]] = {}
    for lease in leases:
        leases_by_room.setdefault(lease.room_id, []).append(lease)

    rows = []
    for room in rooms:
        # 每房的窗口从它进入统计的那天开始（建档日与最早起租日取早者），之前的日子不算空置
        room_start = max(start, _room_since(room, leases_by_room.get(room.id, [])))
        room_days = min(max((window_end - room_start).days + 1, 0), window_days)
        # 按天取并集：同日换租那天两份合同都覆盖，但这间房那天只算住了一天（D-03）
        occupied = occupancy_rules.occupied_days(leases_by_room.get(room.id, []), room_start, window_end, today())
        vacant_days = room_days - occupied
        # q2 而不是 round()：round 是银行家舍入，与领域层金额口径差 1 分
        loss = float(q2(Decimal(room.rent_price) * vacant_days / 30))
        rows.append(
            {
                "room_id": room.id,
                "room_no": room.room_no,
                "courtyard_name": room.courtyard.name if room.courtyard else None,
                "status": room.status,
                "rent_price": float(room.rent_price),
                "occupied_days": occupied,
                "vacant_days": vacant_days,
                "window_days": room_days,
                "vacancy_rate": round(vacant_days / room_days * 100, 1) if room_days else 0.0,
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
    # 单元格全是内部生成的月份字符串与数字，没有用户自由文本，所以不需要
    # safe_excel_text；以后往这张表加租客名/备注/类型标签时必须补上
    ws.append(["月份", "应收", "应收账期实收", "实收(到账月)", "租金实收", "水电实收", "其他实收", "维修成本", "净收入"])
    for row in data["rows"]:
        ws.append(
            [
                row["month"],
                row["due"],
                row["period_received"],
                row["received"],
                row["rent_received"],
                row["utility_received"],
                row["other_received"],
                row["cost"],
                row["net"],
            ]
        )
    t = data["total"]
    ws.append(["合计", t["due"], t["period_received"], t["received"], t["rent"], t["utility"], t["other"], t["cost"], t["net"]])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote('income_report.xlsx')}"},
    )
