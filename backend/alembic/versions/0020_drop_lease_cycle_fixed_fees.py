"""删除 `lease.payment_cycle` 与 `lease.fixed_fees` 两列

决定 D1 / D8：平房只有月付、没有固定费用。0013 起出账代码已不读这两列，签约只写
月付和空列表，两列只剩恒定值。入口校验（schemas、`lease_creation.check_terms`）照旧，
传季付或非空固定费用仍是 422。

删列会丢掉列里的值，所以先按 0013 的口径再查一次存量：还有非月付或带固定费用的合同
就**拒绝迁移**。

降级恢复两列，`payment_cycle` 回到 monthly、`fixed_fees` 回到空列表。

Revision ID: 0020
Revises: 0019
"""
import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    has_fees = "(fixed_fees IS NOT NULL AND JSON_TYPE(fixed_fees) = 'ARRAY' AND JSON_LENGTH(fixed_fees) > 0)"
    count = op.get_bind().execute(
        sa.text(f"SELECT COUNT(*) FROM lease WHERE payment_cycle <> 'monthly' OR {has_fees}")
    ).scalar()
    if count:
        raise RuntimeError(
            f"[0020] 拒绝迁移：库里还有 {count} 份非月付或带固定费用的合同，删列会丢掉这些条款。"
            "处理办法：先按 0013 的提示改成月付、清空固定费用，再升级。"
        )
    op.drop_column("lease", "fixed_fees")
    op.drop_column("lease", "payment_cycle")


def downgrade() -> None:
    op.add_column(
        "lease",
        sa.Column(
            "payment_cycle",
            sa.Enum("monthly", "quarterly", "semiyearly", "yearly", name="pay_cycle"),
            nullable=False,
            server_default="monthly",
            comment="付款周期",
        ),
    )
    op.add_column("lease", sa.Column("fixed_fees", sa.JSON(), comment="固定费用项(每月)"))
    op.execute("UPDATE lease SET fixed_fees = JSON_ARRAY()")
