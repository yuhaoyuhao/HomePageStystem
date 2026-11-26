from fastapi import APIRouter, Depends, Request
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.errors import (
    AppError,
    COURTYARD_NOT_FOUND,
    DUPLICATE_ROOM_NO,
    ROOM_HAS_LEASES,
    ROOM_HAS_RECORDS,
    ROOM_NOT_FOUND,
    ROOM_OCCUPIED,
)
from ...core.deps import get_current_user, require_admin
from ...models.models import Bill, Courtyard, Lease, MeterReading, RepairOrder, Room, RoomStatusHistory, Tenant
from ...schemas.schemas import RoomIn, RoomStatusIn
from ...core.response import ok, paginate
from ...domain import occupancy
from ...domain.enums import OCCUPYING_LEASE_STATUSES, OPEN_REPAIR_STATUSES
from ...services.audit import client_ip, log_op
from ...services.bill_presentation import serialize_bill
from ...services import locks, meter_chain
from ...services import occupancy as occupancy_service
from ...services import room_status_history
from ...services.utility_billing import unit_price
from ...services import overdue as overdue_service
from ...services.household_account import household_account
from ...services.settings import grace_days, overdue_limit, reminder_days
from ...services.succession import needs_renewal_follow_up
from ...utils.text import LIKE_ESCAPE, like_contains
from ...utils.timez import today

router = APIRouter(prefix="/rooms", tags=["房间"])


def _current_leases(db: Session, room_ids: list[int]) -> dict[int, Lease]:
    """房间当前占用它的合同。含 expired：合同到期不等于人搬走，卡片上要能看出「已到期待退租」。"""
    return occupancy_service.current_leases(db, "room_id", room_ids, joinedload(Lease.tenant))


def _lease_counts(db: Session, room_ids: list[int]) -> dict[int, int]:
    """各房间的租约记录总数（含已退租），与 delete_room 的 ROOM_HAS_LEASES 护栏同一口径。"""
    if not room_ids:
        return {}
    rows = (
        db.query(Lease.room_id, func.count(Lease.id))
        .filter(Lease.room_id.in_(room_ids))
        .group_by(Lease.room_id)
        .all()
    )
    return {room_id: count for room_id, count in rows}


def _delete_blockers(db: Session, room_ids: list[int]) -> dict[int, tuple[str, str]]:
    """删除护栏（ADR-0006）：{房间: (错误码, 说明)}，能删的房间不在结果里。

    有合同、状态历史、抄表、报修、账单的房间不能删（外键 1451 会把删除炸成 500）。
    delete_room 拿它拒绝；房间接口拿它下发 `deletable`，页面不摆注定被拒的删除按钮。一条规则一处。
    """
    if not room_ids:
        return {}

    def count_by_room(model) -> dict[int, int]:
        rows = db.query(model.room_id, func.count(model.id)).filter(model.room_id.in_(room_ids)).group_by(model.room_id)
        return {room_id: count for room_id, count in rows}

    leases = count_by_room(Lease)
    history = {
        room_id for (room_id,) in
        db.query(RoomStatusHistory.room_id).filter(RoomStatusHistory.room_id.in_(room_ids)).distinct()
    }
    others = [(label, count_by_room(model)) for label, model in (("抄表记录", MeterReading), ("报修工单", RepairOrder), ("账单", Bill))]
    result: dict[int, tuple[str, str]] = {}
    for room_id in room_ids:
        if leases.get(room_id):
            result[room_id] = (ROOM_HAS_LEASES, "该房间存在租约记录，建议改为停用而非删除")
            continue
        if room_id in history:
            result[room_id] = (ROOM_HAS_RECORDS, "该房间存在状态历史，不能删除，建议改为停用")
            continue
        related = [f"{label} {counts[room_id]} 条" for label, counts in others if counts.get(room_id)]
        if related:
            result[room_id] = (ROOM_HAS_RECORDS, f"该房间存在{'、'.join(related)}，不能删除，建议改为停用")
    return result


def _last_electric(db: Session, room_ids: list[int]) -> dict[int, dict]:
    """各房间读数链上最新一条电表读数 {房间: {reading, reading_date}}（一次分组查询，没有读数的不在里面）。

    给签约页用：房间已有读数时入住读数沿用它，不再填（`lease_creation` 同一口径，链规则归 meter_chain）。
    """
    return {
        room_id: {"reading": float(r.reading), "reading_date": str(r.reading_date)}
        for room_id, r in meter_chain.latest_by_room(db, room_ids, "electric").items()
    }


