"""院落加 `layout` 列：房态看板的平面布局

房间在院子里的位置（二维数组，格式见 `domain/floor_plan`）。可空：没摆过的院落
看板按房号顺序排，不影响任何账务与房态。只加一个可空列，存量数据不需要处理。

Revision ID: 0021
Revises: 0020
"""
import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("courtyard", sa.Column("layout", sa.JSON(), nullable=True, comment="平面布局"))


def downgrade() -> None:
    op.drop_column("courtyard", "layout")
