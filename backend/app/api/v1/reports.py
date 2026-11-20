import calendar
import io
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.deps import get_current_user
from ...core.errors import AppError
from ...domain import bill_kind, enums, periods
from ...domain.charges import q2
from ...models.models import Bill, Lease, RepairOrder, Room
from ...services import deposit_settlement
from ...services import income as income_rules  # 路由函数也叫 income，模块需别名
from ...services.deposit_settlement import ledger as deposit_ledger
from ...services import room_status_history
from ...services.deposit_settlement import overpaid as refund_overpaid
from ...core.response import ok
from ...utils.timez import today

router = APIRouter(prefix="/reports", tags=["统计报表"])

# 与报修接口共用同一份，改造前这里是个独立副本
REPAIR_CATEGORY_LABELS = enums.REPAIR_CATEGORY


# 按年看报表时的年份范围，与全站日期范围同一个（limits：2000 ~ 2099）
YEAR_QUERY = Query(default=None, ge=2000, le=2099)


def _window(months: int, year: int | None = None) -> tuple[list[str], date, date]:
    """报表窗口：(账期列表, 起始日, 结束日)。

    给了 `year` 就是那个自然年（当年只到当月），否则是最近 `months` 个月（含当月，1 ~ 36）。
    """
    now = today()
    if year is None:
        months_list = periods.last_months(min(max(months, 1), 36), now.strftime("%Y-%m"))
    else:
        if year > now.year:
            raise AppError(400, "还没到这一年，没有可统计的数据")
        last_month = now.month if year == now.year else 12
        months_list = [f"{year:04d}-{m:02d}" for m in range(1, last_month + 1)]
    return months_list, periods.period_range(months_list[0])[0], periods.period_range(months_list[-1])[1]


def _previous_window(months_list: list[str], year: int | None) -> list[str]:
    """与本期等长的上一期：滚动窗口往前挪同样的月数，按年看时取去年同几个月。"""
    shift = 12 if year is not None else len(months_list)
    return [periods.month_add(m, -shift) for m in months_list]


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


# 入住率 / 空置的分母与分子（房间从哪天进入统计、可用房天、可用区间内的占用天）
# 归 services/room_status_history，这里只按月份 / 房间排版。


def _income_table(db: Session, months_list: list[str], courtyard_id: int | None) -> tuple[list[dict], dict[str, Decimal]]:
    """一个窗口的收入表：(逐月行, 各列合计)，全部 Decimal。本期与上期都走这里，所以两期口径必然一致。"""
    start, end = periods.period_range(months_list[0])[0], periods.period_range(months_list[-1])[1]
    # due / period_received 是账期口径，received 是到账月口径（预收的账单落在收款那一月，
    # 与 due 天然错月）。两种口径都归 services/income，这里只排版。
    # 金额一律用 Decimal 累加、出口再转 float（U-28）
    zero = Decimal("0")
    by_period = income_rules.period_totals(db, months_list, courtyard_id)
    received = income_rules.cash_income_by_month(db, months_list, start, end, courtyard_id)

    # 维修成本（房东承担的部分）按完成月归集
    cost_query = db.query(RepairOrder).filter(
        RepairOrder.status == "done",
        RepairOrder.cost_bearer == "landlord",
        RepairOrder.finished_at >= start,
    )
    if courtyard_id:
        cost_query = cost_query.filter(RepairOrder.room.has(Room.courtyard_id == courtyard_id))
    cost_by_month: dict[str, Decimal] = {}
    for o in cost_query.all():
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
        due, period_received = by_period.get(m, (zero, zero))
        row = {
            "month": m,
            "due": due,
            "period_received": period_received,
            "rent_received": q2(r["rent"]),
            "utility_received": q2(r["utility"]),
            "other_received": q2(r["other"]),
            "overpaid_returned": r["overpaid_returned"],
            "received": q2(total),
            "cost": cost,
            "net": q2(total - cost),
        }
        for k, v in row.items():
            if k != "month":
                sums[k] = sums.get(k, zero) + v
        rows.append(row)
    return rows, sums


def _income_total(sums: dict[str, Decimal]) -> dict:
    zero = Decimal("0")
    return {
        "due": float(sums.get("due", zero)),
        "period_received": float(sums.get("period_received", zero)),
        # 收缴率 = 账期实收 ÷ 应收，同一口径才能相除（到账月实收与应收天然错月）
        "recovery_rate": income_rules.recovery_rate(sums.get("period_received", zero), sums.get("due", zero)),
        "received": float(sums.get("received", zero)),
        "rent": float(sums.get("rent_received", zero)),
        "utility": float(sums.get("utility_received", zero)),
        "other": float(sums.get("other_received", zero)),
        "overpaid_returned": float(sums.get("overpaid_returned", zero)),
        "cost": float(sums.get("cost", zero)),
        "net": float(sums.get("net", zero)),
    }


