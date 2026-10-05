from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from ...core.database import get_db
from ...core.errors import (
    AppError,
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
from ...domain.enums import OCCUPYING_LEASE_STATUSES
from ...services.audit import client_ip, log_op
from ...utils.crypto import decrypt_text, digest, encrypt_text, mask_id_card
from ...utils.text import LIKE_ESCAPE, like_contains

router = APIRouter(prefix="/tenants", tags=["租客"])

# 追加备注的总长上限直接取列宽，不另写字面量
REMARK_MAX = Tenant.__table__.c.remark.type.length


def _serialize(t: Tenant, lease: Lease | None = None, id_card_plain: str | None = None) -> dict:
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


def _check_duplicate(db: Session, id_card_no: str | None, exclude_id: int | None = None) -> str | None:
    """同一证件号只允许一份档案，避免同一个人被反复建档导致租住历史断裂。"""
    card_hash = digest(id_card_no)
    if not card_hash:
        return None
    query = db.query(Tenant).filter(Tenant.id_card_hash == card_hash)
    if exclude_id:
        query = query.filter(Tenant.id != exclude_id)
    dup = query.first()
    if dup is not None:
        raise AppError(400, f"该身份证号已存在租客档案「{dup.name}」，请勿重复建档", TENANT_DUPLICATE_ID_CARD)
    return card_hash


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
    if tenant_ids:
        leases = (
            db.query(Lease)
            .options(
                joinedload(Lease.room).joinedload(Room.courtyard),
                joinedload(Lease.tenant),
            )
            .filter(Lease.tenant_id.in_(tenant_ids), Lease.status.in_(OCCUPYING_LEASE_STATUSES))
            .order_by(Lease.id.desc())
            .all()
        )
        # leases 已按 id 倒序；setdefault 保留每个租客最新的一份占用合同。
        # 同一租客可能有「到期待退租」旧合同与新 active 接续合同，不能被后续旧行覆盖。
        lease_map = {}
        for lease in leases:
            lease_map.setdefault(lease.tenant_id, lease)
    # 列表页一律脱敏：一次翻页就把整页证件号明文吐出来，是没必要的泄露面
    result["items"] = [_serialize(t, lease_map.get(t.id)) for t in result["items"]]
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
                "id_card_decrypt_failed",
            )
        log_op(db, user.id, "租客", "查看证件号", {"id": t.id, "name": t.name}, ip=client_ip(request))
        db.commit()
    # 与列表中的当前占用合同一致；证件原文仍只由reveal权限控制。
    current = max((lease for lease in leases if lease.status in OCCUPYING_LEASE_STATUSES), key=lambda lease: lease.id, default=None)
    data = _serialize(t, current, id_card_plain=plain)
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
    card_hash = _check_duplicate(db, body.id_card_no)
    t = Tenant(**body.model_dump(exclude={"id_card_no"}))
    t.id_card_no = encrypt_text(body.id_card_no)
    t.id_card_hash = card_hash
    db.add(t)
    try:
        db.commit()
    except IntegrityError:
        # 并发建档撞 id_card_hash 唯一约束（迁移 0007）：查重预检在事务外，这里兜底
        db.rollback()
        raise AppError(400, "该身份证号已存在租客档案，请勿重复建档", TENANT_DUPLICATE_ID_CARD)
    db.refresh(t)
    log_op(db, user.id, "租客", "新建", {"id": t.id, "name": t.name}, ip=client_ip(request))
    db.commit()
    return ok(_serialize(t))


@router.put("/{tenant_id}")
def update_tenant(tenant_id: int, body: TenantIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    t = db.get(Tenant, tenant_id)
    if t is None:
        raise AppError(404, "租客不存在", TENANT_NOT_FOUND)
    if body.id_card_no:
        t.id_card_hash = _check_duplicate(db, body.id_card_no, exclude_id=t.id)
        t.id_card_no = encrypt_text(body.id_card_no)
    for k, v in body.model_dump(exclude={"id_card_no"}).items():
        setattr(t, k, v)
    log_op(db, user.id, "租客", "编辑", {"id": t.id, "name": t.name}, ip=client_ip(request))
    db.commit()
    return ok(_serialize(t))


@router.delete("/{tenant_id}")
def delete_tenant(tenant_id: int, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    t = db.get(Tenant, tenant_id)
    if t is None:
        raise AppError(404, "租客不存在", TENANT_NOT_FOUND)
    if db.query(Lease).filter(Lease.tenant_id == t.id).count() > 0:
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
