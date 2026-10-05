import io
from datetime import date
from decimal import Decimal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session, aliased, joinedload

from ...core.database import get_db
from ...core.errors import (
    AppError,
    ADMIN_REQUIRED,
    AMOUNT_INVALID,
    BILL_ALREADY_VOIDED,
    BILL_GENERATE_BUSY,
    BILL_NOT_FOUND,
    BILL_ONLY_UNPAID_EDITABLE,
    BILL_VOID_HAS_PAYMENTS,
    LEASE_NOT_FOUND,
    REFUND_BILL_VOID_FORBIDDEN,
)
from ...core.deps import get_clock, get_current_user, require_admin
from ...domain import bill_kind, enums, overdue
from ...domain.charges import Charges, positive_q2, q2
from ...domain.clock import Clock
from ...models.models import Bill, Lease, Room, Tenant
from ...schemas.schemas import BillCreateIn, BillGenerateIn, BillUpdateIn, PayIn, RefundIn
from ...services import deposit_settlement, refund_adjustment
from ...services.bill_presentation import effective_status, serialize_bill, status_label
from ...services.bill_service import GENERATE_LOG_ACTION, GENERATE_LOG_MODULE, create_bill, generate_bills
from ...services.settings import overdue_limit
from ...services.payment_service import lock_bill, register_payment
from ...core.response import ok, paginate
from ...services.audit import client_ip, log_op
from ...services.lease_lifecycle import run_lease_write, sync_lease_status
from ...utils.excel import safe_excel_text
from ...utils.timez import today
from ...utils.text import LIKE_ESCAPE, like_contains

router = APIRouter(prefix="/bills", tags=["账单"])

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
    # 多缴，不是收入；直接 sum(已收) 会出现「经营已收 > 经营应收」。口径归 deposit_settlement
    capped = deposit_settlement.capped_received()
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

    result = paginate(query.order_by(Bill.due_date.desc(), Bill.id.desc()), page, page_size)
    result["items"] = [_serialize(b, limit) for b in result["items"]]
    result["summary"] = {
        **dict(zip(split_keys, (float(q2(value or 0)) for value in split))),
        "total_due": float(total_due),
        "total_received": float(total_received),
        "count": total_count,
        "status_counts": status_counts,
    }
    return ok(result)


@router.post("/generate")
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
        sync_lease_status(db, clock=clock, force=True)
        result = generate_bills(db, body.period)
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
    db.commit()
    db.refresh(bill)
    log_op(db, user.id, "账单", "手工新增", {"bill_no": bill.bill_no, "amount": float(amount)}, ip=client_ip(request))
    db.commit()
    return ok(_serialize(bill, overdue_limit(db)))


