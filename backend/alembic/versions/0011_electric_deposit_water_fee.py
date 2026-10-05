"""电费押金 + 水费按人计（ADR-0010）

- lease.electric_deposit：电费押金约定金额，DECIMAL(10,2) **可空**，CHECK (NULL 或 ≥ 0)。
  存量合同留 NULL = 功能上线前的老合同、尚未约定（补开候选）；新签合同一律写数值（含 0）
- lease.adults / lease.children：入住大人数（默认 1，CHECK 1–20）/ 小孩数（默认 0，CHECK 0–20）
- 新表 water_charge：某合同某账期的水费（大人数 × 大人单价 + 小孩数 × 小孩单价，两个单价
  存快照；或直接填金额），唯一键 (lease_id, billing_month)，按账期索引
- sys_config 插入 water_fee_per_adult=15、water_fee_per_child=5、electric_deposit_default=300
  （已存在不覆盖）

**不补开账单**：老合同的电费押金由管理员显式执行
`POST /api/v1/system/electric-deposit-backfill`（可预览、幂等）。迁移只改结构，
不替房东做业务决定。

降级：water_charge 里已有数据时拒绝（水费金额只记在这张表里，删表就丢账）；
没有数据才删表、删列、删三条参数。lease 上的电费押金约定金额随列删除——
电费押金账单本身是普通押金单，旧代码按押金单照常处理。

Revision ID: 0011
Revises: 0010
Create Date: 2026-10-04
"""
import re

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

LEASE_CHECKS = [
    ("ck_lease_electric_deposit_nonneg", "electric_deposit IS NULL OR electric_deposit >= 0",
     "SELECT lease_no FROM lease WHERE electric_deposit < 0 LIMIT 5"),
    ("ck_lease_adults_range", "adults BETWEEN 1 AND 20",
     "SELECT lease_no FROM lease WHERE adults < 1 OR adults > 20 LIMIT 5"),
    ("ck_lease_children_range", "children BETWEEN 0 AND 20",
     "SELECT lease_no FROM lease WHERE children < 0 OR children > 20 LIMIT 5"),
]
CONFIGS = [
    ("water_fee_per_adult", "15", "水费大人单价（元/人/月）"),
    ("water_fee_per_child", "5", "水费小孩单价（元/人/月）"),
    ("electric_deposit_default", "300", "电费押金默认金额（元）"),
]


def _supports_check(version: str) -> bool:
    """同 0006：MySQL 8.0.16 起 CHECK 才生效。"""
    nums = tuple(int(x) for x in re.findall(r"\d+", version)[:3])
    if "mariadb" in version.lower():
        return nums >= (10, 2)
    return nums >= (8, 0, 16)


def _constraint_exists(bind, table: str, name: str) -> bool:
    return bool(
        bind.execute(
            sa.text(
                "SELECT COUNT(*) FROM information_schema.TABLE_CONSTRAINTS "
                "WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = :t AND CONSTRAINT_NAME = :n"
            ),
            {"t": table, "n": name},
        ).scalar()
    )


