from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.errors import (
    AppError,
    LEASE_DATE_INVALID,
    LEASE_NOT_FOUND,
    LEASE_NOT_PENDING,
    LEASE_TERMINATED_NO_EDIT,
    ROOM_NOT_FOUND,
    TENANT_DUPLICATE_ID_CARD,
    TENANT_NOT_FOUND,
    TENANT_REQUIRED,
)
from ...core.deps import get_clock, get_current_user
from ...domain import bill_kind, enums, overdue
from ...domain import occupancy as occupancy_rules
from ...domain.charges import Charges, q2
from ...domain.clock import Clock
from ...models.models import Bill, Lease, Room, Tenant
from ...schemas.schemas import CheckoutIn, LeaseCreateIn, LeasePatchIn, RenewIn
from ...services.bill_service import (
    checkout_settlement,
    create_bill,
    lease_unpaid_total,
    unit_price,
)
from ...services.bill_presentation import serialize_bill
from ...services.settings import reminder_days
from ...services import deposit_settlement
from ...services.deposit_settlement import breakdown as deposit_breakdown
from ...services.deposit_settlement import index as deposit_index
from ...services.settings import overdue_limit
from ...core.response import ok, paginate
from ...services.audit import client_ip, log_op
from ...services import lease_creation
from ...services.lease_lifecycle import run_lease_write, sync_lease_status
from ...services.occupancy import sync_rooms
from ...utils.crypto import decrypt_text, digest, encrypt_text, mask_id_card
from ...utils.timez import now, today
from ...utils.text import LIKE_ESCAPE, like_contains

router = APIRouter(prefix="/leases", tags=["合同"])


def _serialize(lease: Lease, unpaid: float | None = None, deposits: dict | None = None) -> dict:
    """`deposits` 是 deposit_settlement 的分栏实收 {房屋押金, 电费押金}（含接续继承）。

    deposit_paid 语义不变 = 房屋押金实收；electric_deposit_paid = 电费押金实收；
    deposit_total_paid = 两者之和，退租按它结算（ADR-0010）。
    """
    room = lease.room
    house_paid = electric_paid = None
    if deposits is not None:
        house_paid = float(deposits[deposit_settlement.HOUSE_LINE])
        electric_paid = float(deposits[deposit_settlement.ELECTRIC_LINE])
    courtyard = room.courtyard if room else None
    tenant = lease.tenant
    return {
        "id": lease.id,
        "lease_no": lease.lease_no,
        "room_id": lease.room_id,
        "tenant_id": lease.tenant_id,
        "room_no": room.room_no if room else None,
        "courtyard_id": room.courtyard_id if room else None,
        "courtyard_name": courtyard.name if courtyard else None,
        "tenant_name": tenant.name if tenant else None,
        "tenant_phone": tenant.phone if tenant else None,
        "start_date": str(lease.start_date),
        "end_date": str(lease.end_date),
        "rent_price": float(lease.rent_price),
        "water_price": float(unit_price(room, "water")) if room else None,
        "electric_price": float(unit_price(room, "electric")) if room else None,
        "deposit": float(lease.deposit),
        "deposit_paid": house_paid,
        # null = 功能上线前的老合同、尚未约定电费押金（补开候选）
        "electric_deposit": float(lease.electric_deposit) if lease.electric_deposit is not None else None,
        "electric_deposit_paid": electric_paid,
        "deposit_total_paid": (
            float(q2(Decimal(str(house_paid)) + Decimal(str(electric_paid)))) if deposits is not None else None
        ),
        "adults": lease.adults,
        "children": lease.children,
        "payment_cycle": lease.payment_cycle,
        "payment_cycle_label": enums.PAY_CYCLE.get(lease.payment_cycle, lease.payment_cycle),
        "payment_day": lease.payment_day,
        "status": lease.status,
        "sign_date": str(lease.sign_date or ""),
        "checkout_date": str(lease.checkout_date or ""),
        "contract_files": lease.contract_files or [],
        "remark": lease.remark,
        "created_at": str(lease.created_at or ""),
        "unpaid_amount": unpaid,
    }


