from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.errors import (
    AppError,
    COURTYARD_NOT_FOUND,
    DUPLICATE_ROOM_NO,
    ROOM_HAS_LEASES,
    ROOM_NOT_FOUND,
    ROOM_OCCUPIED,
)
from ...core.deps import get_current_user, require_admin
from ...models.models import Bill, Courtyard, Lease, MeterReading, Room, Tenant
from ...schemas.schemas import RoomIn, RoomStatusIn
from ...core.response import ok, paginate
from ...domain.enums import OCCUPYING_LEASE_STATUSES
from ...services.audit import client_ip, log_op

router = APIRouter(prefix="/rooms", tags=["房间"])


def _current_leases(db: Session, room_ids: list[int]) -> dict[int, Lease]:
    """房间当前占用它的合同。含 expired：合同到期不等于人搬走，卡片上要能看出「已到期待退租」。"""
    if not room_ids:
        return {}
    leases = (
        db.query(Lease)
        .options(joinedload(Lease.tenant))
        .filter(Lease.room_id.in_(room_ids), Lease.status.in_(OCCUPYING_LEASE_STATUSES))
        .order_by(Lease.id.desc())
        .all()
    )
    return {lease.room_id: lease for lease in leases}


def _serialize_room(room: Room, lease: Lease | None = None, courtyard_name: str | None = None) -> dict:
    data = {
        "id": room.id,
        "courtyard_id": room.courtyard_id,
        "courtyard_name": courtyard_name or (room.courtyard.name if room.courtyard else None),
        "room_no": room.room_no,
        "area": float(room.area) if room.area is not None else None,
        "rent_price": float(room.rent_price),
        "facilities": room.facilities or [],
        "images": room.images or [],
        "status": room.status,
        "water_price": float(room.water_price) if room.water_price is not None else None,
        "electric_price": float(room.electric_price) if room.electric_price is not None else None,
        "remark": room.remark,
        "created_at": str(room.created_at or ""),
        "current_lease": None,
    }
    if lease is not None:
        data["current_lease"] = {
            "id": lease.id,
            "lease_no": lease.lease_no,
            "tenant_id": lease.tenant_id,
            "tenant_name": lease.tenant.name if lease.tenant else None,
            "tenant_phone": lease.tenant.phone if lease.tenant else None,
            "start_date": str(lease.start_date),
            "end_date": str(lease.end_date),
            "rent_price": float(lease.rent_price),
            "status": lease.status,
            "expired": lease.status == "expired",
        }
    return data


