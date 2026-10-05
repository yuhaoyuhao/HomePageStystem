"""water_charge 的排序规则对齐库默认值

旧版 0011 建 water_charge 时只写了 `mysql_charset="utf8mb4"`、没写排序规则，MySQL 8 就取
utf8mb4 的默认排序规则 utf8mb4_0900_ai_ci，而不是库的默认值。库建成 utf8mb4_unicode_ci
（其它表都继承它）时，`water_charge.billing_month = bill.period` 这类跨表比较报
1267 Illegal mix of collations，工作台的数据自检整页 500。

这里把 water_charge 转成库的默认字符集与排序规则。已经一致（新装库，或 0011 已修正后建的表）
时什么都不做。降级不还原：错的排序规则没有保留价值。

Revision ID: 0012
Revises: 0011
Create Date: 2026-10-04
"""
import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    schema_charset, schema_collation = bind.execute(sa.text(
        "SELECT DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME "
        "FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = DATABASE()"
    )).one()
    table_collation = bind.execute(sa.text(
        "SELECT TABLE_COLLATION FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'water_charge'"
    )).scalar()
    if table_collation is None or table_collation == schema_collation:
        return
    # 名字来自 information_schema，不是用户输入；仍只接受字母数字下划线，防拼接意外
    for name in (schema_charset, schema_collation):
        if not name.replace("_", "").isalnum():
            raise RuntimeError(f"[0012] 库默认字符集/排序规则名异常：{name!r}")
    op.execute(f"ALTER TABLE water_charge CONVERT TO CHARACTER SET {schema_charset} COLLATE {schema_collation}")


def downgrade() -> None:
    pass