def _unpaid_map(db: Session, lease_ids: list[int]) -> dict[int, float]:
    if not lease_ids:
        return {}
    rows = (
        db.query(Bill.lease_id, func.coalesce(func.sum(Bill.amount_due - Bill.amount_received), 0))
        .filter(
            Bill.lease_id.in_(lease_ids),
            Bill.status.in_(overdue.UNSETTLED),
            Bill.type.notin_(bill_kind.REFUND_CODES),
        )
        .group_by(Bill.lease_id)
        .all()
    )
    return {lease_id: float(total) for lease_id, total in rows}


@router.get("")
def list_leases(
    page: int = 1,
    page_size: int = 20,
    status: str | None = None,
    courtyard_id: int | None = None,
    room_id: int | None = None,
    keyword: str | None = None,
    # 上限 10 年：超大天数会让 today + timedelta 溢出成 500
    expiring_within: int | None = Query(default=None, ge=1, le=3650),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    query = (
        db.query(Lease)
        .options(joinedload(Lease.room), joinedload(Lease.room).joinedload(Room.courtyard), joinedload(Lease.tenant))
    )
    if courtyard_id:
        query = query.filter(Lease.room.has(Room.courtyard_id == courtyard_id))
    if room_id:
        query = query.filter(Lease.room_id == room_id)
    if keyword:
        like = like_contains(keyword)  # % _ 按字面量匹配（U-27）
        query = query.outerjoin(Tenant, Tenant.id == Lease.tenant_id).filter(
            Lease.lease_no.like(like, escape=LIKE_ESCAPE) | Tenant.name.like(like, escape=LIKE_ESCAPE) | Tenant.phone.like(like, escape=LIKE_ESCAPE) | Lease.room.has(Room.room_no.like(like, escape=LIKE_ESCAPE))
        )
    if expiring_within:
        today_ = today()
        query = query.filter(
            Lease.status.in_(["active", "expiring"]),
            Lease.end_date >= today_,
            Lease.end_date <= today_ + timedelta(days=expiring_within),
        )
    status_counts = {code: 0 for code in enums.LEASE_STATUS}
    status_counts.update({code: int(count) for code, count in query.with_entities(Lease.status, func.count(Lease.id)).group_by(Lease.status).all()})
    # 「全部」Tab：与列表同一组筛选（不含 status），各状态之和
    status_counts[""] = sum(status_counts.values())
    if status:
        query = query.filter(Lease.status == status)
    query = query.order_by(Lease.id.desc())
    result = paginate(query, page, page_size)
    items = result["items"]
    unpaid = _unpaid_map(db, [l.id for l in items])
    # 实收押金按接续链查（口径在 deposit_settlement），一次索引回答整页，
    # 逐份调 held() 会把索引重复建 page_size 次
    deposits = deposit_index(db)
    result["items"] = [
        _serialize(l, unpaid.get(l.id, 0.0), deposits.breakdown(l)) for l in items
    ]
    result["summary"] = {"status_counts": status_counts, "reminder_days": reminder_days(db)}
    return ok(result)


@router.post("")
def create_lease(body: LeaseCreateIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if body.start_date >= body.end_date:
        raise AppError(400, "合同结束日期必须晚于开始日期", LEASE_DATE_INVALID)
    if not body.tenant_id and not body.new_tenant:
        raise AppError(400, "请选择已有租客或填写新租客信息", TENANT_REQUIRED)
    # 写合同的入口在合同写入锁里串行（G2 / BUG-NEW-01：两个互不相干的签约曾互相死锁 1213 → 500），
    # 锁外 1213 / 1205 有限次重试；整段（含建租客、提交）在锁内，重试时从头再来
    return ok(run_lease_write(db, lambda: _sign(body, request, db, user)))


def _sign(body: LeaseCreateIn, request: Request, db: Session, user) -> dict:
    room = db.get(Room, body.room_id)
    if room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)

    # 新租客与合同在同一事务内创建：签约校验没过就整体回滚，不会留下孤儿租客档案
    created_tenant = False
    if body.tenant_id:
        tenant = db.get(Tenant, body.tenant_id)
        if tenant is None:
            raise AppError(404, "租客不存在", TENANT_NOT_FOUND)
    else:
        payload = body.new_tenant
        card_hash = digest(payload.id_card_no)
        if card_hash:
            dup = db.query(Tenant).filter(Tenant.id_card_hash == card_hash).first()
            if dup is not None:
                raise AppError(400, f"该身份证号已存在租客档案「{dup.name}」，请直接选择老租客", TENANT_DUPLICATE_ID_CARD)
        tenant = Tenant(**payload.model_dump(exclude={"id_card_no"}))
        tenant.id_card_no = encrypt_text(payload.id_card_no)
        tenant.id_card_hash = card_hash
        db.add(tenant)
        try:
            db.flush()
        except IntegrityError:
            # 并发签约撞 id_card_hash 唯一索引（uk_tenant_id_card）：查重预检与插入
            # 之间有竞态窗口，与 tenants.py 建档同款兜底。回滚连同本事务里已建的
            # 租客一起清掉，不留孤儿档案。
            db.rollback()
            raise AppError(400, "该身份证号已存在租客档案，请直接选择老租客", TENANT_DUPLICATE_ID_CARD)
        created_tenant = True

    # 签约规则本身在 lease_creation 里：可出租判定、黑名单、行锁、两段重叠查询、
    # 初始状态、房态派生、押金账单。Excel 批量导入走同一个函数，不再是第二份实现。
    # 本路由负责事务边界：校验没过要连同刚建的租客一起回滚，不留孤儿档案。
    try:
        lease = lease_creation.create_lease(
            db,
            room=room,
            tenant=tenant,
            start_date=body.start_date,
            end_date=body.end_date,
            rent_price=body.rent_price,
            deposit=body.deposit,
            payment_cycle=body.payment_cycle,
            payment_day=body.payment_day,
            fixed_fees=body.fixed_fees,
            sign_date=body.sign_date,
            contract_files=body.contract_files,
            remark=body.remark,
            force=body.force,
            electric_deposit=body.electric_deposit,
            adults=body.adults,
            children=body.children,
            initial_electric_reading=body.initial_electric_reading,
            operator_id=user.id,
        )
    except AppError:
        db.rollback()
        raise

    db.commit()
    db.refresh(lease)
    log_op(
        db,
        user.id,
        "合同",
        "新签",
        {
            "id": lease.id,
            "lease_no": lease.lease_no,
            "room_no": room.room_no,
            "tenant": tenant.name,
            "new_tenant": created_tenant,
            "initial_electric_reading": (
                float(body.initial_electric_reading) if body.initial_electric_reading is not None else None
            ),
        },
        ip=client_ip(request),
    )
    db.commit()
    return _serialize(lease, float(lease_unpaid_total(db, lease.id)), deposit_breakdown(db, lease))


@router.get("/{lease_id}")
def lease_detail(lease_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    lease = (
        db.query(Lease)
        .options(
            joinedload(Lease.room).joinedload(Room.courtyard),
            joinedload(Lease.tenant),
        )
        .filter(Lease.id == lease_id)
        .first()
    )
    if lease is None:
        raise AppError(404, "合同不存在", LEASE_NOT_FOUND)
    data = _serialize(lease, float(lease_unpaid_total(db, lease.id)), deposit_breakdown(db, lease))
    tenant = lease.tenant
    if tenant:
        decrypted = decrypt_text(tenant.id_card_no)
        data["tenant"] = {
            "id": tenant.id,
            "name": tenant.name,
            "phone": tenant.phone,
            "gender": tenant.gender,
            # 证件号一律脱敏，需要原文走 /tenants/{id}?reveal=1（管理员且留痕）
            "id_card_masked": mask_id_card(decrypted),
            "emergency_contact": tenant.emergency_contact,
            "occupation": tenant.occupation,
            "is_blacklist": bool(tenant.is_blacklist),
        }
    bill_limit = overdue_limit(db)
    bills = (
        db.query(Bill)
        .options(
            joinedload(Bill.room).joinedload(Room.courtyard),
            joinedload(Bill.lease).joinedload(Lease.tenant),
        )
        .filter(Bill.lease_id == lease.id)
        .order_by(Bill.id.desc())
        .all()
    )
    data["bills"] = [serialize_bill(b, bill_limit) for b in bills]
    return ok(data)


@router.post("/{lease_id}/renew")
def renew_lease(lease_id: int, body: RenewIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    # 续约规则（行锁、接续幂等、房间/租客重叠、初始状态、原合同收口、押金差额）
    # 在 lease_creation 里，与签约同一组规则；本路由只管事务边界与留痕。
    # 与签约同在合同写入锁里（G2 / BUG-NEW-01）
    return ok(run_lease_write(db, lambda: _renew(lease_id, body, request, db, user)))


def _renew(lease_id: int, body: RenewIn, request: Request, db: Session, user) -> dict:
    try:
        lease, new_lease = lease_creation.create_renewal(
            db,
            lease_id=lease_id,
            end_date=body.end_date,
            rent_price=body.rent_price,
            deposit=body.deposit,
            payment_cycle=body.payment_cycle,
            payment_day=body.payment_day,
            fixed_fees=body.fixed_fees,
            remark=body.remark,
            electric_deposit=body.electric_deposit,
            adults=body.adults,
            children=body.children,
        )
    except AppError:
        db.rollback()
        raise
    db.commit()
    db.refresh(new_lease)
    log_op(
        db,
        user.id,
        "合同",
        "续约",
        {"old": lease.lease_no, "new": new_lease.lease_no, "end_date": str(body.end_date)},
        ip=client_ip(request),
    )
    db.commit()
    return _serialize(new_lease, float(lease_unpaid_total(db, new_lease.id)), deposit_breakdown(db, new_lease))


@router.patch("/{lease_id}")
def patch_lease(lease_id: int, body: LeasePatchIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """改入住人数（水费按人计时抄表页按它预填，ADR-0010）。已退租的合同不能改。

    只改人数，不动已录的水费：已录的按当时人数算，调人数影响的是之后的预填。
    """
    lease = db.query(Lease).filter(Lease.id == lease_id).with_for_update().first()
    if lease is None:
        raise AppError(404, "合同不存在", LEASE_NOT_FOUND)
    if lease.status == "terminated":
        raise AppError(400, "已退租的合同不能修改", LEASE_TERMINATED_NO_EDIT)
    old = {"adults": lease.adults, "children": lease.children}
    if body.adults is not None:
        lease.adults = body.adults
    if body.children is not None:
        lease.children = body.children
    log_op(
        db, user.id, "合同", "修改入住人数",
        {"lease_no": lease.lease_no, "old": old, "new": {"adults": lease.adults, "children": lease.children}},
        ip=client_ip(request),
    )
    db.commit()
    db.refresh(lease)
    return ok(_serialize(lease, float(lease_unpaid_total(db, lease.id)), deposit_breakdown(db, lease)))


@router.post("/{lease_id}/cancel")
def cancel_lease(lease_id: int, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """取消未生效的合同（误签/选错房）：作废未收款账单、终止合同、释放房间。

    合同从未生效，它名下的**所有**未收款账单都作废——不只是押金单：出过账的租金单
    留着会在下个月进逾期追缴一份不存在的租约。

    已收的钱一律退回，不拒绝取消：收款流水没有冲正入口，拒绝等于让这份合同卡在
    「取消不了、起租前也退租不了」。已收押金按押金退还；已收的租金等其他款项按
    「多缴」并入同一张押金退还单（`detail.overpaid`，口径归 deposit_settlement），
    对应账单应收调到 0。钱出仍由管理员在押金退还单上登记（ADR-0007）。
    已生效/已到期的合同不能「取消」，请走退租结算。

    并发：合同与账单都在行锁内取，和收款（payment_service 锁账单）互斥——锁内看到的
    已收金额才是作废/退款判断的依据。与签约 / 续约 / 退租同在合同写入锁里（G2）。
    """
    return ok(run_lease_write(db, lambda: _cancel(lease_id, request, db, user)))


def _cancel(lease_id: int, request: Request, db: Session, user) -> dict:
    lease = db.query(Lease).filter(Lease.id == lease_id).with_for_update().first()
    if lease is None:
        raise AppError(404, "合同不存在", LEASE_NOT_FOUND)
    if lease.status != "pending":
        raise AppError(400, "只有未生效的合同可以取消，已生效的请走退租结算", LEASE_NOT_PENDING)

    today_ = today()
    deposit_received = Decimal("0")
    overpaid = Decimal("0")
    bills = (
        db.query(Bill)
        .filter(Bill.lease_id == lease.id, Bill.status != "voided")
        .order_by(Bill.id)
        .with_for_update()
        .all()
    )
    for bill in bills:
        if bill_kind.is_refund(bill.type):
            continue
        received = q2(bill.amount_received)
        if received <= 0:
            bill.status = "voided"
            bill.remark = lease_creation.append_remark(bill.remark, "合同取消作废")
            continue
        old_total = q2(bill.amount_due)
        if bill.type == bill_kind.DEPOSIT_CODE:
            # 押金（房屋押金与电费押金同为押金类账单，ADR-0010）收多少退多少：未收的部分不再追缴
            deposit_received = q2(deposit_received + received)
            target = received
        else:
            # 合同没生效，这笔钱不是收入，全额作为多缴退回
            overpaid = q2(overpaid + received)
            target = Decimal("0")
        Charges.of(bill).adjust_total_to(target).apply_to(bill)
        bill.status = "paid"
        bill.paid_at = bill.paid_at or now()
        if q2(bill.amount_due) != old_total:
            bill.remark = lease_creation.append_remark(bill.remark, f"合同取消：应收{old_total}→{bill.amount_due}")

    refund, refund_charges, formula = deposit_settlement.refund_plan(
        deposit_received, Decimal("0"), Decimal("0"), overpaid
    )
    if refund > 0:
        # 账期记在取消当月：取消日一定早于起租日（checkout_date），退款单不会落在
        # 「退租账期之后」被自检当成残留
        create_bill(
            db, lease, bill_kind.DEPOSIT_REFUND_CODE, today_.strftime("%Y-%m"),
            refund_charges, today_, remark=f"合同取消退还：{formula}",
        )
    lease.status = "terminated"
    # 退租日记在起租日前一天 = 从未入住（occupancy.occupied_until / 出账都按这个判断）。
    # 记成起租日会被入住率、出账当成住了 1 天
    lease.checkout_date = occupancy_rules.never_occupied_checkout(lease.start_date)
    lease.remark = lease_creation.append_remark(lease.remark, "合同取消（未生效）")
    sync_rooms(db, [lease.room_id])
    db.commit()
    db.refresh(lease)
    log_op(
        db, user.id, "合同", "取消合同",
        {"lease_no": lease.lease_no, "refund": float(refund if refund > 0 else 0), "overpaid": float(overpaid)},
        ip=client_ip(request),
    )
    db.commit()
    return _serialize(lease)


@router.post("/{lease_id}/checkout")
def checkout(
    lease_id: int,
    body: CheckoutIn,
    request: Request,
    dry_run: bool = Query(False, description="true = 退租预览：算出完整结算结果但不落库、不写日志"),
    db: Session = Depends(get_db),
    clock: Clock = Depends(get_clock),
    user=Depends(get_current_user),
):
    """退租结算；`?dry_run=true` 是退租预览（D3）。

    预览与正式退租走**同一个** `checkout_settlement`（同一套计算），预览在事务末尾整体
    回滚：不留账单、流水、读数、水费，不占单号，不写操作日志。返回结构相同，另带
    `offset_bills` / `manual_offset_bills`（前端醒目提示「以下手工账单将从押金中扣除」）。

    正式退租与预览都在合同写入锁里（G2）：退租结算改合同、开退款单、写押金抵扣流水，
    与签约 / 续约 / 出账同属写合同的入口。
    """
    return ok(run_lease_write(db, lambda: _checkout(lease_id, body, request, dry_run, db, clock, user)))


def _checkout(lease_id: int, body: CheckoutIn, request: Request, dry_run: bool, db: Session, clock: Clock, user) -> dict:
    sync_lease_status(db, clock=clock, force=True)
    lease = db.get(Lease, lease_id)
    if lease is None:
        raise AppError(404, "合同不存在", LEASE_NOT_FOUND)
    settlement = checkout_settlement(
        db,
        lease,
        body.checkout_date,
        body.compensation,
        body.electric_reading,
        user.id,
        body.remark,
        clock=clock,
        water_adults=body.water_adults,
        water_children=body.water_children,
        water_amount=body.water_amount,
        dry_run=dry_run,
    )
    if dry_run:
        return settlement
    log_op(db, user.id, "合同", "退租结算", {"lease_no": lease.lease_no, **settlement}, ip=client_ip(request))
    db.commit()
    return settlement
