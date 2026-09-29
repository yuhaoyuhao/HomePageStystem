from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.errors import (
    AppError,
    LEASE_DATE_INVALID,
    LEASE_NOT_FOUND,
    LEASE_OVERLAP,
    TENANT_LEASE_OVERLAP,
    LEASE_TERMINATED_NO_RENEW,
    RENEW_DATE_INVALID,
    LEASE_NOT_PENDING,
    RENEW_DUPLICATE,
    ROOM_NOT_FOUND,
    ROOM_NOT_RENTABLE,
    TENANT_BLACKLISTED,
    TENANT_DUPLICATE_ID_CARD,
    TENANT_NOT_FOUND,
    TENANT_REQUIRED,
)
from ...core.deps import get_clock, get_current_user
from ...domain import bill_kind
from ...domain.clock import Clock
from decimal import Decimal

from ...domain.charges import Charges, q2
from ...models.models import Bill, Lease, Room, Tenant
from ...schemas.schemas import CheckoutIn, LeaseCreateIn, RenewIn
from ...services.bill_service import (
    CYCLE_LABELS,
    checkout_settlement,
    create_bill,
    create_deposit_bill,
    deposit_held,
    fixed_fee_total,
    lease_unpaid_total,
)
from ...core.response import ok, paginate
from ...domain.enums import LIVE_LEASE_STATUSES
from ...services.audit import client_ip, log_op
from ...services.lease_lifecycle import sync_lease_status
from ...services.occupancy import sync_rooms
from ...utils.crypto import decrypt_text, digest, encrypt_text, mask_id_card
from ...utils.seq import next_no
from ...utils.timez import today

router = APIRouter(prefix="/leases", tags=["合同"])


def _fixed_fees(body_fees) -> list[dict]:
    return [{"name": f.name, "amount": float(f.amount)} for f in (body_fees or [])]


def _serialize(lease: Lease, unpaid: float | None = None, deposit_paid: float | None = None) -> dict:
    room = lease.room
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
        "deposit": float(lease.deposit),
        "deposit_paid": deposit_paid,
        "payment_cycle": lease.payment_cycle,
        "payment_cycle_label": CYCLE_LABELS.get(lease.payment_cycle, lease.payment_cycle),
        "payment_day": lease.payment_day,
        "fixed_fees": lease.fixed_fees if isinstance(lease.fixed_fees, list) else [],
        "fixed_fee_total": float(fixed_fee_total(lease)),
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
            Bill.status.in_(["unpaid", "partial"]),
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
    expiring_within: int | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    query = (
        db.query(Lease)
        .options(joinedload(Lease.room), joinedload(Lease.room).joinedload(Room.courtyard), joinedload(Lease.tenant))
    )
    if status:
        query = query.filter(Lease.status == status)
    if courtyard_id:
        query = query.filter(Lease.room.has(Room.courtyard_id == courtyard_id))
    if room_id:
        query = query.filter(Lease.room_id == room_id)
    if keyword:
        like = f"%{keyword.strip()}%"
        query = query.outerjoin(Tenant, Tenant.id == Lease.tenant_id).filter(
            Lease.lease_no.like(like) | Tenant.name.like(like) | Tenant.phone.like(like)
        )
    if expiring_within:
        today_ = today()
        query = query.filter(
            Lease.status.in_(["active", "expiring"]),
            Lease.end_date >= today_,
            Lease.end_date <= today_ + timedelta(days=expiring_within),
        )
    query = query.order_by(Lease.id.desc())
    result = paginate(query, page, page_size)
    unpaid = _unpaid_map(db, [l.id for l in result["items"]])
    result["items"] = [_serialize(l, unpaid.get(l.id, 0.0)) for l in result["items"]]
    return ok(result)


