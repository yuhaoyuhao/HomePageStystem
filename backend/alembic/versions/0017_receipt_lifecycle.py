"""Make receipt targets unique while retaining revocation and reissue history.

Existing duplicate receipt targets are retained as revoked history.  Only one
currently active receipt is allowed for a bill/optional payment target.
"""
import sqlalchemy as sa
from alembic import op


revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("receipt", sa.Column("revoked_at", sa.DateTime(), nullable=True))
    op.add_column("receipt", sa.Column("revoked_by", sa.BigInteger(), nullable=True))
    op.add_column("receipt", sa.Column("revoke_reason", sa.String(length=255), nullable=True))
    op.add_column("receipt", sa.Column("replacement_id", sa.BigInteger(), nullable=True))
    # Do not reference auto_increment id here.  MySQL rejects that expression
    # in a generated column; NULL also gives the desired unique-index semantics
    # for revoked historical rows.
    op.add_column(
        "receipt",
        sa.Column(
            "receipt_target_key",
            sa.BigInteger(),
            sa.Computed(
                "CASE WHEN revoked_at IS NULL THEN COALESCE(payment_id, 0) ELSE NULL END",
                persisted=True,
            ),
            nullable=True,
        ),
    )

    bind = op.get_bind()
    active_rows = bind.execute(
        sa.text(
            "SELECT id, bill_id, COALESCE(payment_id, 0) AS payment_key "
            "FROM receipt WHERE revoked_at IS NULL "
            "ORDER BY bill_id, payment_key, id"
        )
    ).all()
    # Keep the oldest currently visible receipt.  Every duplicate remains
    # readable by administrators through its code but is no longer public.
    seen: set[tuple[int, int]] = set()
    for receipt_id, bill_id, payment_key in active_rows:
        group = (int(bill_id), int(payment_key))
        if group in seen:
            bind.execute(
                sa.text(
                    "UPDATE receipt SET revoked_at = COALESCE(created_at, NOW()), "
                    "revoke_reason = '迁移清理重复收据' WHERE id = :id"
                ),
                {"id": receipt_id},
            )
        else:
            seen.add(group)

    op.create_unique_constraint(
        "uk_receipt_current_target", "receipt", ["bill_id", "receipt_target_key"]
    )
    op.create_foreign_key(
        "fk_receipt_replacement", "receipt", "receipt", ["replacement_id"], ["id"]
    )


def downgrade() -> None:
    bind = op.get_bind()
    changed = bind.execute(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM receipt "
            "WHERE revoked_at IS NOT NULL OR replacement_id IS NOT NULL LIMIT 1)"
        )
    ).scalar()
    if changed:
        raise RuntimeError("收据已有撤销或重签历史，拒绝降级以避免丢失公开链接审计记录")
    op.drop_constraint("fk_receipt_replacement", "receipt", type_="foreignkey")
    op.drop_constraint("uk_receipt_current_target", "receipt", type_="unique")
    op.drop_column("receipt", "receipt_target_key")
    op.drop_column("receipt", "replacement_id")
    op.drop_column("receipt", "revoke_reason")
    op.drop_column("receipt", "revoked_by")
    op.drop_column("receipt", "revoked_at")
