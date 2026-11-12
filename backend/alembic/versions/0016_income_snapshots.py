"""Freeze the legacy allocation basis and record new payment and settlement facts."""
import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("bill", sa.Column("income_basis", sa.JSON(), comment="迁移时历史收款分摊估算基准"))
    op.add_column("bill", sa.Column("refund_source_bill_id", sa.BigInteger()))
    op.create_index("ix_bill_refund_source_bill_id", "bill", ["refund_source_bill_id"])
    op.create_foreign_key("fk_bill_refund_source", "bill", "bill", ["refund_source_bill_id"], ["id"])
    op.add_column("payment_record", sa.Column("income_allocation", sa.JSON(), comment="不可变的逐笔到账分摊"))
    op.add_column("payment_record", sa.Column("settlement_reserved", sa.DECIMAL(10, 2), comment="结算已占用的本笔款项；NULL 表示尚未核实"))
    op.add_column("payment_record", sa.Column("flow_kind", sa.String(24)))
    op.add_column("payment_record", sa.Column("settlement_lease_id", sa.BigInteger()))
    op.add_column("payment_record", sa.Column("carry_source_bill_id", sa.BigInteger()))
    op.create_index("ix_payment_record_flow_kind", "payment_record", ["flow_kind"])
    op.create_index("ix_payment_record_settlement_lease_id", "payment_record", ["settlement_lease_id"])
    op.create_index("ix_payment_record_carry_source_bill_id", "payment_record", ["carry_source_bill_id"])
    op.create_foreign_key("fk_payment_carry_source", "payment_record", "bill", ["carry_source_bill_id"], ["id"])
    op.create_table(
        "income_adjustment",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("bill_id", sa.BigInteger(), sa.ForeignKey("bill.id"), nullable=False),
        sa.Column("recognized_on", sa.Date(), nullable=False),
        *(sa.Column(bucket, sa.DECIMAL(14, 2), nullable=False) for bucket in ("rent", "utility", "other")),
    )
    op.create_index("ix_income_adjustment_bill_id", "income_adjustment", ["bill_id"])
    op.create_index("ix_income_adjustment_recognized_on", "income_adjustment", ["recognized_on"])
    # 旧流水未保存原始分配。冻结升级前能核实的账单基准，不改写原流水。
    op.execute("""
        UPDATE bill b SET income_basis = JSON_OBJECT('due', CAST(b.amount_due AS CHAR), 'detail', b.detail,
            'last_payment_id', (SELECT MAX(p.id) FROM payment_record p WHERE p.bill_id = b.id))
        WHERE b.type NOT IN ('deposit', 'deposit_refund')
          AND EXISTS (SELECT 1 FROM payment_record p WHERE p.bill_id = b.id)
    """)
    op.execute("""
        UPDATE payment_record p
        LEFT JOIN lease l ON l.id = CASE
          WHEN p.idempotency_key REGEXP '^(dep-offset|ovp-offset|ovp-deduct):[0-9]{1,18}:'
          THEN CAST(SUBSTRING_INDEX(SUBSTRING_INDEX(p.idempotency_key, ':', 2), ':', -1) AS UNSIGNED)
        END
        SET p.flow_kind = CASE SUBSTRING_INDEX(p.idempotency_key, ':', 1)
            WHEN 'dep-offset' THEN 'deposit_offset'
            WHEN 'ovp-deduct' THEN 'overpaid_deduction'
            WHEN 'ovp-offset' THEN IF(SUBSTRING_INDEX(p.idempotency_key, ':', -1) LIKE 'carry-%',
                                     'overpaid_carry', 'overpaid_offset')
          END,
          p.settlement_lease_id = l.id
        WHERE p.pay_method = 'deposit'
          AND p.idempotency_key REGEXP '^(dep-offset|ovp-offset|ovp-deduct):[0-9]{1,18}:[0-9]+(:.*)?$'
    """)
    op.execute("""
        UPDATE payment_record p JOIN bill b ON b.id = CASE
          WHEN SUBSTRING_INDEX(p.idempotency_key, ':', -1) REGEXP '^carry-[0-9]{1,18}$'
          THEN CAST(SUBSTRING_INDEX(p.idempotency_key, 'carry-', -1) AS UNSIGNED)
        END
        SET p.carry_source_bill_id = b.id
        WHERE p.flow_kind = 'overpaid_carry'
    """)
    op.execute("""
        UPDATE bill b JOIN bill r ON r.type = 'deposit_refund' AND r.lease_id = b.lease_id
         AND JSON_UNQUOTE(JSON_EXTRACT(b.detail, '$.refund_bill_id')) = CAST(r.id AS CHAR)
        SET b.refund_source_bill_id = r.id
        WHERE b.type = 'compensation'
    """)


def downgrade() -> None:
    if op.get_context().as_sql or op.get_bind().execute(sa.text("""
        SELECT EXISTS (SELECT 1 FROM income_adjustment) OR
               EXISTS (SELECT 1 FROM payment_record WHERE income_allocation IS NOT NULL OR settlement_reserved IS NOT NULL)
    """)).scalar():
        raise RuntimeError("已有到账分摊或结算记录，拒绝丢弃资金追溯信息")
    op.drop_table("income_adjustment")
    op.drop_constraint("fk_payment_carry_source", "payment_record", type_="foreignkey")
    op.drop_index("ix_payment_record_carry_source_bill_id", table_name="payment_record")
    op.drop_index("ix_payment_record_settlement_lease_id", table_name="payment_record")
    op.drop_index("ix_payment_record_flow_kind", table_name="payment_record")
    for name in ("carry_source_bill_id", "settlement_lease_id", "flow_kind", "settlement_reserved", "income_allocation"):
        op.drop_column("payment_record", name)
    op.drop_constraint("fk_bill_refund_source", "bill", type_="foreignkey")
    op.drop_index("ix_bill_refund_source_bill_id", table_name="bill")
    op.drop_column("bill", "refund_source_bill_id")
    op.drop_column("bill", "income_basis")