@router.post("")
def create_lease(body: LeaseCreateIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if body.start_date >= body.end_date:
        raise AppError(400, "合同结束日期必须晚于开始日期", LEASE_DATE_INVALID)
    if not body.tenant_id and not body.new_tenant:
        raise AppError(400, "请选择已有租客或填写新租客信息", TENANT_REQUIRED)
    room = db.get(Room, body.room_id)
    if room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
    if room.status not in ("vacant", "booked"):
        raise AppError(400, "房间当前状态不可出租（在租/维修中/停用）", ROOM_NOT_RENTABLE)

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
        db.flush()
        created_tenant = True

    if tenant.is_blacklist and not body.force:
        db.rollback()
        raise AppError(400, "该租客在黑名单中，如确认出租请勾选“强制签约”", TENANT_BLACKLISTED)

    # 行锁串行化同房/同客的并发签约：把 check-then-insert 变成临界区，杜绝并发双订。
    # 固定先房后客的加锁顺序，避免交叉加锁死锁。
    db.query(Room).filter(Room.id == room.id).with_for_update().first()
    db.query(Tenant).filter(Tenant.id == tenant.id).with_for_update().first()

    overlap = (
        db.query(Lease)
        .filter(
            Lease.room_id == room.id,
            Lease.status.in_(LIVE_LEASE_STATUSES),
            Lease.start_date <= body.end_date,
            Lease.end_date >= body.start_date,
        )
        .first()
    )
    if overlap:
        db.rollback()
        raise AppError(400, f"该房间在所选时间段已有合同（{overlap.lease_no}），请先退租或调整日期", LEASE_OVERLAP)

    # 同一租客不能同时持有两份生效中的合同（pending/active/expiring）。
    # 到期未退租（expired）不算生效：租客换住房时允许先签新居，老房间走退租结算释放；
    # 老合同还没到期就想续，请走「续约」而不是新签。
    tenant_overlap = (
        db.query(Lease)
        .filter(
            Lease.tenant_id == tenant.id,
            Lease.status.in_(LIVE_LEASE_STATUSES),
            Lease.start_date <= body.end_date,
            Lease.end_date >= body.start_date,
        )
        .first()
    )
    if tenant_overlap:
        db.rollback()
        raise AppError(
            400,
            f"该租客已有生效中的合同（{tenant_overlap.lease_no}），同一时段不能重复签约",
            TENANT_LEASE_OVERLAP,
        )

    today_ = today()
    lease = Lease(
        lease_no=next_no(db, "HT"),
        room_id=room.id,
        tenant_id=tenant.id,
        start_date=body.start_date,
        end_date=body.end_date,
        rent_price=body.rent_price,
        deposit=body.deposit,
        payment_cycle=body.payment_cycle,
        payment_day=body.payment_day,
        fixed_fees=_fixed_fees(body.fixed_fees),
        sign_date=body.sign_date or today_,
        contract_files=body.contract_files,
        remark=body.remark,
        status="active" if body.start_date <= today_ else "pending",
    )
    db.add(lease)
    db.flush()
    sync_rooms(db, [room.id])  # 房态由合同派生，见 domain/occupancy.py
    # 押金账单：让押金和租金一样有应收/实收记录，退租时按实收金额退
    create_deposit_bill(db, lease)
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
        },
        ip=client_ip(request),
    )
    db.commit()
    return ok(_serialize(lease, float(lease_unpaid_total(db, lease.id)), float(deposit_held(db, lease))))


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
    data = _serialize(lease, float(lease_unpaid_total(db, lease.id)), float(deposit_held(db, lease)))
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
    data["bills"] = [
        {
            "id": b.id,
            "bill_no": b.bill_no,
            "type": b.type,
            "period": b.period,
            "detail": b.detail if isinstance(b.detail, dict) else None,
            "amount_due": float(b.amount_due),
            "amount_received": float(b.amount_received),
            "due_date": str(b.due_date),
            "status": b.status,
            "remark": b.remark,
        }
        for b in db.query(Bill).filter(Bill.lease_id == lease.id).order_by(Bill.id.desc()).all()
    ]
    return ok(data)


