import io
from datetime import date
from decimal import Decimal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session, aliased, joinedload, selectinload

from ...core.database import get_db
from ...core.errors import (
    AppError,
    AMOUNT_INVALID,
    BILL_GENERATE_BUSY,
    BILL_NOT_FOUND,
    LEASE_NOT_FOUND,
)
from ...core.deps import get_clock, get_current_user, require_admin
from ...domain import bill_kind, enums, occupancy, periods as period_rules
from ...domain.charges import Charges, positive_q2, q2
from ...domain.clock import Clock
from ...models.models import Bill, Lease, Room, Tenant
from ...schemas.schemas import BillCreateIn, BillGenerateIn, BillUpdateIn, OrdinaryRefundIn, PayIn, RefundIn
from ...services import income as income_rules  # 本文件有局部变量 income
from ...services import overdue
from ...services import refund_adjustment, utility_billing
from ...services.bill_presentation import effective_status, serialize_bill, status_label
from ...services import bill_service
from ...services.bill_service import GENERATE_LOG_ACTION, GENERATE_LOG_MODULE, create_bill, generate_bills
from ...services.settings import overdue_limit
from ...services.locks import lock_bill, new_round
from ...services import payment_service
from ...services.payment_service import refundable_receipts
from ...core.response import ok, paginate
from ...services.audit import client_ip, log_op
from ...services.lease_lifecycle import sync_lease_status
from ...services.lease_write_lock import run_lease_write
from ...utils.excel import safe_excel_text
from ...utils.timez import today
from ...utils.text import LIKE_ESCAPE, like_contains

router = APIRouter(prefix="/bills", tags=["账单"])
generate_router = APIRouter(prefix="/bills", tags=["账单"])

PAY_METHOD_LABELS = enums.PAY_METHOD


def _serialize(bill: Bill, limit: date | None = None) -> dict:
    return serialize_bill(bill, limit)


def _filtered_query(
    db: Session,
    period: str | None,
    status: str | None,
    bill_type: str | None,
    courtyard_id: int | None,
    room_id: int | None,
    lease_id: int | None,
    keyword: str | None,
    limit: date | None = None,
):
    limit = limit or today()
    query = (
        db.query(Bill)
        .options(
            joinedload(Bill.room),
            joinedload(Bill.room).joinedload(Room.courtyard),
            joinedload(Bill.lease).joinedload(Lease.tenant),
        )
    )
    if period:
        query = query.filter(Bill.period == period)
    if bill_type:
        query = query.filter(Bill.type == bill_type)
    if lease_id:
        query = query.filter(Bill.lease_id == lease_id)
    if room_id:
        query = query.filter(Bill.room_id == room_id)
    if courtyard_id:
        query = query.filter(Bill.room.has(Room.courtyard_id == courtyard_id))
    if status == "overdue":
        # overdue_filter 自带 join Lease：已退租合同退租账期之后的预收挂账单不作为逾期展示
        query = overdue.overdue_filter(query, limit)
    elif status == "unpaid":
        query = query.filter(Bill.status.in_(overdue.UNSETTLED))
    elif status == "partial":
        query = query.filter(Bill.status == "partial")
    elif status == "paid":
        query = query.filter(Bill.status == "paid")
    elif status == "voided":
        query = query.filter(Bill.status == "voided")
    elif status == "refund":
        query = query.filter(Bill.type.in_(bill_kind.REFUND_CODES))
    elif status == "refund_pending":
        # 还没退完的押金退还单（未退 / 部分已退）：与押金台账「待退」、工作台「待退押金」同一批单
        query = query.filter(Bill.type.in_(bill_kind.REFUND_CODES), Bill.status.in_(overdue.UNSETTLED))
    if keyword:
        like = like_contains(keyword)  # % _ 按字面量匹配（U-27）
        # 用 aliased：status=overdue 那条分支已经 join 过 Lease（overdue_filter 自带），
        # 再 outerjoin 同一个实体就是同一张表进 FROM 两次。aliased 让关键词检索始终
        # 走自己的别名，与前面加过什么 join 无关。
        room_a, lease_a, tenant_a = aliased(Room), aliased(Lease), aliased(Tenant)
        query = (
            query.outerjoin(room_a, room_a.id == Bill.room_id)
            .outerjoin(lease_a, lease_a.id == Bill.lease_id)
            .outerjoin(tenant_a, tenant_a.id == lease_a.tenant_id)
            .filter(
                or_(
                    Bill.bill_no.like(like, escape=LIKE_ESCAPE),
                    room_a.room_no.like(like, escape=LIKE_ESCAPE),
                    tenant_a.name.like(like, escape=LIKE_ESCAPE),
                    tenant_a.phone.like(like, escape=LIKE_ESCAPE),
                )
            )
        )
    return query


