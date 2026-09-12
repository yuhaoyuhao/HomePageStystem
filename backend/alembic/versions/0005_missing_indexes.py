"""补齐三处缺失索引：报修关联网查、收据按流水查、日志按模块筛

RepairOrder.bill_id（转租客账单后从工单反查）、Receipt.payment_id（按收款流水找收据）
完全无索引；OperationLog 按模块筛选时只有 (user_id, created_at) 可用，等于全表扫。

Revision ID: 0005
Revises: 0004
Create Date: 2026-09-12
"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 命名跟 SQLAlchemy index=True 的自动生成名保持一致，alembic check 才认
    op.create_index("ix_repair_order_bill_id", "repair_order", ["bill_id"])
    op.create_index("idx_receipt_payment", "receipt", ["payment_id"])
    op.create_index("idx_log_module_time", "operation_log", ["module", "created_at"])


def downgrade() -> None:
    op.drop_index("idx_log_module_time", table_name="operation_log")
    op.drop_index("idx_receipt_payment", table_name="receipt")
    op.drop_index("ix_repair_order_bill_id", table_name="repair_order")
