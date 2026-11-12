"""Link ordinary refunds to original payments without rewriting historical records."""
import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payment_record", sa.Column("refund_of_payment_id", sa.BigInteger(), nullable=True))
    op.add_column("payment_record", sa.Column("refund_effect", sa.String(20), nullable=True))
    op.create_index("ix_payment_record_refund_of_payment_id", "payment_record", ["refund_of_payment_id"])
    op.create_foreign_key("fk_payment_refund_source", "payment_record", "payment_record", ["refund_of_payment_id"], ["id"])
    op.create_check_constraint(
        "ck_payment_refund_shape", "payment_record",
        "(refund_of_payment_id IS NULL AND refund_effect IS NULL) OR "
        "(refund_of_payment_id IS NOT NULL AND refund_effect IS NOT NULL AND "
        "refund_effect IN ('restore_due', 'discount') AND direction = 'out' AND amount < 0)",
    )


def downgrade() -> None:
    if op.get_context().as_sql or op.get_bind().execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM payment_record WHERE refund_of_payment_id IS NOT NULL)"
    )).scalar():
        raise RuntimeError("无法核实无普通退款记录，拒绝丢弃原收款关联")
    op.drop_constraint("ck_payment_refund_shape", "payment_record", type_="check")
    op.drop_constraint("fk_payment_refund_source", "payment_record", type_="foreignkey")
    op.drop_index("ix_payment_record_refund_of_payment_id", table_name="payment_record")
    op.drop_column("payment_record", "refund_effect")
    op.drop_column("payment_record", "refund_of_payment_id")
