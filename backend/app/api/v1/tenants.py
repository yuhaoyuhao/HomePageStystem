from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.errors import (
    AppError,
    ID_CARD_DECRYPT_FAILED,
    REVEAL_ADMIN_ONLY,
    TENANT_DUPLICATE_ID_CARD,
    TENANT_HAS_LEASES,
    TENANT_NOT_FOUND,
    TENANT_REMARK_TOO_LONG,
)
from ...core.deps import get_current_user, require_admin
from ...models.models import Lease, Room, Tenant
from ...schemas.schemas import BlacklistIn, TenantIn
from ...core.response import ok, paginate
from ...domain import occupancy
from ...domain.enums import OCCUPYING_LEASE_STATUSES
from ...services.audit import client_ip, log_op
from ...services import occupancy as occupancy_service
from ...services import tenant_registry
from ...utils.crypto import decrypt_text, mask_id_card
from ...utils.text import LIKE_ESCAPE, like_contains

router = APIRouter(prefix="/tenants", tags=["租客"])

# 追加备注的总长上限直接取列宽，不另写字面量
REMARK_MAX = Tenant.__table__.c.remark.type.length


def _serialize(t: Tenant, lease: Lease | None = None, id_card_plain: str | None = None, moved_out: bool = False) -> dict:
    """证件号默认只出脱敏值；原文仅在管理员显式索取（reveal）时随该次响应返回。"""
    data = {
        "id": t.id,
        "name": t.name,
        "gender": t.gender,
        "phone": t.phone,
        "id_card_masked": mask_id_card(decrypt_text(t.id_card_no)),
        "id_card_no": id_card_plain,
        "has_id_card": bool(t.id_card_no),
        "emergency_contact": t.emergency_contact,
        "occupation": t.occupation,
        "source": t.source,
        "is_blacklist": bool(t.is_blacklist),
        "remark": t.remark,
        "created_at": str(t.created_at or ""),
        "current_lease": None,
        # 没有占用合同时区分「已退租」与「从没入住过」（新建档 / 只有被取消的合同），档案状态不能一律写已退租
        "moved_out": moved_out,
    }
    if lease is not None:
        room = lease.room
        data["current_lease"] = {
            "id": lease.id,
            "lease_no": lease.lease_no,
            "room_no": room.room_no if room else None,
            "courtyard_name": room.courtyard.name if room and room.courtyard else None,
            "start_date": str(lease.start_date),
            "end_date": str(lease.end_date),
            "status": lease.status,
        }
    return data


