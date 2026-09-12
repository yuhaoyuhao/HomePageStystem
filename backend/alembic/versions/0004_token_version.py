"""令牌版本号：改密/重置/停用/登出即吊销全部旧令牌

sys_user 增加 token_version。此前 access token 一经签发 12 小时内无法作废——管理员
重置了某账号的密码，对方手里的旧令牌依然有效；登出也只是前端清 localStorage。
签发时把版本号写进 payload(ver)，校验时与库里的值比对，不一致即按过期处理。
递增点：修改密码、管理员重置密码、启用/停用、登出。

Revision ID: 0004
Revises: 0003
Create Date: 2026-09-12
"""
from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "sys_user",
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="0", comment="令牌版本号"),
    )


def downgrade() -> None:
    op.drop_column("sys_user", "token_version")