@router.post("/{lease_id}/renew")
def renew_lease(lease_id: int, body: RenewIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    lease = db.get(Lease, lease_id)
    if lease is None:
        raise AppError(404, "合同不存在", LEASE_NOT_FOUND)
    # 到期未办退租的合同同样允许续约（人没搬走，只是合同过期了）
    if lease.status not in ("pending", "active", "expiring", "expired"):
        raise AppError(400, "已退租的合同不能续约", LEASE_TERMINATED_NO_RENEW)
    if body.end_date <= lease.end_date:
        raise AppError(400, "续约结束日期必须晚于原合同结束日期", RENEW_DATE_INVALID)

    start_date = lease.end_date + timedelta(days=1)
    # 续约幂等：同房同客已存在「起租日 = 原合同结束次日」的接续合同时拒绝，
    # 否则连点两次续约会出两份并行新约，到期日双双转 active 后同账期双份租金
    successor = db.query(Lease).filter(
        Lease.room_id == lease.room_id,
        Lease.tenant_id == lease.tenant_id,
        Lease.start_date == start_date,
        Lease.status.in_(("pending", "active", "expiring", "expired")),
    ).first()
    if successor is not None:
        raise AppError(400, f"该合同已续约（{successor.lease_no}），不能重复操作", RENEW_DUPLICATE)
    today_ = today()
    fixed = _fixed_fees(body.fixed_fees) if body.fixed_fees is not None else (lease.fixed_fees or [])
    new_lease = Lease(
        lease_no=next_no(db, "HT"),
        room_id=lease.room_id,
        tenant_id=lease.tenant_id,
        start_date=start_date,
        end_date=body.end_date,
        rent_price=body.rent_price if body.rent_price is not None else lease.rent_price,
        deposit=body.deposit if body.deposit is not None else lease.deposit,
        payment_cycle=body.payment_cycle or lease.payment_cycle,
        payment_day=body.payment_day or lease.payment_day,
        fixed_fees=fixed,
        sign_date=today_,
        remark=body.remark or f"由合同 {lease.lease_no} 续约",
        status="active" if start_date <= today_ else "pending",
    )
    db.add(new_lease)
    db.flush()
    # 原合同已到期时，续约即刻生效并接管房间；押金沿用旧合同，不重复收取
    if new_lease.status == "active" and lease.status in ("active", "expiring", "expired"):
        lease.status = "terminated"
        lease.checkout_date = lease.end_date
        lease.remark = ((lease.remark or "") + f"；已由 {new_lease.lease_no} 续约接续").lstrip("；")
    sync_rooms(db, [lease.room_id])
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
    return ok(_serialize(new_lease))


@router.post("/{lease_id}/cancel")
def cancel_lease(lease_id: int, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """取消未生效的合同（误签/选错房）：作废押金单、终止合同、释放房间。

    已预收押金的，生成全额退款单走正常退款流程——钱不能凭空消失。
    已生效/已到期的合同不能「取消」，请走退租结算。
    """
    lease = db.get(Lease, lease_id)
    if lease is None:
        raise AppError(404, "合同不存在", LEASE_NOT_FOUND)
    if lease.status != "pending":
        raise AppError(400, "只有未生效的合同可以取消，已生效的请走退租结算", LEASE_NOT_PENDING)

    deposit_received = Decimal("0")
    for bill in db.query(Bill).filter(Bill.lease_id == lease.id, Bill.type == "deposit", Bill.status != "voided").all():
        if q2(bill.amount_received) > 0:
            deposit_received = q2(deposit_received + bill.amount_received)
        else:
            bill.status = "voided"
            bill.remark = ((bill.remark or "") + "；合同取消作废").lstrip("；")
    if deposit_received > 0:
        create_bill(
            db, lease, "deposit_refund", lease.start_date.strftime("%Y-%m"),
            Charges.single("deposit_refund", deposit_received), today(),
            remark=f"合同取消退还：实收押金 {deposit_received}",
        )
    lease.status = "terminated"
    lease.checkout_date = lease.start_date
    lease.remark = ((lease.remark or "") + "；合同取消（未生效）").lstrip("；")
    sync_rooms(db, [lease.room_id])
    db.commit()
    db.refresh(lease)
    log_op(db, user.id, "合同", "取消合同", {"lease_no": lease.lease_no, "refund": float(deposit_received)}, ip=client_ip(request))
    db.commit()
    return ok(_serialize(lease))


@router.post("/{lease_id}/checkout")
def checkout(
    lease_id: int,
    body: CheckoutIn,
    request: Request,
    db: Session = Depends(get_db),
    clock: Clock = Depends(get_clock),
    user=Depends(get_current_user),
):
    sync_lease_status(db, clock=clock, force=True)
    lease = db.get(Lease, lease_id)
    if lease is None:
        raise AppError(404, "合同不存在", LEASE_NOT_FOUND)
    settlement = checkout_settlement(
        db,
        lease,
        body.checkout_date,
        body.compensation,
        body.water_reading,
        body.electric_reading,
        user.id,
        body.remark,
        clock=clock,
    )
    log_op(db, user.id, "合同", "退租结算", {"lease_no": lease.lease_no, **settlement}, ip=client_ip(request))
    db.commit()
    return ok(settlement)
