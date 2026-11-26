from fastapi import APIRouter, Depends, Request
from sqlalchemy import func
from sqlalchemy.orm import Session

from ...core.database import get_db
from ...core.errors import AppError, COURTYARD_HAS_ROOMS, COURTYARD_LAYOUT_INVALID, COURTYARD_NOT_FOUND
from ...core.deps import get_current_user, require_admin
from ...domain import floor_plan
from ...models.models import Courtyard, Room
from ...schemas.schemas import CourtyardIn, CourtyardLayoutIn
from ...core.response import ok
from ...services.audit import client_ip, log_op

router = APIRouter(prefix="/courtyards", tags=["院落"])


def _deletable(room_count: int) -> bool:
    """删除院落的护栏，唯一一份：院里还有房间就不能删。删除路由与列表的 `deletable` 共用。"""
    return room_count == 0


def _serialize(c: Courtyard, room_count: int = 0) -> dict:
    return {
        "id": c.id,
        "name": c.name,
        "address": c.address,
        "images": c.images or [],
        "water_price": float(c.water_price),
        "electric_price": float(c.electric_price),
        "remark": c.remark,
        "layout": c.layout,
        "room_count": room_count,
        # 院里还有房间就不能删（delete_courtyard 的护栏）：页面据此不摆注定被拒的删除按钮
        "deletable": _deletable(room_count),
        "created_at": str(c.created_at or ""),
    }


@router.get("")
def list_courtyards(db: Session = Depends(get_db), user=Depends(get_current_user)):
    rows = (
        db.query(Courtyard, func.count(Room.id))
        .outerjoin(Room, Room.courtyard_id == Courtyard.id)
        .group_by(Courtyard.id)
        .order_by(Courtyard.id)
        .all()
    )
    return ok([_serialize(c, count) for c, count in rows])


@router.post("")
def create_courtyard(body: CourtyardIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    c = Courtyard(**body.model_dump())
    db.add(c)
    db.flush()  # 拿到 id 写日志，和实体同一次提交（B-07）
    log_op(db, user.id, "院落", "新建", {"id": c.id, "name": c.name}, ip=client_ip(request))
    db.commit()
    db.refresh(c)
    return ok(_serialize(c))


@router.put("/{courtyard_id}")
def update_courtyard(courtyard_id: int, body: CourtyardIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    c = db.get(Courtyard, courtyard_id)
    if c is None:
        raise AppError(404, "院落不存在", COURTYARD_NOT_FOUND)
    # images 没传就不动：页面表单不带这个字段，以前每编辑一次就被清成 []（B-14）
    for k, v in body.model_dump(exclude=set() if "images" in body.model_fields_set else {"images"}).items():
        setattr(c, k, v)
    log_op(db, user.id, "院落", "编辑", {"id": c.id, "name": c.name}, ip=client_ip(request))
    db.commit()
    db.refresh(c)
    # 带上真实房间数：默认 0 会让编辑后的院落看起来「能删」
    return ok(_serialize(c, db.query(func.count(Room.id)).filter(Room.courtyard_id == c.id).scalar() or 0))


@router.put("/{courtyard_id}/layout")
def update_layout(courtyard_id: int, body: CourtyardLayoutIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """保存平面布局。单独一条路由：院落档案表单不带布局，合在 PUT 里每编辑一次档案就会把布局清掉。"""
    c = db.get(Courtyard, courtyard_id)
    if c is None:
        raise AppError(404, "院落不存在", COURTYARD_NOT_FOUND)
    names = {rid: room_no for rid, room_no in db.query(Room.id, Room.room_no).filter(Room.courtyard_id == c.id).all()}
    room_ids = list(names)
    try:
        c.layout = floor_plan.validate(body.layout, room_ids, names)
    except floor_plan.LayoutError as exc:
        raise AppError(400, str(exc), COURTYARD_LAYOUT_INVALID)
    log_op(db, user.id, "院落", "编辑平面布局", {"id": c.id, "name": c.name}, ip=client_ip(request))
    db.commit()
    db.refresh(c)
    return ok(_serialize(c, len(room_ids)))


@router.delete("/{courtyard_id}")
def delete_courtyard(courtyard_id: int, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    c = db.get(Courtyard, courtyard_id)
    if c is None:
        raise AppError(404, "院落不存在", COURTYARD_NOT_FOUND)
    if not _deletable(db.query(func.count(Room.id)).filter(Room.courtyard_id == c.id).scalar()):
        raise AppError(400, "该院落下还有房间，无法删除", COURTYARD_HAS_ROOMS)
    log_op(db, user.id, "院落", "删除", {"id": c.id, "name": c.name}, ip=client_ip(request))
    db.delete(c)
    db.commit()
    return ok()