def _serialize_room(
    room: Room, lease: Lease | None = None, courtyard_name: str | None = None, lease_count: int = 0,
    last_electric_reading: dict | None = None,
) -> dict:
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
        # 能否新签合同：前端「新签合同」按钮以它为准，判定归 domain/occupancy
        "rentable": occupancy.is_rentable(room.status),
        "lease_count": lease_count,
        "water_price": float(room.water_price) if room.water_price is not None else None,
        "electric_price": float(room.electric_price) if room.electric_price is not None else None,
        "effective_water_price": float(unit_price(room, "water")),
        "effective_electric_price": float(unit_price(room, "electric")),
        "remark": room.remark,
        "created_at": str(room.created_at or ""),
        # 读数链上最新一条电表读数；null = 还没有任何读数（签约时可填入住电表读数作基数）
        "last_electric_reading": last_electric_reading,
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
            "deposit": float(lease.deposit),
            "status": lease.status,
            "expired": lease.status == "expired",
        }
    return data


def _open_repairs(db: Session, room_ids: list[int]) -> dict[int, RepairOrder]:
    """各房间最近一张没办完的报修单（待受理 / 处理中）。"""
    if not room_ids:
        return {}
    rows = (
        db.query(RepairOrder)
        .filter(RepairOrder.room_id.in_(room_ids), RepairOrder.status.in_(OPEN_REPAIR_STATUSES))
        .order_by(RepairOrder.id)
        .all()
    )
    return {r.room_id: r for r in rows}  # 按 id 升序覆盖，留下的是最新一张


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
        like = like_contains(keyword)  # % _ 按字面量匹配（U-27）
        # 租客条件走子查询而不是外连接：一间房同时有在租与待生效续约两份占用合同时，
        # 外连接会把这间房数两遍，total 虚高、分页错位
        tenant_rooms = (
            db.query(Lease.room_id)
            .join(Tenant, Tenant.id == Lease.tenant_id)
            .filter(Lease.status.in_(OCCUPYING_LEASE_STATUSES), Tenant.name.like(like, escape=LIKE_ESCAPE) | Tenant.phone.like(like, escape=LIKE_ESCAPE))
        )
        query = query.filter(Room.room_no.like(like, escape=LIKE_ESCAPE) | Room.id.in_(tenant_rooms))
    result = paginate(query.order_by(Room.courtyard_id, Room.room_no), page, page_size)
    lease_map = _current_leases(db, [r.id for r in result["items"]])
    counts = _lease_counts(db, [r.id for r in result["items"]])
    last_reads = _last_electric(db, [r.id for r in result["items"]])
    blockers = _delete_blockers(db, [r.id for r in result["items"]])
    result["items"] = [
        {
            **_serialize_room(r, lease_map.get(r.id), lease_count=counts.get(r.id, 0), last_electric_reading=last_reads.get(r.id)),
            "deletable": r.id not in blockers,
        }
        for r in result["items"]
    ]
    return ok(result)


