from datetime import date
from decimal import ROUND_DOWN, Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ...core.database import get_db
from ...core.deps import get_current_user
from ...domain import limits, overdue as overdue_rules, periods
from ...domain.charges import q2
from ...services import income as income_rules
from ...services import utility_billing, workbench
from ...services.deposit_settlement import ledger as deposit_ledger
from ...core.response import ok
from ...services.invariants import cached_summary
from ...services.settings import grace_days, reminder_days
from ...utils.timez import today

router = APIRouter(prefix="/dashboard", tags=["工作台"])


def _integrity(db: Session) -> dict:
    """工作台展示异常的具体位置，每类最多三条；管理员可分页查看详细记录。"""
    result = cached_summary(db, sample_limit=3)
    issues = [c for c in result["checks"] if not c["ok"]]
    return {
        "ok": result["ok"], "broken": [c["label"] for c in issues],
        "issues": issues, "checked_at": result["checked_at"],
    }


def recovery_rate(received, due) -> float | None:
    """回收率（%）：**向下取**，量化到六位小数（U-29）。

    四舍五入会把 99.995% 以上的回收率显示成 100%——差 1 分没收齐，看起来却像收齐了。
    向下取保证「显示 100」当且仅当真的收齐。应收为 0 时无意义，返回 None（前端显示 —）。
    实收按 least(已收, 应收) 计（income.capped_received），所以不会超过 100。

    为什么是六位而不是两位：量化到两位会把很小的正数抹成 0。「已收 3,244 元 / 应收 1 亿」
    的真实回收率是 0.0032%，传到前端是 0.00%——读起来像一分钱没收到。传输精度留够，
    由前端显示层决定怎么写（rateText：小正数写 <0.01%，真的是零才写 0.00%）。

    六位能接住「应收 10 万、实收 1 元」（0.001%）这类现实场景的极小值。更极端的
    「应收 1 亿、实收 1 分」（约 1e-8%）仍会被抹成 0——那个组合本身不合理（实收 1 分钱），
    不值得为它把传输值拉成 1e-8 这种长度。

    向下取是幂等的：先取六位再取两位，与直接取两位结果相同，所以显示层仍可安全地
    再截断一次（前端 rateText 就是这么做的），不会把 99.995 抬回 99.99。
    """
    due = q2(due or 0)
    if due <= 0:
        return None
    rate = (q2(received or 0) * 100 / due).quantize(Decimal("0.000001"), rounding=ROUND_DOWN)
    return float(rate)