@router.get("")
def list_rooms(
    page: int = 1,
    page_size: int = 20,
    courtyard_id: int | None = None,
    status: str | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    query = db.query(Room).options(joinedload(Room.courtyard))
    if courtyard_id:
        query = query.filter(Room.courtyard_id == courtyard_id)
    if status:
        query = query.filter(Room.status == status)
    if keyword:
        like = f"%{keyword.strip()}%"
        query = (
            query.outerjoin(Lease, (Lease.room_id == Room.id) & Lease.status.in_(OCCUPYING_LEASE_STATUSES))
            .outerjoin(Tenant, Tenant.id == Lease.tenant_id)
            .filter(Room.room_no.like(like) | Tenant.name.like(like) | Tenant.phone.like(like))
        )
    result = paginate(query.order_by(Room.courtyard_id, Room.room_no), page, page_size)
    lease_map = _current_leases(db, [r.id for r in result["items"]])
    result["items"] = [_serialize_room(r, lease_map.get(r.id)) for r in result["items"]]
    return ok(result)


@router.get("/board")
def board(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """房态看板：按院落分组的房间卡片数据 + 全局状态统计。"""
    courtyards = db.query(Courtyard).order_by(Courtyard.id).all()
    rooms = db.query(Room).options(joinedload(Room.courtyard)).all()
    lease_map = _current_leases(db, [r.id for r in rooms])

    overall = {"vacant": 0, "booked": 0, "rented": 0, "repairing": 0, "disabled": 0}
    data = []
    for c in courtyards:
        c_rooms = sorted([r for r in rooms if r.courtyard_id == c.id], key=lambda r: r.room_no)
        count = {"vacant": 0, "booked": 0, "rented": 0, "repairing": 0, "disabled": 0}
        for r in c_rooms:
            count[r.status] = count.get(r.status, 0) + 1
            overall[r.status] = overall.get(r.status, 0) + 1
        data.append(
            {
                "id": c.id,
                "name": c.name,
                "address": c.address,
                "rooms": [_serialize_room(r, lease_map.get(r.id)) for r in c_rooms],
                "status_count": count,
            }
        )
    return ok({"courtyards": data, "total": overall})


@router.post("")
def create_room(body: RoomIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if db.get(Courtyard, body.courtyard_id) is None:
        raise AppError(404, "院落不存在", COURTYARD_NOT_FOUND)
    exists = (
        db.query(Room)
        .filter(Room.courtyard_id == body.courtyard_id, Room.room_no == body.room_no.strip())
        .first()
    )
    if exists:
        raise AppError(400, "该院落下已存在相同房间号", DUPLICATE_ROOM_NO)
    room = Room(status="vacant", **body.model_dump())
    room.room_no = body.room_no.strip()
    db.add(room)
    db.commit()
    db.refresh(room)
    log_op(db, user.id, "房间", "新建", {"id": room.id, "name": room.room_no}, ip=client_ip(request))
    db.commit()
    return ok(_serialize_room(room))


@router.put("/{room_id}")
def update_room(room_id: int, body: RoomIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    room = db.get(Room, room_id)
    if room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
    exists = (
        db.query(Room)
        .filter(Room.courtyard_id == body.courtyard_id, Room.room_no == body.room_no.strip(), Room.id != room.id)
        .first()
    )
    if exists:
        raise AppError(400, "该院落下已存在相同房间号", DUPLICATE_ROOM_NO)
    for k, v in body.model_dump().items():
        setattr(room, k, v)
    room.room_no = body.room_no.strip()
    log_op(db, user.id, "房间", "编辑", {"id": room.id, "name": room.room_no}, ip=client_ip(request))
    db.commit()
    db.refresh(room)
    return ok(_serialize_room(room))


@router.delete("/{room_id}")
def delete_room(room_id: int, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    room = db.get(Room, room_id)
    if room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
    if db.query(Lease).filter(Lease.room_id == room.id).count() > 0:
        raise AppError(400, "该房间存在租约记录，建议改为停用而非删除", ROOM_HAS_LEASES)
    log_op(db, user.id, "房间", "删除", {"id": room.id, "name": room.room_no}, ip=client_ip(request))
    db.delete(room)
    db.commit()
    return ok()


@router.put("/{room_id}/status")
def update_room_status(room_id: int, body: RoomStatusIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    room = db.get(Room, room_id)
    if room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
    has_live_lease = (
        db.query(Lease).filter(Lease.room_id == room.id, Lease.status.in_(OCCUPYING_LEASE_STATUSES)).count() > 0
    )
    if has_live_lease:
        raise AppError(400, "该房间有在租/预订/已到期未退租的合同，请先办理退租结算再改状态", ROOM_OCCUPIED)
    room.status = body.status
    log_op(db, user.id, "房间", "修改状态", {"id": room.id, "room_no": room.room_no, "status": body.status}, ip=client_ip(request))
    db.commit()
    return ok(_serialize_room(room))


@router.get("/{room_id}/detail")
def room_detail(room_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    room = db.get(Room, room_id)
    if room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
    lease_map = _current_leases(db, [room.id])
    leases = (
        db.query(Lease)
        .options(joinedload(Lease.tenant))
        .filter(Lease.room_id == room.id)
        .order_by(Lease.start_date.desc())
        .all()
    )
    bills = db.query(Bill).filter(Bill.room_id == room.id).order_by(Bill.id.desc()).limit(30).all()
    readings = (
        db.query(MeterReading)
        .filter(MeterReading.room_id == room.id)
        .order_by(MeterReading.billing_month.desc(), MeterReading.meter_type)
        .limit(24)
        .all()
    )
    return ok(
        {
            "room": _serialize_room(room, lease_map.get(room.id)),
            "leases": [
                {
                    "id": l.id,
                    "lease_no": l.lease_no,
                    "tenant_name": l.tenant.name if l.tenant else None,
                    "tenant_phone": l.tenant.phone if l.tenant else None,
                    "start_date": str(l.start_date),
                    "end_date": str(l.end_date),
                    "rent_price": float(l.rent_price),
                    "deposit": float(l.deposit),
                    "payment_cycle": l.payment_cycle,
                    "status": l.status,
                    "checkout_date": str(l.checkout_date or ""),
                }
                for l in leases
            ],
            "bills": [
                {
                    "id": b.id,
                    "bill_no": b.bill_no,
                    "type": b.type,
                    "period": b.period,
                    "detail": b.detail if isinstance(b.detail, dict) else None,
                    "amount_due": float(b.amount_due),
                    "amount_received": float(b.amount_received),
                    "status": b.status,
                    "due_date": str(b.due_date),
                }
                for b in bills
            ],
            "readings": [
                {
                    "id": r.id,
                    "meter_type": r.meter_type,
                    "reading": float(r.reading),
                    "previous_reading": float(r.previous_reading) if r.previous_reading is not None else None,
                    "usage_amount": float(r.usage_amount) if r.usage_amount is not None else None,
                    "amount": float(r.amount) if r.amount is not None else None,
                    "billing_month": r.billing_month,
                    "reading_date": str(r.reading_date),
                }
                for r in readings
            ],
        }
    )