@router.get("/period-summary")
def period_summary(
    months: int = Query(12, ge=1, le=36),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
    clock: Clock = Depends(get_clock),
):
    """近 N 个账期的应收与实收（账期口径，押金不算收入）。

    账单页的月柱要「每个账期收了多少、还差多少」，列表接口只给当前账期，
    所以单独开一个聚合：一次拿 12 行，比前端循环请求 12 次轻得多。
    """
    periods = period_rules.last_months(months, clock.today().strftime("%Y-%m"))
    totals = income_rules.period_totals(db, periods)
    return ok([
        {
            "period": period,
            "due": float(totals.get(period, (0, 0))[0]),
            "received": float(totals.get(period, (0, 0))[1]),
        }
        for period in periods
    ])


@router.get("")
def list_bills(
    page: int = 1,
    page_size: int = 20,
    period: str | None = None,
    status: str | None = None,
    type: str | None = None,
    courtyard_id: int | None = None,
    room_id: int | None = None,
    lease_id: int | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    limit = overdue_limit(db)
    args = (period, status, type, courtyard_id, room_id, lease_id, keyword)
    query = _filtered_query(db, *args, limit=limit)

    # 汇总与状态计数合并成一条聚合查询（原来是 3 条各带 join 的重复扫描）
    live = Bill.status != "voided"
    agg = (
        _filtered_query(db, period, None, type, courtyard_id, room_id, lease_id, keyword, limit=limit)
        .with_entities(
            func.count(Bill.id),
            func.coalesce(func.sum(case((live, Bill.amount_due), else_=0)), 0),
            func.coalesce(func.sum(case((live, Bill.amount_received), else_=0)), 0),
            Bill.status,
        )
        .group_by(Bill.status)
        .all()
    )
    status_counts = {"": 0, "unpaid": 0, "overdue": 0, "partial": 0, "paid": 0, "voided": 0}
    # Decimal 累加（U-28）：跨状态分组用 float 累加会出现 0.30000000000000004
    all_due = all_received = Decimal("0")
    for count, due_sum, received_sum, st in agg:
        count = int(count)
        status_counts[""] += count
        all_due += q2(due_sum or 0)
        all_received += q2(received_sum or 0)
        if st == "partial":
            status_counts["partial"] = count
            status_counts["unpaid"] += count  # 「待收」Tab 的过滤含部分已收，徽标口径一致
        elif st == "unpaid":
            status_counts["unpaid"] += count
        elif st in status_counts:
            status_counts[st] = count
    status_counts["overdue"] = int(
        _filtered_query(db, period, "overdue", type, courtyard_id, room_id, lease_id, keyword, limit=limit)
        .with_entities(func.count(Bill.id))
        .scalar()
        or 0
    )
    # 「押金退还」Tab：与 status=refund 的列表筛选同一口径（按类型，含各状态）
    status_counts["refund"] = int(
        _filtered_query(db, period, "refund", type, courtyard_id, room_id, lease_id, keyword, limit=limit)
        .with_entities(func.count(Bill.id))
        .scalar()
        or 0
    )
    status_counts["refund_pending"] = int(
        _filtered_query(db, period, "refund_pending", type, courtyard_id, room_id, lease_id, keyword, limit=limit)
        .with_entities(func.count(Bill.id))
        .scalar()
        or 0
    )

    # 当前筛选下的应收/已收（作废不计入财务汇总）
    if status:
        srow = (
            query.filter(Bill.status != "voided")
            .with_entities(
                func.coalesce(func.sum(Bill.amount_due), 0),
                func.coalesce(func.sum(Bill.amount_received), 0),
                func.count(Bill.id),
            )
            .first()
        )
        total_due, total_received, total_count = q2(srow[0] or 0), q2(srow[1] or 0), int(srow[2])
    else:
        total_due, total_received = all_due, all_received
        total_count = status_counts[""] - status_counts["voided"]

    # 经营、负债收取与退款分开；旧total字段保留其全部账单口径。
    income = Bill.type.notin_(bill_kind.NON_INCOME_CODES)
    refund = Bill.type.in_(bill_kind.REFUND_CODES)
    liability = Bill.type.in_(bill_kind.NON_INCOME_CODES) & ~refund
    pending = case((Bill.amount_due > Bill.amount_received, Bill.amount_due - Bill.amount_received), else_=0)
    # 经营已收与工作台「账期已收」、收入报表 period_received 同一口径：每张单只计
    # least(已收, 应收)（U-02/E1）。退租后「已收 > 应收」的部分是退给租客或挪去抵欠的
    # 多缴，不是收入；直接 sum(已收) 会出现「经营已收 > 经营应收」。口径归 services/income
    capped = income_rules.capped_received()
    split = query.filter(live).with_entities(
        func.coalesce(func.sum(case((income, Bill.amount_due), else_=0)), 0),
        func.coalesce(func.sum(case((income, capped), else_=0)), 0),
        func.coalesce(func.sum(case((income, pending), else_=0)), 0),
        func.coalesce(func.sum(case((liability, Bill.amount_due), else_=0)), 0),
        func.coalesce(func.sum(case((liability, Bill.amount_received), else_=0)), 0),
        func.coalesce(func.sum(case((refund, Bill.amount_due), else_=0)), 0),
        func.coalesce(func.sum(case((refund, Bill.amount_received), else_=0)), 0),
        func.coalesce(func.sum(case((refund, pending), else_=0)), 0),
    ).first()
    split_keys = ("income_due", "income_received", "income_remaining", "deposit_due", "deposit_received", "refund_due", "refund_received", "refund_remaining")

    # 收款记录整页一次取回：can_void / can_refund 都要看流水，逐行去查就是每行多一条 SQL
    result = paginate(query.options(selectinload(Bill.payments)).order_by(Bill.due_date.desc(), Bill.id.desc()), page, page_size)
    reopenable = refund_adjustment.settled_refunds_with_deductions(db, result["items"])
    is_admin = user.role == "admin"
    result["items"] = [
        {
            **_serialize(b, limit),
            "can_raise_settled_refund": b.id in reopenable,
            # 改金额入口放给谁（all / admin / none），口径归 refund_adjustment，前端不重推
            "amount_edit": refund_adjustment.amount_edit_policy(b, b.id in reopenable),
            # 作废与普通退款都只给管理员（ADR-0007）；会被拒的按钮不摆出来。
            # 护栏各只有一份：bill_service._void_refusal、payment_service.refundable_receipts
            "can_void": is_admin and bill_service.can_void(db, b, has_history=bool(b.payments)),
            "can_refund": is_admin and b.amount_received > 0 and payment_service.has_refundable_receipt(b),
        }
        for b in result["items"]
    ]
    result["summary"] = {
        **dict(zip(split_keys, (float(q2(value or 0)) for value in split))),
        "total_due": float(total_due),
        "total_received": float(total_received),
        "count": total_count,
        "status_counts": status_counts,
    }
    return ok(result)


@generate_router.post("/generate")
def generate(
    body: BillGenerateIn,
    request: Request,
    db: Session = Depends(get_db),
    clock: Clock = Depends(get_clock),
    user=Depends(require_admin),
):
    # 并发生成同账期：bill 表上没有 (合同, 账期, 类型) 唯一约束，以前这里「IntegrityError
    # 视为幂等」的兜底永远接不到。现在由 generate_bills 对待出账合同行加锁串行化，
    # 后到者在锁内看到前者已建的账单、按幂等跳过，返回 created_count=0。
    #
    # 状态推进 + 出账整体放在合同写入互斥锁里（U-10）：两者对 lease 行的加锁顺序不同，
    # 并发时曾互相死锁 1213 → 500。签约 / 续约 / 退租等合同写入口同在这把锁里（G2）；
    # 锁外的 1213 / 1205 有限次重试也由 run_lease_write 统一兜（出账幂等，重来一次即可）。
    def work():
        sync_lease_status(db, clock=clock, force=True, commit=False)
        db.flush()
        new_round(db)
        result = generate_bills(db, body.period, commit=False)
        log_op(db, user.id, GENERATE_LOG_MODULE, GENERATE_LOG_ACTION, result, ip=client_ip(request))
        db.commit()
        return result

    summary = run_lease_write(
        db, work,
        busy_message="另一项出账或合同状态更新正在进行，请稍后重试", busy_code=BILL_GENERATE_BUSY,
    )
    return ok(summary)


@router.post("")
def create_bill_manual(body: BillCreateIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    return run_lease_write(db, lambda: _create_bill_manual(body, request, db, user))


def _create_bill_manual(body: BillCreateIn, request: Request, db: Session, user):
    lease = db.get(Lease, body.lease_id)
    if lease is None:
        raise AppError(404, "合同不存在", LEASE_NOT_FOUND)
    # 先舍入到分再判 > 0（U-18，口径在 charges.positive_q2）：0.004 舍成 0.00，会建出 0 元待收单
    amount = positive_q2(body.amount_due)
    if amount is None:
        raise AppError(400, "金额必须大于 0（按分舍入后）", AMOUNT_INVALID)
    bill = create_bill(
        db,
        lease,
        body.type,
        body.period or body.due_date.strftime("%Y-%m"),
        # 手工单的费用行项目名由 bill_kind 决定（MANUAL_CHARGE_KEYS），不再在路由里
        # 写一遍「哪几种类型用自己的名字、其余归其他」——加一种手工类型要改路由。
        Charges.single(
            body.type if body.type in bill_kind.MANUAL_CHARGE_KEYS else "other",
            amount,
        ),
        body.due_date,
        remark=body.remark,
    )
    log_op(db, user.id, "账单", "手工新增", {"bill_no": bill.bill_no, "amount": float(amount)}, ip=client_ip(request))
    db.commit()
    db.refresh(bill)
    data = _serialize(bill, overdue_limit(db))
    # 退租结算之后开的手工单不参与押金抵扣（只有退租前开的才抵，CONTEXT「押金抵扣」），会作为欠款
    # 单独追缴。放行但说清楚：发现损坏想从押金里扣，该走「押金退还单改额」（退租后追加扣款，B-05）
    if occupancy.checked_out(lease):
        data["warning"] = "合同已退租结算，这张单不会从押金里扣，会作为欠款单独追缴；要从押金多扣，请管理员调低押金退还单（退租后追加扣款）"
    return ok(data)


@router.put("/{bill_id}")
def update_bill(bill_id: int, body: BillUpdateIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """改账单：应收金额、应缴日、备注。规则全在 `refund_adjustment.edit_bill`（D2 / D4 / ADR-0007）。

    行锁内调用：与收款（payment_service 同样锁账单）互斥，否则改额与一笔收款并发时，
    按旧的已收改完，已收就可能超过新应收。
    """
    # 退还单改额会开追加扣款、改变续约链可继承的押金，与合同结算同属一个写入流程。
    return run_lease_write(db, lambda: _update_bill(bill_id, body, request, db, user))


def _update_bill(bill_id: int, body: BillUpdateIn, request: Request, db: Session, user):
    bill = lock_bill(db, bill_id)
    before = {"amount_due": float(bill.amount_due), "due_date": str(bill.due_date), "remark": bill.remark}
    adjustment = refund_adjustment.edit_bill(
        db, bill, amount_due=body.amount_due, due_date=body.due_date, remark=body.remark,
        role=user.role, operator_id=user.id,
    )
    log_op(
        db,
        user.id,
        "账单",
        "修改",
        {
            "bill_no": bill.bill_no,
            "before": before,
            "after": {"amount_due": float(bill.amount_due), "due_date": str(bill.due_date), "remark": bill.remark},
            **({"deduction_bill": adjustment["deduction_bill"]} if adjustment.get("deduction_bill") else {}),
            **({"undone_bills": adjustment["undone_bills"]} if adjustment.get("undone_bills") else {}),
        },
        ip=client_ip(request),
    )
    db.commit()
    data = _serialize(bill, overdue_limit(db))
    if bill_kind.is_refund(bill.type):
        # 押金退还单改低时开出的追加扣款单（没开为 null）与改高时撤销的扣款单号
        data["deduction_bill"] = adjustment.get("deduction_bill")
        data["undone_bills"] = adjustment.get("undone_bills", [])
    return ok(data)


@router.post("/{bill_id}/void")
def void_bill(bill_id: int, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    bill = bill_service.void_bill(db, bill_id, operator_id=user.id, ip=client_ip(request))
    db.commit()
    return ok(_serialize(bill, overdue_limit(db)))


@router.get("/export")
def export_bills(
    period: str | None = None,
    status: str | None = None,
    type: str | None = None,
    courtyard_id: int | None = None,
    room_id: int | None = None,
    lease_id: int | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    limit = overdue_limit(db)
    query = _filtered_query(db, period, status, type, courtyard_id, room_id, lease_id, keyword, limit=limit)
    # 导出条数上限：命中上限时把真实总数写进响应头，别让一份缺行的文件看起来完整
    total_count = query.order_by(None).count()
    bills = query.order_by(Bill.due_date.desc(), Bill.id.desc()).limit(5000).all()

    wb = Workbook()
    ws = wb.active
    ws.title = "账单"
    ws.append(["账单编号", "院落", "房间", "租客", "类型", "账期", "应收金额", "已收金额", "状态", "应缴日", "收款时间", "备注"])
    for b in bills:
        room = b.room
        lease = b.lease
        tenant = lease.tenant if lease else None
        eff = effective_status(b, limit)
        # 院落/房间/租客/备注是自由文本（导入还能让外部 Excel 的内容直接进库），
        # 以 = 开头会被 openpyxl 写成公式、打开文件即执行——统一过 safe_excel_text
        ws.append(
            [
                safe_excel_text(b.bill_no),
                safe_excel_text(room.courtyard.name if room and room.courtyard else ""),
                safe_excel_text(room.room_no if room else ""),
                safe_excel_text(tenant.name if tenant else ""),
                bill_kind.label_of(b),
                b.period or "",
                float(b.amount_due),
                float(b.amount_received),
                # 与列表同一个标签函数：押金退还单是「待退 / 部分已退 / 已退」，不是「已收」（U-25）
                status_label(b, eff),
                str(b.due_date),
                str(b.paid_at) if b.paid_at else "",
                safe_excel_text(b.remark or ""),
            ]
        )
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"bills_{period or today().isoformat()}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
            "X-Total-Count": str(total_count),
            "X-Exported-Count": str(len(bills)),
        },
    )


@router.get("/{bill_id}")
def bill_detail(bill_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    bill = (
        db.query(Bill)
        .options(
            joinedload(Bill.room),
            joinedload(Bill.room).joinedload(Room.courtyard),
            joinedload(Bill.lease).joinedload(Lease.tenant),
        )
        .filter(Bill.id == bill_id)
        .first()
    )
    if bill is None:
        raise AppError(404, "账单不存在", BILL_NOT_FOUND)
    data = _serialize(bill, overdue_limit(db))
    refundable = refundable_receipts(bill) if user.role == "admin" else {}
    data["payments"] = [
        {
            "id": p.id,
            "amount": float(p.amount),
            "direction": p.direction or "in",
            "pay_method": p.pay_method,
            "pay_method_label": PAY_METHOD_LABELS.get(p.pay_method, p.pay_method),
            "paid_at": str(p.paid_at),
            "voucher_no": p.voucher_no,
            "remark": p.remark,
            "refund_of_payment_id": p.refund_of_payment_id,
            "refund_effect": p.refund_effect,
            "flow_kind": p.flow_kind,
            "refundable_amount": float(refundable[p.id]) if p.id in refundable else None,
        }
        for p in bill.payments
    ]
    # 收齐承载单后本月读数与水费锁定：收款弹窗据此在「这次收齐」前提醒先抄表
    data["utility_missing"] = utility_billing.missing_before_settle(db, bill)
    return ok(data)


def _payment_log(db: Session, user_id: int, action: str, method: str, ip: str | None):
    """收退款的操作日志：交给 payment_service 在流水提交前写，和流水同一个事务（B-07）。"""
    def write(bill, record):
        detail = {"bill_no": bill.bill_no, "amount": float(record.amount), "method": method, "voucher_no": record.voucher_no}
        if record.refund_of_payment_id is not None:
            detail.update(refund_of_payment_id=record.refund_of_payment_id, refund_effect=record.refund_effect, remark=record.remark)
        log_op(db, user_id, "收款", action, detail, ip=ip)
    return write


@router.post("/{bill_id}/pay")
def pay(bill_id: int, body: PayIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """登记收款。账务规则（幂等/行锁/校验/状态推进）单点在 payment_service。"""
    bill, record, duplicated = payment_service.receive(
        db,
        bill_id=bill_id,
        amount=body.amount,
        pay_method=body.pay_method,
        paid_at=body.paid_at,
        operator_id=user.id,
        idempotency_key=body.idempotency_key,
        remark=body.remark,
        before_commit=_payment_log(db, user.id, "登记收款", body.pay_method, client_ip(request)),
    )
    result = {
        "bill": _serialize(bill, overdue_limit(db)),
        "payment": {"id": record.id, "amount": float(record.amount), "voucher_no": record.voucher_no, "remark": record.remark},
    }
    if duplicated:
        result["duplicated"] = True
    return ok(result)


@router.post("/{bill_id}/refund")
def refund(bill_id: int, body: RefundIn, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    """登记押金退还：把退给租客的钱记成一笔 out 方向的流水并核销退款单。

    仅管理员可操作（ADR 0007）：退款是钱出，金额大频率低，错了直接是资金损失；
    房管员日常的收款（钱进）不受影响。amount 缺省按待退金额全额退还。
    """
    bill, record, duplicated = payment_service.refund(
        db,
        bill_id=bill_id,
        amount=body.amount,
        pay_method=body.pay_method,
        paid_at=body.paid_at,
        operator_id=user.id,
        idempotency_key=body.idempotency_key,
        remark=body.remark,
        before_commit=_payment_log(db, user.id, "登记退款", body.pay_method, client_ip(request)),
    )
    result = {
        "bill": _serialize(bill, overdue_limit(db)),
        "payment": {"id": record.id, "amount": float(record.amount), "voucher_no": record.voucher_no, "remark": record.remark},
    }
    if duplicated:
        result["duplicated"] = True
    return ok(result)


@router.post("/{bill_id}/payments/{payment_id}/refund")
def ordinary_refund(bill_id: int, payment_id: int, body: OrdinaryRefundIn, request: Request,
                    db: Session = Depends(get_db), user=Depends(require_admin)):
    bill, record, duplicated = run_lease_write(db, lambda: payment_service.refund_receipt(
        db, bill_id=bill_id, source_payment_id=payment_id, amount=body.amount, effect=body.effect,
        pay_method=body.pay_method, paid_at=body.paid_at, operator_id=user.id,
        idempotency_key=body.idempotency_key, remark=body.remark,
        before_commit=_payment_log(db, user.id, "登记普通退款", body.pay_method, client_ip(request)),
    ))
    return ok({
        "bill": _serialize(bill, overdue_limit(db)),
        "payment": {"id": record.id, "amount": float(record.amount), "direction": record.direction,
                    "voucher_no": record.voucher_no, "refund_of_payment_id": record.refund_of_payment_id,
                    "refund_effect": record.refund_effect},
        "duplicated": duplicated,
    })
