"""baseline：改造前的表结构

已经在跑的库不要执行这一版，直接 `alembic stamp 0001` 打标记，再 `alembic upgrade head`。
全新库则从这里一路建到最新。

Revision ID: 0001
Revises:
Create Date: 2026-09-07
"""
from alembic import op
import sqlalchemy as sa

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

PK = sa.BigInteger().with_variant(sa.Integer, "sqlite")


def upgrade() -> None:
    op.create_table(
        "sys_user",
        sa.Column("id", PK, primary_key=True, autoincrement=True),
        sa.Column("username", sa.String(50), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(128), nullable=False),
        sa.Column("real_name", sa.String(50), nullable=False),
        sa.Column("phone", sa.String(20)),
        sa.Column("role", sa.Enum("admin", "staff", name="user_role"), nullable=False, server_default="staff"),
        sa.Column("status", sa.SmallInteger, nullable=False, server_default="1"),
        sa.Column("last_login_at", sa.DateTime),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
    )
    op.create_table(
        "courtyard",
        sa.Column("id", PK, primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("address", sa.String(255), nullable=False),
        sa.Column("images", sa.JSON),
        sa.Column("water_price", sa.DECIMAL(10, 2), nullable=False, server_default="5"),
        sa.Column("electric_price", sa.DECIMAL(10, 2), nullable=False, server_default="1.5"),
        sa.Column("remark", sa.String(500)),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
    )
    op.create_table(
        "room",
        sa.Column("id", PK, primary_key=True, autoincrement=True),
        sa.Column("courtyard_id", sa.BigInteger, sa.ForeignKey("courtyard.id"), nullable=False, index=True),
        sa.Column("room_no", sa.String(30), nullable=False),
        sa.Column("area", sa.DECIMAL(6, 2)),
        sa.Column("rent_price", sa.DECIMAL(10, 2), nullable=False),
        sa.Column("facilities", sa.JSON),
        sa.Column("images", sa.JSON),
        sa.Column(
            "status",
            sa.Enum("vacant", "booked", "rented", "repairing", "disabled", name="room_status"),
            nullable=False,
            server_default="vacant",
        ),
        sa.Column("water_price", sa.DECIMAL(10, 2)),
        sa.Column("electric_price", sa.DECIMAL(10, 2)),
        sa.Column("remark", sa.String(500)),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.UniqueConstraint("courtyard_id", "room_no", name="uk_courtyard_room"),
    )
    op.create_table(
        "tenant",
        sa.Column("id", PK, primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(50), nullable=False),
        sa.Column("gender", sa.SmallInteger, server_default="1"),
        sa.Column("phone", sa.String(20), nullable=False, index=True),
        sa.Column("id_card_no", sa.Text),
        sa.Column("emergency_contact", sa.String(100)),
        sa.Column("occupation", sa.String(50)),
        sa.Column("source", sa.String(50)),
        sa.Column("is_blacklist", sa.SmallInteger, nullable=False, server_default="0"),
        sa.Column("remark", sa.String(500)),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
    )
    op.create_table(
        "lease",
        sa.Column("id", PK, primary_key=True, autoincrement=True),
        sa.Column("lease_no", sa.String(32), nullable=False, unique=True),
        sa.Column("room_id", sa.BigInteger, sa.ForeignKey("room.id"), nullable=False, index=True),
        sa.Column("tenant_id", sa.BigInteger, sa.ForeignKey("tenant.id"), nullable=False, index=True),
        sa.Column("start_date", sa.Date, nullable=False),
        sa.Column("end_date", sa.Date, nullable=False),
        sa.Column("rent_price", sa.DECIMAL(10, 2), nullable=False),
        sa.Column("deposit", sa.DECIMAL(10, 2), nullable=False, server_default="0"),
        sa.Column(
            "payment_cycle",
            sa.Enum("monthly", "quarterly", "semiyearly", "yearly", name="pay_cycle"),
            nullable=False,
            server_default="monthly",
        ),
        sa.Column("payment_day", sa.SmallInteger, nullable=False, server_default="1"),
        sa.Column(
            "status",
            sa.Enum("pending", "active", "expiring", "expired", "terminated", name="lease_status"),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("sign_date", sa.Date),
        sa.Column("checkout_date", sa.Date),
        sa.Column("contract_files", sa.JSON),
        sa.Column("remark", sa.String(500)),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
    )
    op.create_index("idx_lease_status_end", "lease", ["status", "end_date"])

    op.create_table(
        "bill",
        sa.Column("id", PK, primary_key=True, autoincrement=True),
        sa.Column("bill_no", sa.String(32), nullable=False, unique=True),
        sa.Column("lease_id", sa.BigInteger, sa.ForeignKey("lease.id"), nullable=False, index=True),
        sa.Column("room_id", sa.BigInteger, sa.ForeignKey("room.id"), nullable=False, index=True),
        sa.Column(
            "type",
            sa.Enum(
                "rent", "water", "electric", "gas", "network", "other", "deposit", "compensation", name="bill_type"
            ),
            nullable=False,
        ),
        sa.Column("period", sa.String(7)),
        sa.Column("detail", sa.JSON),
        sa.Column("amount_due", sa.DECIMAL(10, 2), nullable=False),
        sa.Column("amount_received", sa.DECIMAL(10, 2), nullable=False, server_default="0"),
        sa.Column("due_date", sa.Date, nullable=False),
        sa.Column("paid_at", sa.DateTime),
        sa.Column(
            "status",
            sa.Enum("unpaid", "partial", "paid", "overdue", "voided", name="bill_status"),
            nullable=False,
            server_default="unpaid",
        ),
        sa.Column("remark", sa.String(500)),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
    )
    op.create_index("idx_bill_status_due", "bill", ["status", "due_date"])
    op.create_index("idx_bill_period", "bill", ["period"])

    op.create_table(
        "meter_reading",
        sa.Column("id", PK, primary_key=True, autoincrement=True),
        sa.Column("room_id", sa.BigInteger, sa.ForeignKey("room.id"), nullable=False, index=True),
        sa.Column("meter_type", sa.Enum("water", "electric", name="meter_type"), nullable=False),
        sa.Column("reading", sa.DECIMAL(12, 2), nullable=False),
        sa.Column("previous_reading", sa.DECIMAL(12, 2)),
        sa.Column("usage_amount", sa.DECIMAL(12, 2)),
        sa.Column("unit_price", sa.DECIMAL(10, 2), nullable=False),
        sa.Column("amount", sa.DECIMAL(10, 2)),
        sa.Column("reading_date", sa.Date, nullable=False),
        sa.Column("billing_month", sa.String(7), nullable=False),
        sa.Column("operator_id", sa.BigInteger),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.UniqueConstraint("room_id", "meter_type", "billing_month", name="uk_room_type_month"),
    )
    op.create_table(
        "payment_record",
        sa.Column("id", PK, primary_key=True, autoincrement=True),
        sa.Column("bill_id", sa.BigInteger, sa.ForeignKey("bill.id"), nullable=False, index=True),
        sa.Column("amount", sa.DECIMAL(10, 2), nullable=False),
        sa.Column(
            "pay_method",
            sa.Enum("cash", "wechat", "alipay", "bank", name="pay_method"),
            nullable=False,
        ),
        sa.Column("paid_at", sa.DateTime, nullable=False),
        sa.Column("operator_id", sa.BigInteger),
        sa.Column("voucher_no", sa.String(32)),
        sa.Column("idempotency_key", sa.String(64), unique=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
    )
    op.create_index("idx_payment_paid_at", "payment_record", ["paid_at"])

    op.create_table(
        "operation_log",
        sa.Column("id", PK, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.BigInteger, nullable=False),
        sa.Column("module", sa.String(50), nullable=False),
        sa.Column("action", sa.String(50), nullable=False),
        sa.Column("detail", sa.JSON),
        sa.Column("ip", sa.String(45)),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
    )
    op.create_index("idx_log_user_time", "operation_log", ["user_id", "created_at"])

    op.create_table(
        "sys_config",
        sa.Column("key", sa.String(50), primary_key=True),
        sa.Column("value", sa.Text),
        sa.Column("remark", sa.String(200)),
        sa.Column("updated_at", sa.DateTime, server_default=sa.func.now()),
    )
    op.create_table(
        "receipt",
        sa.Column("id", PK, primary_key=True, autoincrement=True),
        sa.Column("code", sa.String(24), nullable=False, unique=True, index=True),
        sa.Column("bill_id", sa.BigInteger, sa.ForeignKey("bill.id"), nullable=False),
        sa.Column("payment_id", sa.BigInteger),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
    )
    op.create_index("idx_receipt_bill_payment", "receipt", ["bill_id", "payment_id"])


def downgrade() -> None:
    for table in (
        "receipt",
        "sys_config",
        "operation_log",
        "payment_record",
        "meter_reading",
        "bill",
        "lease",
        "tenant",
        "room",
        "courtyard",
        "sys_user",
    ):
        op.drop_table(table)
