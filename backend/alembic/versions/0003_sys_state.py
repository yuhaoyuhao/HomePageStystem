"""系统内部状态搬出业务参数表

合同状态机的推进日期原本存在 sys_config 里，于是系统设置接口必须维护一条白名单
挡住自己的内部键，读取时还要再过滤一次。分到独立的 sys_state 之后那两处补丁都删掉了。

Revision ID: 0003
Revises: 0002
Create Date: 2026-09-07
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

INTERNAL_KEYS = ("last_lease_sync",)


def upgrade() -> None:
    op.create_table(
        "sys_state",
        sa.Column("key", sa.String(50), primary_key=True),
        sa.Column("value", sa.String(100)),
        sa.Column("updated_at", sa.DateTime, server_default=sa.func.now()),
    )
    # 搬迁已有的调度戳，再从业务参数表里删掉
    keys = ", ".join(f"'{k}'" for k in INTERNAL_KEYS)
    op.execute(f"INSERT INTO sys_state (`key`, value) SELECT `key`, value FROM sys_config WHERE `key` IN ({keys})"
               if op.get_bind().dialect.name == "mysql"
               else f'INSERT INTO sys_state ("key", value) SELECT "key", value FROM sys_config WHERE "key" IN ({keys})')
    op.execute(f"DELETE FROM sys_config WHERE {'`key`' if op.get_bind().dialect.name == 'mysql' else chr(34) + 'key' + chr(34)} IN ({keys})")


def downgrade() -> None:
    is_mysql = op.get_bind().dialect.name == "mysql"
    col = "`key`" if is_mysql else '"key"'
    op.execute(f"INSERT INTO sys_config ({col}, value) SELECT {col}, value FROM sys_state")
    op.drop_table("sys_state")