@router.get("/board")
def board(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """房态看板：按院落分组的房间卡片数据 + 全局状态统计。

    每间房多带一个 `board`：到本月底没收齐的钱（口径归 services/overdue）、空置天数、
    没办完的报修单。院落带 `layout`（平面布局，格式见 domain/floor_plan）。
    """
    courtyards = db.query(Courtyard).order_by(Courtyard.id).all()
    rooms = db.query(Room).options(joinedload(Room.courtyard)).all()
    room_ids = [r.id for r in rooms]
    lease_map = _current_leases(db, room_ids)
    counts = _lease_counts(db, room_ids)
    last_reads = _last_electric(db, room_ids)
    today_ = today()
    outstanding = overdue_service.outstanding_by_room(db, today_, grace_days(db))
    empty_since = occupancy_service.vacant_since(db, [r for r in rooms if r.status == "vacant"])
    repairs = _open_repairs(db, room_ids)
    blockers = _delete_blockers(db, room_ids)
    # 该跟进续约的合同：口径归 succession.needs_renewal_follow_up（提醒天数取系统参数、已续约的不算），
    # 与工作台「N 天内到期」同一份；看板以前在前端写死 120 天，已续约的也框上
    current_ids = [lease.id for lease in lease_map.values()]
    remind = reminder_days(db)
    renewal_due = {
        lease_id for (lease_id,) in
        db.query(Lease.id).filter(Lease.id.in_(current_ids), *needs_renewal_follow_up(today_, remind))
    } if current_ids else set()

    def board_info(room: Room) -> dict:
        owed = outstanding.get(room.id)
        repair = repairs.get(room.id)
        since = empty_since.get(room.id)
        # 「收款」只收现任租客的单：前任退租后还在追缴的单也挂在这间房下，
        # 混进来就会把现任交的钱记到前任的单上。前任的另给一个数，页面引到账单里去处理
        current = lease_map.get(room.id)
        bills = owed["bills"] if owed else []
        mine = [bill_id for bill_id, lease_id in bills if current is not None and lease_id == current.id]
        return {
            "arrears": float(owed["amount"]) if owed else 0.0,
            "arrears_overdue": owed["overdue"] if owed else 0,
            "arrears_max_days": owed["max_days"] if owed else 0,
            "arrears_bill_ids": mine,
            "arrears_other_count": len(bills) - len(mine),
            "needs_renewal": bool(lease_map.get(room.id) and lease_map[room.id].id in renewal_due),
            # 模拟日期（domain/clock）早于建档日时不出负数
            "vacant_days": max((today_ - since).days, 0) if since else None,
            "open_repair": {
                "id": repair.id,
                "title": repair.title,
                "handler_name": repair.handler_name,
                "days": max((today_ - repair.created_at.date()).days, 0) if repair.created_at else None,
            } if repair else None,
        }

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
                "remark": c.remark,
                "layout": c.layout,
                "rooms": [
                    {
                        **_serialize_room(
                            r, lease_map.get(r.id), lease_count=counts.get(r.id, 0),
                            last_electric_reading=last_reads.get(r.id),
                        ),
                        "board": board_info(r),
                        "deletable": r.id not in blockers,
                    }
                    for r in c_rooms
                ],
                "status_count": count,
            }
        )
    # 提醒天数随数据一起给：图例写的天数就是黄框真正用的那个，不靠页面另取一次参数
    return ok({"courtyards": data, "total": overall, "reminder_days": remind})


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
    try:
        db.flush()  # 拿到 id 写日志，和实体同一次提交（B-07）
    except IntegrityError:
        # 并发建同号房间撞 uk_courtyard_room：上面的查重在事务外，这里兜底（B-13）
        db.rollback()
        raise AppError(400, "该院落下已存在相同房间号", DUPLICATE_ROOM_NO)
    log_op(db, user.id, "房间", "新建", {"id": room.id, "name": room.room_no}, ip=client_ip(request))
    db.commit()
    db.refresh(room)
    return ok(_serialize_room(room))


