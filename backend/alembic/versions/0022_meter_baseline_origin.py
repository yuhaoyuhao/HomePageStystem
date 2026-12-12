"""记录新签约电表基数的来源。旧空置读数无法可靠判断来源，保留原值。"""
import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("meter_reading", sa.Column(
        "baseline_lease_id", sa.BigInteger(), nullable=True, comment="签约基数来源合同，不作计费归属",
    ))


def downgrade() -> None:
    op.drop_column("meter_reading", "baseline_lease_id")