@router.get("/income")
def income(
    months: int = 12,
    year: int | None = YEAR_QUERY,
    courtyard_id: int | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    months_list, _, _ = _window(months, year)
    rows, sums = _income_table(db, months_list, courtyard_id)
    # 上期 = 往前挪一个窗口的同样月数（按年看时是去年同几个月），同一张表再算一遍
    previous_months = _previous_window(months_list, year)
    _, previous_sums = _income_table(db, previous_months, courtyard_id)
    zero = Decimal("0")
    previous = _income_total(previous_sums)
    return ok({
        "rows": [{k: (v if k == "month" else float(v)) for k, v in row.items()} for row in rows],
        "total": _income_total(sums),
        "previous": {
            "from": previous_months[0],
            "to": previous_months[-1],
            # 上期一分钱的应收和实收都没有：多半是系统还没启用，比较没有意义，页面不显示升降
            "has_data": any(previous_sums.get(k, zero) != 0 for k in ("due", "received", "cost")),
            **{k: previous[k] for k in ("due", "period_received", "recovery_rate", "received", "net")},
        },
        # 本期减上期，Decimal 相减：页面不拿两个浮点数自己减
        "change": {
            k: float(sums.get(k, zero) - previous_sums.get(k, zero))
            for k in ("received", "net")
        },
    })


@router.get("/deposit")
def deposit_report(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """押金台账：收了多少、退了多少、还押在手里多少（押金是负债，不进收入报表）。

    退款单一并承载「押金退还」与「多缴退还」（detail.overpaid），两者性质不同：
    多缴不是押金。台账把它们拆开，否则在手押金会被多缴扣成负数。
    """
    ledger = deposit_ledger(db)
    unpaid_deposit = deposit_settlement.uncollected(db)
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
                    # 收付日期取账单的结清时间；没结清的为 null，页面退回显示应缴日
                    "paid_at": b.paid_at.date().isoformat() if b.paid_at else None,
                }
                for b in rows
            ],
        }
    )