def upgrade() -> None:
    bind = op.get_bind()
    op.add_column(
        "lease",
        sa.Column("electric_deposit", sa.DECIMAL(10, 2), nullable=True,
                  comment="电费押金(约定)；NULL=老合同未约定"),
    )
    op.add_column(
        "lease",
        sa.Column("adults", sa.SmallInteger(), nullable=False, server_default="1", comment="入住大人数"),
    )
    op.add_column(
        "lease",
        sa.Column("children", sa.SmallInteger(), nullable=False, server_default="0", comment="入住小孩数"),
    )

    # 先查存量再加约束（新列刚以默认值填满，探针是给手工改过表的库兜底）
    version = bind.execute(sa.text("SELECT VERSION()")).scalar() or ""
    if _supports_check(version):
        for name, condition, probe in LEASE_CHECKS:
            if _constraint_exists(bind, "lease", name):
                continue
            rows = bind.execute(sa.text(probe)).fetchall()
            if rows:
                raise RuntimeError(f"存量数据违反新约束 {name}（表 lease），示例：{[r[0] for r in rows]}，请先修正再升级")
            bind.execute(sa.text(f"ALTER TABLE `lease` ADD CONSTRAINT `{name}` CHECK ({condition})"))
    else:
        print(f"[0011] 数据库 {version} 不支持 CHECK 约束，本次跳过 lease 的 CHECK")

    op.create_table(
        "water_charge",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("room_id", sa.BigInteger(), sa.ForeignKey("room.id"), nullable=False),
        sa.Column("lease_id", sa.BigInteger(), sa.ForeignKey("lease.id"), nullable=False),
        sa.Column("billing_month", sa.String(7), nullable=False, comment="账期 YYYY-MM"),
        sa.Column("adults", sa.SmallInteger(), nullable=True, comment="大人数；直接填金额时为空"),
        sa.Column("children", sa.SmallInteger(), nullable=True, comment="小孩数；直接填金额时为空"),
        sa.Column("adult_price", sa.DECIMAL(10, 2), nullable=True, comment="录入时大人单价快照(元/人/月)；直接填金额时为空"),
        sa.Column("child_price", sa.DECIMAL(10, 2), nullable=True, comment="录入时小孩单价快照(元/人/月)；直接填金额时为空"),
        sa.Column("amount", sa.DECIMAL(10, 2), nullable=False, comment="水费金额"),
        sa.Column("remark", sa.String(200), nullable=True),
        sa.Column("operator_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.UniqueConstraint("lease_id", "billing_month", name="uk_water_charge_lease_month"),
        sa.CheckConstraint("amount >= 0", name="ck_water_charge_amount_nonneg"),
        sa.CheckConstraint("adults IS NULL OR adults BETWEEN 1 AND 20", name="ck_water_charge_adults_range"),
        sa.CheckConstraint("children IS NULL OR children BETWEEN 0 AND 20", name="ck_water_charge_children_range"),
        # 不写 mysql_charset：只写字符集不写排序规则时，MySQL 取该字符集的默认排序规则
        # （8.0 是 utf8mb4_0900_ai_ci），而不是库的默认排序规则。库建成 utf8mb4_unicode_ci 时，
        # water_charge.billing_month 与 bill.period 比较会报 1267 Illegal mix of collations。
        # 与 0001 的其它表一样继承库默认值（已跑过旧版 0011 的库由 0012 修正）。
    )
    op.create_index("ix_water_charge_room_id", "water_charge", ["room_id"])
    op.create_index("idx_water_charge_month", "water_charge", ["billing_month"])

    for key, value, remark in CONFIGS:
        exists = bind.execute(sa.text("SELECT COUNT(*) FROM sys_config WHERE `key` = :k"), {"k": key}).scalar()
        if not exists:
            bind.execute(
                sa.text("INSERT INTO sys_config (`key`, value, remark) VALUES (:k, :v, :r)"),
                {"k": key, "v": value, "r": remark},
            )


def downgrade() -> None:
    bind = op.get_bind()
    count = bind.execute(sa.text("SELECT COUNT(*) FROM water_charge")).scalar() or 0
    if count:
        raise RuntimeError(
            f"water_charge 已有 {count} 条水费记录，降级会删表丢账；请先导出并人工处理后再降级"
        )
    # 直接删表（索引随表删除）：单独删 room_id 的索引会撞外键（MySQL 1553）
    op.drop_table("water_charge")
    for name, _condition, _probe in reversed(LEASE_CHECKS):
        if _constraint_exists(bind, "lease", name):
            bind.execute(sa.text(f"ALTER TABLE `lease` DROP CHECK `{name}`"))
    op.drop_column("lease", "children")
    op.drop_column("lease", "adults")
    op.drop_column("lease", "electric_deposit")
    for key, _value, _remark in CONFIGS:
        bind.execute(sa.text("DELETE FROM sys_config WHERE `key` = :k"), {"k": key})
