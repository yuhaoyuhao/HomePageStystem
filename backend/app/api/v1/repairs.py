"""报修工单：登记 → 处理中 → 已完成，维修费用可计入成本或转为租客账单。"""
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.errors import (
    AppError,
    HANDLER_NOT_FOUND,
    REPAIR_ALREADY_CLOSED,
    REPAIR_HAS_BILL,
    REPAIR_NOT_FOUND,
    ROOM_NOT_FOUND,
)
from ...core.deps import get_current_user, require_admin
from ...models.models import Bill, Lease, RepairOrder, Room, SysUser
from ...schemas.schemas import RepairCreateIn, RepairUpdateIn
from ...domain import enums
from ...domain.charges import q2
from ...services import occupancy as occupancy_service
from ...services import repair_billing
from ...core.response import ok, paginate
from ...services.audit import client_ip, log_op
from ...services.lease_write_lock import run_lease_write
from ...utils.seq import next_no
from ...utils.timez import now
from ...utils.text import LIKE_ESCAPE, like_contains

router = APIRouter(prefix="/repairs", tags=["报修工单"])

CATEGORY_LABELS = enums.REPAIR_CATEGORY
STATUS_LABELS = enums.REPAIR_STATUS
BEARER_LABELS = enums.REPAIR_BEARER
OPEN_STATUSES = enums.OPEN_REPAIR_STATUSES


def _serialize(order: RepairOrder, room: Room | None = None, tenant_name: str | None = None) -> dict:
    room = room or order.room
    courtyard = room.courtyard if room else None
    return {
        "id": order.id,
        "order_no": order.order_no,
        "room_id": order.room_id,
        "room_no": room.room_no if room else None,
        "courtyard_id": room.courtyard_id if room else None,
        "courtyard_name": courtyard.name if courtyard else None,
        "lease_id": order.lease_id,
        "tenant_name": tenant_name,
        "category": order.category,
        "category_label": CATEGORY_LABELS.get(order.category, order.category),
        "title": order.title,
        "description": order.description,
        "images": order.images or [],
        "reporter": order.reporter,
        "status": order.status,
        "status_label": STATUS_LABELS.get(order.status, order.status),
        "handler_id": order.handler_id,
        "handler_name": order.handler_name,
        "cost": float(order.cost or 0),
        "cost_bearer": order.cost_bearer,
        "cost_bearer_label": BEARER_LABELS.get(order.cost_bearer, order.cost_bearer),
        "bill_id": order.bill_id,
        "result": order.result,
        "created_at": str(order.created_at or ""),
        "finished_at": str(order.finished_at) if order.finished_at else None,
    }


def _tenant_names(db: Session, orders: list[RepairOrder]) -> dict[int, str]:
    lease_ids = [o.lease_id for o in orders if o.lease_id]
    if not lease_ids:
        return {}
    rows = (
        db.query(Lease.id, Lease.tenant_id)
        .filter(Lease.id.in_(lease_ids))
        .all()
    )
    from ...models.models import Tenant

    tenant_ids = {t for _, t in rows}
    names = dict(db.query(Tenant.id, Tenant.name).filter(Tenant.id.in_(tenant_ids)).all()) if tenant_ids else {}
    return {lease_id: names.get(tenant_id, "") for lease_id, tenant_id in rows}