@router.get("/cost")
def cost_report(
    months: int = 12,
    year: int | None = YEAR_QUERY,
    courtyard_id: int | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    """维修成本报表：按分类与按月统计房东承担的维修支出。

    不再只给管理员（B-18）：同一份维修成本在收入报表（cost / net）、工作台、报修列表都对房管员开放，
    这道闸门挡不住任何东西，只会让人误以为成本数据受保护。
    """
    months_list, start, end = _window(months, year)
    in_scope = [RepairOrder.room.has(Room.courtyard_id == courtyard_id)] if courtyard_id else []
    # 上界不能丢：分类合计收了窗口之外的工单、总计只收窗口内的，两者天然对不上
    orders = (
        db.query(RepairOrder)
        .options(joinedload(RepairOrder.room).joinedload(Room.courtyard))
        .filter(
            RepairOrder.status == "done",
            RepairOrder.cost_bearer == "landlord",
            RepairOrder.finished_at >= start,
            RepairOrder.finished_at < end + timedelta(days=1),
            *in_scope,
        )
        .all()
    )
    # 金额用 Decimal 累加、出口再转 float（U-28；以前 float + round 逐笔累加，B-22）
    by_category: dict[str, dict] = {}
    by_month = {m: Decimal("0") for m in months_list}
    for o in orders:
        cost = q2(o.cost or 0)
        entry = by_category.setdefault(o.category, {"category": o.category, "label": REPAIR_CATEGORY_LABELS.get(o.category, o.category), "count": 0, "amount": Decimal("0")})
        entry["count"] += 1
        entry["amount"] += cost
        if o.finished_at:
            m = o.finished_at.strftime("%Y-%m")
            if m in by_month:
                by_month[m] += cost
    for entry in by_category.values():
        entry["amount"] = float(entry["amount"])
    tenant_billed = (
        db.query(func.coalesce(func.sum(RepairOrder.cost), 0))
        .filter(
            RepairOrder.status == "done",
            RepairOrder.cost_bearer == "tenant",
            RepairOrder.finished_at >= start,
            RepairOrder.finished_at < end + timedelta(days=1),
            *in_scope,
        )
        .scalar()
    )
    return ok(
        {
            "months": months_list,
            "by_month": [float(by_month[m]) for m in months_list],
            "by_category": sorted(by_category.values(), key=lambda x: x["amount"], reverse=True),
            "total": float(sum(by_month.values(), Decimal("0"))),
            "tenant_billed": float(tenant_billed or 0),
            "order_count": len(orders),
        }
    )


def _month_bounds(month: str, now: date) -> tuple[date, date]:
    """某个月参与统计的起止日：当月只到今天——把没发生的日子算成占用，入住率会假性偏高。"""
    m_start, m_end = periods.period_range(month)
    return m_start, min(m_end, now)


def _rooms_with_leases(db: Session, courtyard_id: int | None):
    """(房间列表, {房间: 合同列表})。不能用当前 Room.status 过滤历史房间：今天停用会回溯删除过去月份的分母。"""
    query = db.query(Room).options(joinedload(Room.courtyard))
    if courtyard_id:
        query = query.filter(Room.courtyard_id == courtyard_id)
    rooms = query.all()
    leases_by_room: dict[int, list[Lease]] = {}
    for lease in db.query(Lease).all():
        leases_by_room.setdefault(lease.room_id, []).append(lease)
    return rooms, leases_by_room


@router.get("/occupancy")
def occupancy(
    months: int = 12,
    year: int | None = YEAR_QUERY,
    courtyard_id: int | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    months_list, start, end = _window(months, year)
    rooms, leases_by_room = _rooms_with_leases(db, courtyard_id)

    now = today()
    histories = room_status_history.for_rooms(db, [r.id for r in rooms])
    since = {r.id: room_status_history.room_since(r, leases_by_room.get(r.id, [])) for r in rooms}
    rows = []
    for m in months_list:
        m_start, m_end = _month_bounds(m, now)
        # 分母按房逐个算：房间建档（或最早起租）之前的日子不属于这间房
        total_room_days = sum(
            room_status_history.available_days(r, max(m_start, since[r.id]), m_end, histories)
            for r in rooms if since[r.id] <= m_end
        )
        # 每间房按天取占用区间的并集（同日换租那天只算一天，D-03），口径在 domain/occupancy
        occupied = sum(
            room_status_history.occupied_available_days(
                r,
                leases_by_room.get(r.id, []),
                max(m_start, since[r.id]),
                m_end,
                now,
                histories,
            )
            for r in rooms if since[r.id] <= m_end
        )
        rate = round(occupied / total_room_days * 100, 1) if total_room_days else None
        rows.append({"month": m, "rate": rate, "occupied_room_days": occupied, "total_room_days": total_room_days})
    return ok({"rows": rows})


@router.get("/vacancy")
def vacancy(
    months: int = 12,
    year: int | None = YEAR_QUERY,
    courtyard_id: int | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    months_list, start, end = _window(months, year)
    now = today()
    # 窗口末端收敛到今天：合同期还没走完的日子不算占用，空置损失才不会被低估
    window_end = min(end, now)
    window_days = _window_days(months_list)
    # 与入住率同一历史口径，不能把当前停用状态套回过去月份。
    rooms, leases_by_room = _rooms_with_leases(db, courtyard_id)

    histories = room_status_history.for_rooms(db, [r.id for r in rooms])

    rows = []
    total_loss = Decimal("0")
    for room in rooms:
        room_leases = leases_by_room.get(room.id, [])
        # 每房的窗口从它进入统计的那天开始（建档日与最早起租日取早者），之前的日子不算空置
        since = room_status_history.room_since(room, room_leases)
        room_start = max(start, since)
        room_days = min(room_status_history.available_days(room, room_start, window_end, histories), window_days)
        # 按天取并集：同日换租那天两份合同都覆盖，但这间房那天只算住了一天（D-03）
        occupied = room_status_history.occupied_available_days(
            room,
            room_leases,
            room_start,
            window_end,
            now,
            histories,
        )
        vacant_days = room_days - occupied
        # 逐月空置天数（热力图用）：与上面同一组函数按月再切一遍。房间还没进入统计的月份给 None，
        # 页面画成空格而不是「空置 0 天」
        monthly = []
        for m in months_list:
            m_start, m_end = _month_bounds(m, now)
            if since > m_end:
                monthly.append(None)
                continue
            from_day = max(m_start, since)
            monthly.append(
                room_status_history.available_days(room, from_day, m_end, histories)
                - room_status_history.occupied_available_days(room, room_leases, from_day, m_end, now, histories)
            )
        # q2 而不是 round()：round 是银行家舍入，与领域层金额口径差 1 分
        loss_q2 = q2(Decimal(room.rent_price) * vacant_days / 30)
        total_loss += loss_q2
        loss = float(loss_q2)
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
                "monthly_vacant_days": monthly,
            }
        )
    rows.sort(key=lambda r: r["estimated_loss"], reverse=True)
    # 汇总在这里用 Decimal 与整数累加：页面不逐行浮点相加（同收入报表的 total，C-12）。
    # 整体空置率按房天加权，不是各房空置率的平均
    vacant_total = sum(r["vacant_days"] for r in rows)
    days_total = sum(r["window_days"] for r in rows)
    summary = {
        "estimated_loss": float(total_loss),
        "vacant_days": vacant_total,
        "window_days": days_total,
        "vacancy_rate": round(vacant_total / days_total * 100, 1) if days_total else None,
        "vacant_rooms": sum(1 for r in rows if r["vacant_days"] > 0),
        "room_count": len(rows),
    }
    return ok({"window_days": window_days, "months": months_list, "summary": summary, "rows": rows})


@router.get("/income/export")
def export_income(
    months: int = 12,
    year: int | None = YEAR_QUERY,
    courtyard_id: int | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    data = income(months, year, courtyard_id, db, user)["data"]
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
