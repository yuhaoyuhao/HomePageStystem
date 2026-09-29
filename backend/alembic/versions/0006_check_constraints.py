"""账务与合同的 CHECK 约束：金额非负、合同结束晚于开始

约束只加保守项（金额非负、期限合法）。加之前先查存量数据，任何一条违规都中止迁移——
与「迁移失败拒绝启动」的策略一致：宁可不上线，也不带脏数据上线。

已收 ≤ 应收、退款 ≤ 押金这类跨字段关系不进 schema：作废单、历史账单兜底明细等业务口径
会让它们出现误伤，改由 services/invariants.py 的读时自检报告。

Revision ID: 0006
Revises: 0005
Create Date: 2026-09-22
"""
import re

from alembic import op
from sqlalchemy import text

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

# (表, 约束名, CHECK 条件, 存量数据探针)
CONSTRAINTS = [
    ("bill", "ck_bill_amount_due_nonneg", "amount_due >= 0",
     "SELECT bill_no FROM bill WHERE amount_due < 0 LIMIT 5"),
    ("bill", "ck_bill_amount_received_nonneg", "amount_received >= 0",
     "SELECT bill_no FROM bill WHERE amount_received < 0 LIMIT 5"),
    ("lease", "ck_lease_end_after_start", "end_date > start_date",
     "SELECT lease_no FROM lease WHERE end_date <= start_date LIMIT 5"),
    ("lease", "ck_lease_deposit_nonneg", "deposit >= 0",
     "SELECT lease_no FROM lease WHERE deposit < 0 LIMIT 5"),
    ("lease", "ck_lease_rent_nonneg", "rent_price >= 0",
     "SELECT lease_no FROM lease WHERE rent_price < 0 LIMIT 5"),
    ("room", "ck_room_rent_nonneg", "rent_price >= 0",
     "SELECT room_no FROM room WHERE rent_price < 0 LIMIT 5"),
]


def _supports_check(version: str) -> bool:
    """MySQL 8.0.16 起 CHECK 才真正生效（更早版本解析后忽略）；MariaDB 10.2+ 支持。"""
    nums = tuple(int(x) for x in re.findall(r"\d+", version)[:3])
    if "mariadb" in version.lower():
        return nums >= (10, 2)
    return nums >= (8, 0, 16)


def _exists(bind, table: str, name: str) -> bool:
    return bool(
        bind.execute(
            text(
                "SELECT COUNT(*) FROM information_schema.TABLE_CONSTRAINTS "
                "WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = :t AND CONSTRAINT_NAME = :n"
            ),
            {"t": table, "n": name},
        ).scalar()
    )


def upgrade() -> None:
    bind = op.get_bind()
    version = bind.execute(text("SELECT VERSION()")).scalar() or ""
    if not _supports_check(version):
        print(f"[0006] 数据库 {version} 不支持 CHECK 约束（需 MySQL 8.0.16+），本次跳过；建议升级后补跑")
        return
    for table, name, condition, probe in CONSTRAINTS:
        if _exists(bind, table, name):
            continue
        rows = bind.execute(text(probe)).fetchall()
        if rows:
            raise RuntimeError(
                f"存量数据违反新约束 {name}（表 {table}），示例：{[r[0] for r in rows]}。"
                "请先修正这些记录再执行迁移——迁移失败会拒绝启动，不会拿旧数据配新约束跑。"
            )
        bind.execute(text(f"ALTER TABLE `{table}` ADD CONSTRAINT `{name}` CHECK ({condition})"))


def downgrade() -> None:
    bind = op.get_bind()
    for table, name, _condition, _probe in reversed(CONSTRAINTS):
        if _exists(bind, table, name):
            bind.execute(text(f"ALTER TABLE `{table}` DROP CHECK `{name}`"))
