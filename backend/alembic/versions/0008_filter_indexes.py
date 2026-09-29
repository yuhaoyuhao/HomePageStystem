"""补齐四处低频但会全表扫的筛选索引

抄表历史按账期、账单页按类型、报修按分类、日志按纯日期——四处列表筛选
此前都只有复合索引且左前缀用不上（EXPLAIN type=ALL）。单表量小时代价无感，
账单与日志只增不减，补上。

Revision ID: 0008
Revises: 0007
Create Date: 2026-09-29
"""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("idx_meter_billing_month", "meter_reading", ["billing_month"])
    op.create_index("idx_bill_type", "bill", ["type"])
    op.create_index("idx_repair_category", "repair_order", ["category"])
    op.create_index("idx_log_created_at", "operation_log", ["created_at"])


def downgrade() -> None:
    op.drop_index("idx_log_created_at", table_name="operation_log")
    op.drop_index("idx_repair_category", table_name="repair_order")
    op.drop_index("idx_bill_type", table_name="bill")
    op.drop_index("idx_meter_billing_month", table_name="meter_reading")