@router.put("/{room_id}")
def update_room(room_id: int, body: RoomIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    room = db.get(Room, room_id)
    if room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
    if body.courtyard_id != room.courtyard_id and db.get(Courtyard, body.courtyard_id) is None:
        # 不存在的院落直接写外键会 IntegrityError(1452) 500
        raise AppError(404, "院落不存在", COURTYARD_NOT_FOUND)
    exists = (
        db.query(Room)
        .filter(Room.courtyard_id == body.courtyard_id, Room.room_no == body.room_no.strip(), Room.id != room.id)
        .first()
    )
    if exists:
        raise AppError(400, "该院落下已存在相同房间号", DUPLICATE_ROOM_NO)
    if body.courtyard_id != room.courtyard_id and db.query(Lease.id).filter(Lease.room_id == room.id).first() is not None:
        # 报表按房间当前所属院落归集：有合同的房间换院落，历史收入、回收率会整体搬到新院落，
        # 没设单价覆盖的房间连电价也跟着变（B-22）。确实换了院落，就新建房间
        raise AppError(400, "该房间已有合同记录，不能改到别的院落；如需调整请在新院落新建房间", ROOM_HAS_LEASES)
    # images 没传就不动：页面表单不带这个字段，以前每编辑一次就被清成 []（B-14）
    for k, v in body.model_dump(exclude=set() if "images" in body.model_fields_set else {"images"}).items():
        setattr(room, k, v)
    room.room_no = body.room_no.strip()
    log_op(db, user.id, "房间", "编辑", {"id": room.id, "name": room.room_no}, ip=client_ip(request))
    try:
        db.commit()
    except IntegrityError:
        # 并发改成同一个房间号撞 uk_courtyard_room：查重在事务外，这里兜底（B-13）
        db.rollback()
        raise AppError(400, "该院落下已存在相同房间号", DUPLICATE_ROOM_NO)
    db.refresh(room)
    return ok(_serialize_room(
        room, lease_count=_lease_counts(db, [room.id]).get(room.id, 0),
        last_electric_reading=_last_electric(db, [room.id]).get(room.id),
    ))


@router.delete("/{room_id}")
def delete_room(room_id: int, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    room = locks.lock_room(db, room_id)
    if room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
    blocker = _delete_blockers(db, [room.id]).get(room.id)
    if blocker is not None:
        code, message = blocker
        raise AppError(400, message, code)
    log_op(db, user.id, "房间", "删除", {"id": room.id, "name": room.room_no}, ip=client_ip(request))
    db.delete(room)
    db.commit()
    return ok()


@router.put("/{room_id}/status")
def update_room_status(room_id: int, body: RoomStatusIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    # 先锁房间行再查合同：与签约（locks.lock_for_signing，先房后客）同一把锁、
    # 同一顺序，避免「刚查完没合同 → 并发签约落库 → 这里把在租房改成停用」
    room = locks.lock_room(db, room_id)
    if room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
    has_live_lease = (
        db.query(Lease).filter(Lease.room_id == room.id, Lease.status.in_(OCCUPYING_LEASE_STATUSES)).count() > 0
    )
    if has_live_lease:
        raise AppError(400, "该房间有在租/预订/已到期未退租的合同，请先办理退租结算再改状态", ROOM_OCCUPIED)
    room.status = body.status
    room_status_history.record(db, room.id, room.status, operator_id=user.id)
    log_op(db, user.id, "房间", "修改状态", {"id": room.id, "room_no": room.room_no, "status": body.status}, ip=client_ip(request))
    db.commit()
    return ok(_serialize_room(
        room, lease_count=_lease_counts(db, [room.id]).get(room.id, 0),
        last_electric_reading=_last_electric(db, [room.id]).get(room.id),
    ))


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
    bills = (
        db.query(Bill)
        .options(
            joinedload(Bill.room).joinedload(Room.courtyard),
            joinedload(Bill.lease).joinedload(Lease.tenant),
        )
        .filter(Bill.room_id == room.id)
        .order_by(Bill.id.desc())
        .limit(30)
        .all()
    )
    bill_limit = overdue_limit(db)
    repairs_query = db.query(RepairOrder).filter(RepairOrder.room_id == room.id)
    repairs_total = repairs_query.count()
    repairs = repairs_query.order_by(RepairOrder.created_at.desc(), RepairOrder.id.desc()).limit(20).all()
    readings = (
        db.query(MeterReading)
        .filter(MeterReading.room_id == room.id)
        .order_by(MeterReading.billing_month.desc(), MeterReading.meter_type)
        .limit(24)
        .all()
    )
    current_lease = lease_map.get(room.id)
    room_data = _serialize_room(
        room, current_lease,
        lease_count=_lease_counts(db, [room.id]).get(room.id, 0),
        last_electric_reading=_last_electric(db, [room.id]).get(room.id),
    )
    room_data["deletable"] = room.id not in _delete_blockers(db, [room.id])
    if current_lease is not None:
        room_data["current_lease"]["account_summary"] = household_account(
            db, current_lease, today().strftime("%Y-%m")
        )
    return ok(
        {
            "room": room_data,
            "rentable": occupancy.is_rentable(room.status),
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
                    # 电费押金约定金额（ADR-0010）；null = 上线前的老合同、尚未约定
                    "electric_deposit": float(l.electric_deposit) if l.electric_deposit is not None else None,
                    "adults": l.adults,
                    "children": l.children,
                    "status": l.status,
                    "checkout_date": str(l.checkout_date or ""),
                }
                for l in leases
            ],
            "bills": [serialize_bill(b, bill_limit) for b in bills],
            "repairs_total": repairs_total,
            "repairs": [
                {"id": item.id, "order_no": item.order_no, "title": item.title,
                 "category": item.category, "status": item.status, "cost": float(item.cost or 0),
                 "cost_bearer": item.cost_bearer, "handler_name": item.handler_name,
                 "created_at": str(item.created_at or "")}
                for item in repairs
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
