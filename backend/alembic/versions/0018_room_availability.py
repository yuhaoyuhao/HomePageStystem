"""记录房间人工状态的生效日，避免当前停用状态回写历史报表。

既有房间的历史状态没有可靠来源，升级时只为当前停用的房间写一条
migration-day 基准记录；基准日前按可用处理，并在报表口径中明确这是未知历史的保守基准。

Revision ID: 0018
Revises: 0017
"""

from alembic import op
import sqlalchemy as sa
from datetime import datetime
from zoneinfo import ZoneInfo

from app.core.config import settings


revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "room_status_history",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("room_id", sa.BigInteger(), sa.ForeignKey("room.id", name="fk_room_status_history_room"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, comment="人工状态或迁移基准"),
        sa.Column("effective_from", sa.Date(), nullable=False, comment="业务时区生效日"),
        sa.Column("source", sa.String(30), nullable=False, server_default="manual"),
        sa.Column("operator_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Index("idx_room_status_history_room_date", "room_id", "effective_from", "id"),
        sa.Index("ix_room_status_history_room_id", "room_id"),
        sa.Index("ix_room_status_history_effective_from", "effective_from"),
    )
    # Existing rows have no trustworthy historic enable/disable timeline. Only currently
    # disabled rows need a baseline. The baseline starts today in the configured business
    # timezone, so reports before the upgrade do not change merely because today's status
    # happens to be disabled. Do not use MySQL CURRENT_DATE here: DB/session timezone can
    # differ from the business clock.
    baseline_date = datetime.now(ZoneInfo(settings.TIMEZONE)).date()
    op.execute(
        sa.text(
            "INSERT INTO room_status_history "
            "(room_id, status, effective_from, source, operator_id, created_at) "
            "SELECT id, status, :baseline_date, 'legacy_baseline', NULL, :created_at FROM room "
            "WHERE status = 'disabled'"
        ).bindparams(
            baseline_date=baseline_date,
            created_at=datetime.now(ZoneInfo(settings.TIMEZONE)).replace(tzinfo=None, microsecond=0),
        ),
    )


def downgrade() -> None:
    op.drop_table("room_status_history")