@router.get("/stats")
def stats(
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
    # 账期范围与全站同一个（limits.PERIOD_PATTERN，20xx）：以前这里放到 0001-9999（B-11）
    period: str | None = Query(None, pattern=limits.PERIOD_PATTERN),
):
    """工作台首屏。取数在 `services/workbench`（各口径归各自的所有者），这里只组装与序列化。"""
    today_ = today()
    period = period or today_.strftime("%Y-%m")
    grace = grace_days(db)
    limit_date = overdue_rules.cutoff(today_, grace)
    remind_days = reminder_days(db)

    # ---------- KPI（应收/实收/回收率采用同一账单口径：本账期账单；押金是负债不算收入） ----------
    month_due, month_received, collection_rows = workbench.period_collection(db, period)
    overdue_count, overdue_amount = workbench.overdue_summary(db, limit_date)

    room_counts = workbench.room_counts(db)
    total_rooms = sum(room_counts.values())
    rentable = total_rooms - room_counts.get("disabled", 0)
    occupancy_rate = round(room_counts.get("rented", 0) / rentable * 100, 1) if rentable else None

    expiring_soon, expired_pending = workbench.lease_follow_up(db, today_, remind_days)
    repair_open, repair_cost = workbench.repair_summary(db, today_)
    # 待退押金：退租已结算但房东还没把钱退给租客。
    # 口径必须走 deposit_settlement.ledger（ADR-0008 的所有者）：多缴不是押金，
    # 自己手写 sum(amount_due - amount_received) 会把多缴算进押金，工作台与
    # 押金台账就会对同一笔「待退押金」给出两个数。
    deposit = deposit_ledger(db)

    # ---------- 近12个月收入趋势（按收款流水，排除押金收退） ----------
    months = periods.last_months(12, period)
    trend_start = date.fromisoformat(months[0] + "-01")
    # 与收入报表同一口径（services/income）：租金桶已冲回当月退回的多缴
    trend = income_rules.cash_income_by_month(db, months, trend_start)

    # ---------- 近6个月应收 vs 实收（按账单账期） ----------
    recent_months = months[-6:]
    zero = Decimal("0")
    by_period = income_rules.period_totals(db, recent_months)
    due_vs_received = {m: by_period.get(m, (zero, zero)) for m in recent_months}

    return ok(
        {
            "period": period,
            "courtyard_collection": [
                {
                    "id": row[0], "name": row[1],
                    "amount_due": float(q2(row[2] or 0)), "amount_received": float(q2(row[3] or 0)),
                    "recovery_rate": recovery_rate(row[3], row[2]),
                }
                for row in collection_rows
            ],
            # 数据一致性：与管理员的 /system/invariants 同一套检查，这里只要结论
            # （前端据此置顶红条——账目对不上时先别做资金操作）
            "integrity": _integrity(db),
            "kpi": {
                "month_due": float(month_due),
                "month_received": float(month_received),
                "recovery_rate": recovery_rate(month_received, month_due),
                "occupancy_rate": occupancy_rate,
                "vacant_rooms": room_counts.get("vacant", 0),
                "total_rooms": total_rooms,
                # 入住率的分母：停用房不可出租，不该算进去。前端副行必须用这个数，
                # 否则「66.7%」配「6 / 10 间」两个数字互相推不出来。
                "rentable_rooms": rentable,
                "expiring_30": expiring_soon,
                "reminder_days": remind_days,
                "expired_pending": expired_pending,
                "overdue_count": overdue_count,
                "overdue_amount": float(overdue_amount),
                "repair_open": repair_open,
                "repair_year_cost": float(repair_cost),
                # 押金与多缴分开：pending_refund 是不含多缴的押金部分，
                # 与 /reports/deposit 的台账同源同值
                "deposit_refund_pending": float(deposit["pending_refund"]),
                "deposit_overpaid_pending": float(deposit["pending_overpaid"]),
            },
            "income_trend": {
                "months": months,
                "rent": [float(trend[m]["rent"]) for m in months],
                "utility": [float(trend[m]["utility"]) for m in months],
                "other": [float(trend[m]["other"]) for m in months],
            },
            "room_status": room_counts,
            "due_vs_received": {
                "months": recent_months,
                "due": [float(due_vs_received[m][0]) for m in recent_months],
                "received": [float(due_vs_received[m][1]) for m in recent_months],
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
                for l in workbench.expiring_leases(db, today_)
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
                    # 必须走 overdue.days_overdue 减宽限，否则同一个响应里的
                    # aging 分桶与这里的行会给出两个不同的逾期天数（同一张单两个数）
                    "days_overdue": overdue_rules.days_overdue(b, today_, grace),
                }
                for b in workbench.overdue_bills(db, limit_date)
            ],
            "aging": workbench.aging(db, limit_date, today_, grace),
            "recent_payments": [
                {
                    "id": p.id,
                    "amount": float(p.amount),
                    "direction": p.direction or "in",
                    "pay_method": p.pay_method,
                    "remark": p.remark,
                    "paid_at": str(p.paid_at),
                    "bill_no": p.bill.bill_no if p.bill else None,
                    "room_no": p.bill.room.room_no if p.bill and p.bill.room else None,
                }
                for p in workbench.recent_payments(db)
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
                for r in workbench.open_repairs(db)
            ],
        }
    )


@router.get("/monthly-tasks")
def monthly_tasks(
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
    period: str | None = Query(None, pattern=limits.PERIOD_PATTERN),
):
    """「本月要做的事」：账期内每户的抄表、出账、收租进度，一户一行。

    范围与抄表页同一批合同（`utility_billing.entry_leases`）；没录的项与锁定口径也归 utility_billing。
    账单只看承载水电的月度综合单，押金、手工单不在这三步里。
    """
    period = period or today().strftime("%Y-%m")
    leases = utility_billing.entry_leases(db, period)
    lease_ids = [lease.id for lease in leases]
    missing = utility_billing.missing_entries(db, lease_ids, period)
    locked = {lease_id for (lease_id, _p) in utility_billing.locked_keys(db, lease_ids, [period])}
    bills = utility_billing.carrier_bills_by_lease(db, lease_ids, period)

    rows = []
    for lease in leases:
        room, bill = lease.room, bills.get(lease.id)
        rows.append({
            "lease_id": lease.id,
            "room_id": room.id,
            "room_no": room.room_no,
            "courtyard_id": room.courtyard_id,
            "courtyard_name": room.courtyard.name if room.courtyard else None,
            "tenant_name": lease.tenant.name if lease.tenant else None,
            "tenant_phone": lease.tenant.phone if lease.tenant else None,
            "missing": missing.get(lease.id, []),
            "locked": lease.id in locked,
            "bill": None if bill is None else {
                "id": bill.id,
                "status": bill.status,
                "amount_due": float(bill.amount_due),
                "amount_received": float(bill.amount_received),
                "remaining": float(max(q2(bill.amount_due - bill.amount_received), Decimal("0"))),
            },
        })
    rows.sort(key=lambda r: (r["courtyard_name"] or "", r["room_no"], r["lease_id"]))
    return ok({"period": period, "rows": rows})
