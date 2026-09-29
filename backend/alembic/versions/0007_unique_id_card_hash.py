"""租客证件号查重摘要加唯一约束

id_card_hash 是查重的唯一凭据，此前只有普通索引：应用层 check-then-insert 在
并发导入/并发建档时会被击穿，产生同证件号的多份档案（且永久留污，后续每次
导入都撞查重提示）。加 UNIQUE 兜底，应用层冲突转行级错误。

升级前先探存量重复——脏数据必须先人工合并，迁移拒绝带重复上线。

Revision ID: 0007
Revises: 0006
Create Date: 2026-09-29
"""
from alembic import op
from sqlalchemy import text

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def _exists(bind, name: str) -> bool:
    return bool(
        bind.execute(
            text(
                "SELECT COUNT(*) FROM information_schema.STATISTICS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'tenant' AND INDEX_NAME = :n"
            ),
            {"n": name},
        ).scalar()
    )


def upgrade() -> None:
    bind = op.get_bind()
    dupes = bind.execute(
        text(
            "SELECT id_card_hash, COUNT(*) AS n, GROUP_CONCAT(id) AS ids "
            "FROM tenant WHERE id_card_hash IS NOT NULL "
            "GROUP BY id_card_hash HAVING n > 1 LIMIT 5"
        )
    ).fetchall()
    if dupes:
        detail = "；".join(f"证件摘要…{row[0][-8:]}（租客 {row[2]}，{row[1]} 份）" for row in dupes)
        raise RuntimeError(f"存量数据存在重复证件号档案，请先人工合并再升级：{detail}")

    if _exists(bind, "ix_tenant_id_card_hash"):
        op.drop_index("ix_tenant_id_card_hash", table_name="tenant")
    if not _exists(bind, "uk_tenant_id_card"):
        op.create_index("uk_tenant_id_card", "tenant", ["id_card_hash"], unique=True)


def downgrade() -> None:
    bind = op.get_bind()
    if _exists(bind, "uk_tenant_id_card"):
        op.drop_index("uk_tenant_id_card", table_name="tenant")
    if not _exists(bind, "ix_tenant_id_card_hash"):
        op.create_index("ix_tenant_id_card_hash", "tenant", ["id_card_hash"])