@router.put("/{bill_id}")
def update_bill(bill_id: int, body: BillUpdateIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """改账单：应收金额、应缴日、备注。

    - **已部分收款也能改额**（D2，「收一部分、剩下抹零」）：新应收不得低于已收
      （`bill_amount_below_received`），等于已收即结清。已结清 / 已作废的单不能改额。
    - 应缴日与备注：未作废的单都能改（含已收款、已结清）。
    - 押金单与押金退还单改额仅管理员（ADR-0007）。押金退还单改低 → 差额开「退租后追加
      扣款」单并用押金抵扣，改高 → 按后进先出撤销追加扣款、不超过结算应退额
      （D4，services/refund_adjustment）。退还单改到「= 已退」结清后，只要挂着追加扣款，
      仍可改高撤销（`refund_adjustment.reopens_settled_refund`）。
    """
    # 行锁内校验：与收款（payment_service 同样锁账单）互斥，
    # 否则改额与一笔收款并发时，按旧的已收改完，已收就可能超过新应收
    bill = lock_bill(db, bill_id)
    if bill.status == "voided":
        raise AppError(400, "已作废的账单不能修改", BILL_ALREADY_VOIDED)
    # 前端保存时总会带上 amount_due（只改日期 / 备注也带原值）：与现值相同（按分）就当没改，
    # 不触发任何改额规则——否则已结清单改不了备注、房管员改不了押金单的应缴日、
    # 押金退还单会凭空走一遍追加扣款流程
    amount_changed = body.amount_due is not None and q2(body.amount_due) != q2(bill.amount_due)
    # 例外：已结清的押金退还单改高、且挂着可撤销的追加扣款（D4 撤销扣款，T2u 待确认 3）
    if (
        amount_changed
        and bill.status not in ("unpaid", "partial")
        and not refund_adjustment.reopens_settled_refund(db, bill, body.amount_due)
    ):
        raise AppError(400, "已结清的账单不能修改金额", BILL_ONLY_UNPAID_EDITABLE)
    # 押金与押金退还的金额是押金负债本身：退还单的金额决定退给租客多少钱（钱出），
    # 押金单的金额决定退租时要退多少——两者改额都按「退款仅管理员」处理（ADR-0007）。
    # 改应缴日与备注不动钱，房管员照常可改。
    if amount_changed and bill.type in bill_kind.DEPOSIT_CODES and user.role != "admin":
        raise AppError(403, "押金与押金退还单的金额只有管理员可以修改", ADMIN_REQUIRED)
    before = {"amount_due": float(bill.amount_due), "due_date": str(bill.due_date), "remark": bill.remark}
    adjustment: dict = {}
    if amount_changed:
        # 先舍入到分再判（U-18，口径在 charges.positive_q2）：0.004 会被舍成 0.00
        if bill_kind.is_refund(bill.type):
            # 押金退还单可以改到 0（决定 B）：全部扣下，差额照常开「退租后追加扣款」
            adjustment = refund_adjustment.adjust_refund_bill(db, bill, q2(body.amount_due), user.id)
        elif (amount := positive_q2(body.amount_due)) is None:
            raise AppError(400, "金额必须大于 0（按分舍入后）", AMOUNT_INVALID)
        else:
            refund_adjustment.check_not_below_received(bill, amount)
            # 调低记 discount、调高记 surcharge：后续抄表只重算水电行，调整不会被冲掉
            Charges.of(bill).adjust_total_to(amount).apply_to(bill)
            refund_adjustment.settle_status(bill)
    if body.due_date is not None:
        bill.due_date = body.due_date
    if body.remark is not None:
        bill.remark = body.remark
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
    # 行锁内判「没有收款」：与并发收款互斥，避免作废一张刚收到钱的账单
    bill = lock_bill(db, bill_id)
    if bill.status == "voided":
        raise AppError(400, "账单已作废", BILL_ALREADY_VOIDED)
    if bill_kind.is_refund(bill.type):
        # 决定 B：作废会让押金滞留在「在手」、不转收入、没有单据（BUG-NEW-02），一律走改额
        raise AppError(
            400, "押金退还单不能作废，如需扣下押金请改额（改到 0 即全部扣下）", REFUND_BILL_VOID_FORBIDDEN
        )
    if bill.amount_received > 0:
        raise AppError(400, "该账单已有收款记录，不能作废", BILL_VOID_HAS_PAYMENTS)
    bill.status = "voided"
    log_op(db, user.id, "账单", "作废", {"bill_no": bill.bill_no, "amount": float(bill.amount_due)}, ip=client_ip(request))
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
        }
        for p in bill.payments
    ]
    return ok(data)


@router.post("/{bill_id}/pay")
def pay(bill_id: int, body: PayIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """登记收款。账务规则（幂等/行锁/校验/状态推进）单点在 payment_service。"""
    bill, record, duplicated = register_payment(
        db,
        bill_id=bill_id,
        amount=body.amount,
        pay_method=body.pay_method,
        paid_at=body.paid_at,
        operator_id=user.id,
        direction="in",
        idempotency_key=body.idempotency_key,
        remark=body.remark,
        client=True,
    )
    if not duplicated:
        log_op(
            db,
            user.id,
            "收款",
            "登记收款",
            {"bill_no": bill.bill_no, "amount": float(record.amount), "method": body.pay_method, "voucher_no": record.voucher_no},
            ip=client_ip(request),
        )
        db.commit()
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
    bill, record, duplicated = register_payment(
        db,
        bill_id=bill_id,
        amount=body.amount,
        pay_method=body.pay_method,
        paid_at=body.paid_at,
        operator_id=user.id,
        direction="out",
        idempotency_key=body.idempotency_key,
        remark=body.remark,
        client=True,
    )
    if not duplicated:
        log_op(
            db,
            user.id,
            "收款",
            "登记退款",
            {"bill_no": bill.bill_no, "amount": float(record.amount), "method": body.pay_method, "voucher_no": record.voucher_no},
            ip=client_ip(request),
        )
        db.commit()
    result = {
        "bill": _serialize(bill, overdue_limit(db)),
        "payment": {"id": record.id, "amount": float(record.amount), "voucher_no": record.voucher_no, "remark": record.remark},
    }
    if duplicated:
        result["duplicated"] = True
    return ok(result)
