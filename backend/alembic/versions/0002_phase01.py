"""阶段 0/1：付款周期、押金流水、固定费用、报修工单、登录安全、并发编号

Revision ID: 0002
Revises: 0001
Create Date: 2026-09-07
"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

PK = sa.BigInteger().with_variant(sa.Integer, "sqlite")

BILL_TYPE_OLD = ("rent", "water", "electric", "gas", "network", "other", "deposit", "compensation")
BILL_TYPE_NEW = (
    "rent",
    "utility",
    "water",
    "electric",
    "gas",
    "network",
    "other",
    "deposit",
    "deposit_refund",
    "compensation",
)


def upgrade() -> None:
    bind = op.get_bind()
    is_mysql = bind.dialect.name == "mysql"

    # ---- 登录安全与强制改密 ----
    with op.batch_alter_table("sys_user") as batch:
        batch.add_column(sa.Column("must_change_password", sa.SmallInteger, nullable=False, server_default="0"))
        batch.add_column(sa.Column("failed_attempts", sa.SmallInteger, nullable=False, server_default="0"))
        batch.add_column(sa.Column("locked_until", sa.DateTime))

    # ---- 证件号查重摘要 ----
    with op.batch_alter_table("tenant") as batch:
        batch.add_column(sa.Column("id_card_hash", sa.String(64)))
    op.create_index("ix_tenant_id_card_hash", "tenant", ["id_card_hash"])

    # ---- 合同固定费用 ----
    with op.batch_alter_table("lease") as batch:
        batch.add_column(sa.Column("fixed_fees", sa.JSON))

    # ---- 账单类型扩展：水电合并账单 + 押金退还 ----
    if is_mysql:
        op.alter_column(
            "bill",
            "type",
            existing_type=sa.Enum(*BILL_TYPE_OLD, name="bill_type"),
            type_=sa.Enum(*BILL_TYPE_NEW, name="bill_type"),
            existing_nullable=False,
        )
    else:
        with op.batch_alter_table("bill") as batch:
            batch.alter_column(
                "type",
                existing_type=sa.Enum(*BILL_TYPE_OLD, name="bill_type"),
                type_=sa.Enum(*BILL_TYPE_NEW, name="bill_type"),
                existing_nullable=False,
            )
    op.create_index("idx_bill_room_period_type", "bill", ["room_id", "period", "type"])

    # ---- 收付方向：押金退还是出账 ----
    with op.batch_alter_table("payment_record") as batch:
        batch.add_column(
            sa.Column(
                "direction",
                sa.Enum("in", "out", name="pay_direction"),
                nullable=False,
                server_default="in",
            )
        )

    # ---- 单据编号序列（替代并发不安全的 COUNT+1） ----
    op.create_table(
        "sys_sequence",
        sa.Column("key", sa.String(40), primary_key=True),
        sa.Column("last_no", sa.Integer, nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime, server_default=sa.func.now()),
    )

    # ---- 报修工单 ----
    op.create_table(
        "repair_order",
        sa.Column("id", PK, primary_key=True, autoincrement=True),
        sa.Column("order_no", sa.String(32), nullable=False, unique=True),
        sa.Column("room_id", sa.BigInteger, sa.ForeignKey("room.id"), nullable=False, index=True),
        sa.Column("lease_id", sa.BigInteger, sa.ForeignKey("lease.id")),
        sa.Column(
            "category",
            sa.Enum("water_electric", "door_window", "appliance", "furniture", "other", name="repair_category"),
            nullable=False,
            server_default="other",
        ),
        sa.Column("title", sa.String(100), nullable=False),
        sa.Column("description", sa.String(1000)),
        sa.Column("images", sa.JSON),
        sa.Column("reporter", sa.String(50)),
        sa.Column(
            "status",
            sa.Enum("pending", "processing", "done", "cancelled", name="repair_status"),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("handler_id", sa.BigInteger),
        sa.Column("handler_name", sa.String(50)),
        sa.Column("cost", sa.DECIMAL(10, 2), nullable=False, server_default="0"),
        sa.Column(
            "cost_bearer",
            sa.Enum("landlord", "tenant", name="repair_bearer"),
            nullable=False,
            server_default="landlord",
        ),
        sa.Column("bill_id", sa.BigInteger),
        sa.Column("result", sa.String(500)),
        sa.Column("created_by", sa.BigInteger),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime),
    )
    op.create_index("idx_repair_status_created", "repair_order", ["status", "created_at"])

    # ---- 历史数据回填 ----
    # 1) 已有单据编号导入序列表，避免升级当天的新单据和历史号撞车
    for prefix, table, column in (("ZD", "bill", "bill_no"), ("HT", "lease", "lease_no"), ("SJ", "payment_record", "voucher_no")):
        op.execute(
            f"""
            INSERT INTO sys_sequence (`key`, last_no)
            SELECT SUBSTR({column}, 1, 10), MAX(CAST(SUBSTR({column}, 11) AS {'UNSIGNED' if is_mysql else 'INTEGER'}))
            FROM {table}
            WHERE {column} LIKE '{prefix}%' AND LENGTH({column}) = 13
            GROUP BY SUBSTR({column}, 1, 10)
            """
            if is_mysql
            else f"""
            INSERT INTO sys_sequence ("key", last_no)
            SELECT SUBSTR({column}, 1, 10), MAX(CAST(SUBSTR({column}, 11) AS INTEGER))
            FROM {table}
            WHERE {column} LIKE '{prefix}%' AND LENGTH({column}) = 13
            GROUP BY SUBSTR({column}, 1, 10)
            """
        )
    # 2) 现存账单默认按已收方向记账
    op.execute("UPDATE payment_record SET direction = 'in' WHERE direction IS NULL")


def downgrade() -> None:
    bind = op.get_bind()
    is_mysql = bind.dialect.name == "mysql"

    op.drop_index("idx_repair_status_created", table_name="repair_order")
    op.drop_table("repair_order")
    op.drop_table("sys_sequence")
    with op.batch_alter_table("payment_record") as batch:
        batch.drop_column("direction")
    op.drop_index("idx_bill_room_period_type", table_name="bill")
    if is_mysql:
        op.execute("UPDATE bill SET type = 'other' WHERE type IN ('utility', 'deposit_refund')")
        op.alter_column(
            "bill",
            "type",
            existing_type=sa.Enum(*BILL_TYPE_NEW, name="bill_type"),
            type_=sa.Enum(*BILL_TYPE_OLD, name="bill_type"),
            existing_nullable=False,
        )
    with op.batch_alter_table("lease") as batch:
        batch.drop_column("fixed_fees")
    op.drop_index("ix_tenant_id_card_hash", table_name="tenant")
    with op.batch_alter_table("tenant") as batch:
        batch.drop_column("id_card_hash")
    with op.batch_alter_table("sys_user") as batch:
        batch.drop_column("locked_until")
        batch.drop_column("failed_attempts")
        batch.drop_column("must_change_password")