@router.get("")
def list_tenants(
    page: int = 1,
    page_size: int = 20,
    keyword: str | None = None,
    is_blacklist: int | None = None,
    in_rent: int | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    query = db.query(Tenant)
    if keyword:
        like = like_contains(keyword)  # % _ 按字面量匹配（U-27）
        query = query.filter(Tenant.name.like(like, escape=LIKE_ESCAPE) | Tenant.phone.like(like, escape=LIKE_ESCAPE))
    if is_blacklist is not None:
        query = query.filter(Tenant.is_blacklist == is_blacklist)
    if in_rent is not None and in_rent == 1:
        live_tenant_ids = (
            db.query(Lease.tenant_id).filter(Lease.status.in_(OCCUPYING_LEASE_STATUSES)).subquery()
        )
        query = query.filter(Tenant.id.in_(live_tenant_ids))
    result = paginate(query.order_by(Tenant.id.desc()), page, page_size)
    tenant_ids = [t.id for t in result["items"]]
    lease_map = {}
    moved_out = set()
    if tenant_ids:
        moved_out = {
            tid for (tid,) in db.query(Lease.tenant_id)
            .filter(Lease.tenant_id.in_(tenant_ids), Lease.status == "terminated", occupancy_service.checked_out_clause(Lease))
            .distinct()
        }
        lease_map = occupancy_service.current_leases(
            db, "tenant_id", tenant_ids, joinedload(Lease.room).joinedload(Room.courtyard), joinedload(Lease.tenant)
        )
    # 列表页一律脱敏：一次翻页就把整页证件号明文吐出来，是没必要的泄露面
    result["items"] = [_serialize(t, lease_map.get(t.id), moved_out=t.id in moved_out) for t in result["items"]]
    return ok(result)


@router.get("/{tenant_id}")
def tenant_detail(
    tenant_id: int,
    reveal: int = 0,
    request: Request = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    t = db.get(Tenant, tenant_id)
    if t is None:
        raise AppError(404, "租客不存在", TENANT_NOT_FOUND)
    leases = (
        db.query(Lease)
        .options(joinedload(Lease.room).joinedload(Room.courtyard))
        .filter(Lease.tenant_id == t.id)
        .order_by(Lease.start_date.desc())
        .all()
    )
    plain = None
    if reveal == 1:
        if user.role != "admin":
            raise AppError(403, "仅管理员可查看证件号原文", REVEAL_ADMIN_ONLY)
        plain = decrypt_text(t.id_card_no)
        if t.id_card_no and plain is None:
            # 密文存在却解不开：几乎总是 AES_KEY 被更换过（数据用旧密钥加密）。
            # 必须明确报错，不能静默返回空——否则前端会把「解密失败」当「未登记」。
            raise AppError(
                500,
                "证件号解密失败：数据可能使用了旧的 AES_KEY 加密，请检查密钥配置或重新录入",
                ID_CARD_DECRYPT_FAILED,
            )
        log_op(db, user.id, "租客", "查看证件号", {"id": t.id, "name": t.name}, ip=client_ip(request))
        db.commit()
    # 与列表中的当前占用合同一致；证件原文仍只由reveal权限控制。
    current = occupancy.pick_current(leases)
    data = _serialize(t, current, id_card_plain=plain, moved_out=any(lease.status == "terminated" and occupancy.checked_out(lease) for lease in leases))
    data["deletable"] = not _has_leases(db, t.id)
    data["leases"] = [
        {
            "id": lease.id,
            "lease_no": lease.lease_no,
            "room_no": lease.room.room_no if lease.room else None,
            "start_date": str(lease.start_date),
            "end_date": str(lease.end_date),
            "rent_price": float(lease.rent_price),
            "status": lease.status,
        }
        for lease in leases
    ]
    return ok(data)


@router.post("")
def create_tenant(body: TenantIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    t = tenant_registry.create(db, body.model_dump(exclude={"id_card_no"}), body.id_card_no)
    log_op(db, user.id, "租客", "新建", {"id": t.id, "name": t.name}, ip=client_ip(request))
    db.commit()
    db.refresh(t)
    return ok(_serialize(t))


@router.put("/{tenant_id}")
def update_tenant(tenant_id: int, body: TenantIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    t = db.get(Tenant, tenant_id)
    if t is None:
        raise AppError(404, "租客不存在", TENANT_NOT_FOUND)
    tenant_registry.change_id_card(db, t, body.id_card_no)
    for k, v in body.model_dump(exclude={"id_card_no"}).items():
        setattr(t, k, v)
    log_op(db, user.id, "租客", "编辑", {"id": t.id, "name": t.name}, ip=client_ip(request))
    try:
        db.commit()
    except IntegrityError:
        # 并发改成同一个证件号撞 uk_tenant_id_card：查重在事务外，这里兜底（B-13）
        db.rollback()
        raise AppError(400, "该身份证号已存在租客档案，请勿重复建档", TENANT_DUPLICATE_ID_CARD)
    return ok(_serialize(t))


def _has_leases(db: Session, tenant_id: int) -> bool:
    """删除护栏（ADR-0006）：签过合同的租客不能删。档案接口据此下发 `deletable`，页面不摆注定被拒的删除按钮。"""
    return db.query(Lease.id).filter(Lease.tenant_id == tenant_id).first() is not None


@router.delete("/{tenant_id}")
def delete_tenant(tenant_id: int, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    t = db.get(Tenant, tenant_id)
    if t is None:
        raise AppError(404, "租客不存在", TENANT_NOT_FOUND)
    if _has_leases(db, t.id):
        raise AppError(400, "该租客存在租约记录，建议加入黑名单而非删除", TENANT_HAS_LEASES)
    log_op(db, user.id, "租客", "删除", {"id": t.id, "name": t.name}, ip=client_ip(request))
    db.delete(t)
    db.commit()
    return ok()


@router.put("/{tenant_id}/blacklist")
def set_blacklist(tenant_id: int, body: BlacklistIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    t = db.get(Tenant, tenant_id)
    if t is None:
        raise AppError(404, "租客不存在", TENANT_NOT_FOUND)
    if body.remark:
        # 备注是追加写入：单次长度合规、累加后仍可能超过 Tenant.remark 的 500 字（落库 500）
        merged = (t.remark or "") + ("" if not t.remark else "；") + body.remark
        if len(merged) > REMARK_MAX:
            raise AppError(
                400,
                f"租客备注已有 {len(t.remark or '')} 字，追加后将超过 {REMARK_MAX} 字上限，请先精简原备注",
                TENANT_REMARK_TOO_LONG,
            )
        t.remark = merged
    if body.retract_remark and t.remark:
        # 页面上点「撤销」拉黑：把那次追加的原因收回去，撤销后备注和拉黑前一样（只认末尾那一段）
        if t.remark == body.retract_remark:
            t.remark = None
        elif t.remark.endswith("；" + body.retract_remark):
            t.remark = t.remark[: -len(body.retract_remark) - 1]
    t.is_blacklist = 1 if body.is_blacklist else 0
    log_op(
        db,
        user.id,
        "租客",
        "设置黑名单" if body.is_blacklist else "解除黑名单",
        {"id": t.id, "name": t.name},
        ip=client_ip(request),
    )
    db.commit()
    return ok(_serialize(t))