@router.get("")
def list_repairs(
    page: int = 1,
    page_size: int = 20,
    status: str | None = None,
    category: str | None = None,
    courtyard_id: int | None = None,
    room_id: int | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    def scoped(q):
        """状态以外的筛选：列表和页签计数共用这一份，筛了院落 / 房间，页签上的数字跟着变。"""
        if category:
            q = q.filter(RepairOrder.category == category)
        if room_id:
            q = q.filter(RepairOrder.room_id == room_id)
        if courtyard_id:
            q = q.filter(RepairOrder.room.has(Room.courtyard_id == courtyard_id))
        if keyword:
            like = like_contains(keyword)  # % _ 按字面量匹配（U-27）
            q = q.filter(
                RepairOrder.order_no.like(like, escape=LIKE_ESCAPE) | RepairOrder.title.like(like, escape=LIKE_ESCAPE) | RepairOrder.reporter.like(like, escape=LIKE_ESCAPE)
            )
        return q

    query = scoped(db.query(RepairOrder).options(joinedload(RepairOrder.room).joinedload(Room.courtyard)))
    if status == "open":
        query = query.filter(RepairOrder.status.in_(OPEN_STATUSES))
    elif status:
        query = query.filter(RepairOrder.status == status)

    result = paginate(query.order_by(RepairOrder.id.desc()), page, page_size)
    names = _tenant_names(db, result["items"])
    # 页签计数跟着筛选走；页头「待处理 N 单」与侧栏角标说的是全局，单独算
    counts = dict(scoped(db.query(RepairOrder.status, func.count(RepairOrder.id))).group_by(RepairOrder.status).all())
    open_total = db.query(func.count(RepairOrder.id)).filter(RepairOrder.status.in_(OPEN_STATUSES)).scalar() or 0
    cost_row = (
        db.query(func.coalesce(func.sum(RepairOrder.cost), 0))
        .filter(RepairOrder.status == "done", RepairOrder.cost_bearer == "landlord")
        .scalar()
    )
    result["items"] = [_serialize(o, tenant_name=names.get(o.lease_id)) for o in result["items"]]
    result["summary"] = {
        "status_counts": {k: int(v) for k, v in counts.items()},
        # 筛选范围内没办完的（页签「未处理」）；open_count 是全局的（页头、侧栏角标）
        "filtered_open_count": sum(int(counts.get(k, 0)) for k in OPEN_STATUSES),
        "open_count": int(open_total),
        "landlord_cost_total": float(cost_row or 0),
    }
    return ok(result)


@router.post("")
def create_repair(body: RepairCreateIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    room = db.get(Room, body.room_id)
    if room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
    # 报修挂在当前住着的人的合同上（已续约时是旧合同，不是还没生效的新合同）
    lease = occupancy_service.current_leases(db, "room_id", [room.id]).get(room.id)
    order = RepairOrder(
        order_no=next_no(db, "BX"),
        room_id=room.id,
        lease_id=lease.id if lease else None,
        category=body.category,
        title=body.title.strip(),
        description=body.description,
        images=body.images,
        reporter=body.reporter or (lease.tenant.name if lease and lease.tenant else None),
        status="pending",
        cost=Decimal("0"),
        cost_bearer="landlord",
        created_by=user.id,
    )
    db.add(order)
    db.flush()
    log_op(db, user.id, "报修", "登记", {"order_no": order.order_no, "room_no": room.room_no, "title": order.title}, ip=client_ip(request))
    db.commit()
    db.refresh(order)
    return ok(_serialize(order, room))


@router.get("/{order_id}")
def repair_detail(order_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    order = (
        db.query(RepairOrder)
        .options(joinedload(RepairOrder.room).joinedload(Room.courtyard))
        .filter(RepairOrder.id == order_id)
        .first()
    )
    if order is None:
        raise AppError(404, "工单不存在", REPAIR_NOT_FOUND)
    names = _tenant_names(db, [order])
    data = _serialize(order, tenant_name=names.get(order.lease_id))
    if order.bill_id:
        bill = db.get(Bill, order.bill_id)
        data["bill"] = (
            {
                "id": bill.id,
                "bill_no": bill.bill_no,
                "amount_due": float(bill.amount_due),
                "amount_received": float(bill.amount_received),
                "status": bill.status,
            }
            if bill
            else None
        )
    return ok(data)


@router.put("/{order_id}")
def update_repair(order_id: int, body: RepairUpdateIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    # 维修收费可能作废旧单、开新单，需与同房退租的整链结算串行。
    return run_lease_write(db, lambda: _update_repair(order_id, body, request, db, user))


def _update_repair(order_id: int, body: RepairUpdateIn, request: Request, db: Session, user):
    # 锁工单行：并发两次编辑同一工单时，「是否已生成账单」的判断不能各看各的快照
    order = db.query(RepairOrder).filter(RepairOrder.id == order_id).with_for_update().first()
    if order is None:
        raise AppError(404, "工单不存在", REPAIR_NOT_FOUND)
    if order.status in ("done", "cancelled") and body.status not in OPEN_STATUSES:
        raise AppError(400, "工单已结束，如需修改请先重新打开", REPAIR_ALREADY_CLOSED)

    before_status = order.status
    before_billing = repair_billing.billing_state(order)
    for field in ("category", "title", "description", "images", "handler_name", "result", "cost_bearer"):
        value = getattr(body, field)
        if value is not None:
            setattr(order, field, value)
    if body.handler_id is not None:
        handler = db.get(SysUser, body.handler_id)
        if handler is None:
            raise AppError(404, "处理人不存在", HANDLER_NOT_FOUND)
        order.handler_id = handler.id
        order.handler_name = order.handler_name or handler.real_name
    if body.cost is not None:
        order.cost = q2(body.cost)

    if body.status is not None and body.status != before_status:
        order.status = body.status
        if body.status == "done":
            order.finished_at = now()
        elif body.status in OPEN_STATUSES:
            order.finished_at = None

    # 维修费账单跟随工单：作废 / 改额 / 开单，规则在 services/repair_billing
    repair_billing.sync_bill(db, order, before=before_billing, operator_id=user.id, ip=client_ip(request))

    log_op(
        db,
        user.id,
        "报修",
        "更新工单",
        {"order_no": order.order_no, "from": before_status, "to": order.status, "cost": float(order.cost or 0)},
        ip=client_ip(request),
    )
    db.commit()
    db.refresh(order)
    return ok(_serialize(order))


@router.delete("/{order_id}")
def delete_repair(order_id: int, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    order = db.query(RepairOrder).filter(RepairOrder.id == order_id).with_for_update().populate_existing().first()
    if order is None:
        raise AppError(404, "工单不存在", REPAIR_NOT_FOUND)
    if order.bill_id:
        raise AppError(400, "该工单已生成维修费账单，不能删除，请改为取消", REPAIR_HAS_BILL)
    log_op(db, user.id, "报修", "删除", {"order_no": order.order_no}, ip=client_ip(request))
    db.delete(order)
    db.commit()
    return ok()
