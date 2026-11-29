from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.errors import (
    AppError,
    LEASE_NOT_FOUND,
    LEASE_TERMINATED_NO_EDIT,
    ROOM_NOT_FOUND,
    TENANT_NOT_FOUND,
    TENANT_REQUIRED,
)
from ...core.deps import get_clock, get_current_user
from ...domain import enums
from ...domain.clock import Clock
from ...models.models import Bill, Lease, Room, Tenant
from ...schemas.schemas import CheckoutIn, LeaseCreateIn, LeasePatchIn, RenewIn
from ...services import locks
from ...services.lease_checkout import checkout_settlement
from ...services.bill_presentation import serialize_bill
from ...services.settings import overdue_limit, reminder_days
from ...services import succession, tenant_registry
from ...core.response import ok, paginate
from ...services.audit import client_ip, log_op
from ...services import lease_creation
from ...services.lease_lifecycle import sync_lease_status
from ...services.lease_write_lock import run_lease_write
from ...services.lease_presentation import enrich_leases, lease_summary, serialize_lease
from ...utils.crypto import decrypt_text, mask_id_card
from ...utils.timez import today
from ...utils.text import LIKE_ESCAPE, like_contains

router = APIRouter(prefix="/leases", tags=["合同"])


def _full(db: Session, lease: Lease) -> dict:
    """单份合同的完整输出（详情、签约、续约、改人数的响应用同一份）。"""
    return enrich_leases(db, [lease], overdue_limit(db))[0]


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
        # 与工作台「N 天内到期」同一口径：已续约的人不会走，不算到期（所有者 succession）
        query = query.filter(*succession.needs_renewal_follow_up(today(), expiring_within))
    status_counts = {code: 0 for code in enums.LEASE_STATUS}
    status_counts.update({code: int(count) for code, count in query.with_entities(Lease.status, func.count(Lease.id)).group_by(Lease.status).all()})
    # 「全部」Tab：与列表同一组筛选（不含 status），各状态之和
    status_counts[""] = sum(status_counts.values())
    # 「N 天内到期、还没续约」：同一组筛选下要跟进续约的份数（口径归 succession，与工作台同数）
    days = reminder_days(db)
    follow_up = query.filter(*succession.needs_renewal_follow_up(today(), days)).count()
    if status:
        query = query.filter(Lease.status == status)
    query = query.order_by(Lease.id.desc())
    result = paginate(query, page, page_size)
    items = result["items"]
    # 欠缴、逾期、接续和押金沿用详情的同一读模型预取过程；空页不建立押金索引。
    result["items"] = enrich_leases(db, items, overdue_limit(db))
    result["summary"] = {"status_counts": status_counts, "reminder_days": days, "renewal_follow_up": follow_up}
    return ok(result)


@router.post("")
def create_lease(body: LeaseCreateIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    # 起止日期先后由 lease_creation.create_lease 判（B-11 删掉这里的副本）；没过会连同新建的租客一起回滚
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
        tenant = tenant_registry.create(
            db, payload.model_dump(exclude={"id_card_no"}), payload.id_card_no, hint="请直接选择老租客"
        )
        created_tenant = True

    # 签约规则本身在 lease_creation 里：可出租判定、黑名单、行锁、两段重叠查询、
    # 初始状态、房态派生、押金账单。Excel 批量导入走同一个函数，不再是第二份实现。
    # 事务边界在外层的 run_lease_write：校验没过抛 AppError，它整笔回滚，
    # 刚建的租客一起退回，不留孤儿档案。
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
    return _full(db, lease)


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
    bill_limit = overdue_limit(db)
    data = enrich_leases(db, [lease], bill_limit)[0]
    predecessor = succession.predecessor_of(db, lease)
    data["predecessor"] = lease_summary(predecessor) if predecessor is not None else None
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
        operator_id=user.id,
        adults=body.adults,
        children=body.children,
    )
    log_op(
        db,
        user.id,
        "合同",
        "续约",
        {"old": lease.lease_no, "new": new_lease.lease_no, "end_date": str(body.end_date)},
        ip=client_ip(request),
    )
    db.commit()
    db.refresh(new_lease)
    return _full(db, new_lease)


@router.patch("/{lease_id}")
def patch_lease(lease_id: int, body: LeasePatchIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """改入住人数（水费按人计时抄表页按它预填，ADR-0010）。已退租的合同不能改。

    只改人数，不动已录的水费：已录的按当时人数算，调人数影响的是之后的预填。
    """
    lease = locks.lock_lease(db, lease_id)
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
    return ok(_full(db, lease))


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
    lease = locks.lock_lease(db, lease_id)
    if lease is None:
        raise AppError(404, "合同不存在", LEASE_NOT_FOUND)
    result = lease_creation.cancel_pending(db, lease)
    log_op(
        db, user.id, "合同", "取消合同",
        {"lease_no": lease.lease_no, "refund": float(result["refund"]), "overpaid": float(result["overpaid"])},
        ip=client_ip(request),
    )
    db.commit()
    db.refresh(lease)
    return serialize_lease(lease)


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
