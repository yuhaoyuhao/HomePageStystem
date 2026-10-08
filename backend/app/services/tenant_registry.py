"""租客建档：证件号查重、加密、摘要、并发撞唯一键的兜底。

所有者（ADR-0008）。以前三份：租客页建档（api/v1/tenants）、签约时顺带建新租客（api/v1/leases）、
Excel 导入（api/v1/imports），兜底和提示文案各写各的（B-11）。

同一证件号只允许一份档案：同一个人被反复建档，租住历史就断了。证件号明文只存 Fernet 密文，
查重靠另存的 HMAC 摘要（`utils/crypto.digest`）。
"""
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.errors import TENANT_DUPLICATE_ID_CARD, AppError
from ..models.models import Tenant
from ..utils.crypto import digest, encrypt_text


def check_duplicate(db: Session, id_card_no: str | None, *, exclude_id: int | None = None, hint: str = "请勿重复建档") -> str | None:
    """证件号已被别的档案占用 → 400；返回摘要（没填证件号返回 None）。"""
    card_hash = digest(id_card_no)
    if not card_hash:
        return None
    query = db.query(Tenant).filter(Tenant.id_card_hash == card_hash)
    if exclude_id:
        query = query.filter(Tenant.id != exclude_id)
    dup = query.first()
    if dup is not None:
        raise AppError(400, f"该身份证号已存在租客档案「{dup.name}」，{hint}", TENANT_DUPLICATE_ID_CARD)
    return card_hash


def build(fields: dict, id_card_no: str | None) -> Tenant:
    """组一份未落库的档案（不查重；批量导入已在校验阶段整批查过）。"""
    tenant = Tenant(**fields)
    tenant.id_card_no = encrypt_text(id_card_no)
    tenant.id_card_hash = digest(id_card_no)
    return tenant


def flush_unique(db: Session, hint: str = "请勿重复建档") -> None:
    """flush 并兜底证件号唯一键（uk_tenant_id_card）：查重预检与插入之间有竞态窗口。

    回滚整个事务：签约时连同本事务里刚建的租客一起清掉，不留孤儿档案。
    """
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise AppError(400, f"该身份证号已存在租客档案，{hint}", TENANT_DUPLICATE_ID_CARD)


def create(db: Session, fields: dict, id_card_no: str | None, *, hint: str = "请勿重复建档") -> Tenant:
    """查重 → 建档 → flush（拿到 id），不提交。"""
    check_duplicate(db, id_card_no, hint=hint)
    tenant = build(fields, id_card_no)
    db.add(tenant)
    flush_unique(db, hint)
    return tenant


def change_id_card(db: Session, tenant: Tenant, id_card_no: str | None) -> None:
    """编辑档案时改证件号；没填（含只填了空格，schema 已去空白）= 不修改。"""
    if not id_card_no:
        return
    tenant.id_card_hash = check_duplicate(db, id_card_no, exclude_id=tenant.id)
    tenant.id_card_no = encrypt_text(id_card_no)
