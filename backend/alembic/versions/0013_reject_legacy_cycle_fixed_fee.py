"""安全阀：库里还有非月付 / 带固定费用的合同时拒绝升级

决定 D1 / D8：平房只有月付、没有固定费用。季付 / 半年付 / 年付的周期单与固定费用的计算代码
在本版本已经删除。库里若还留着这类历史合同，删码之后它们会被静默按「月付、无固定费用」
计费——金额悄悄变了，没有任何报错。所以升级时先查存量：有就**拒绝迁移**（迁移失败即拒绝启动，
见 AGENTS.md），逼人先处理，再升级。

没有存量则什么也不做；不改表结构（`payment_cycle` 枚举列与 `fixed_fees` JSON 列照旧保留）。
降级什么也不做。

Revision ID: 0013
Revises: 0012
Create Date: 2026-10-05
"""
import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

# 报错里最多列出多少份合同号（其余只给个数）
_LIST_LIMIT = 50


def upgrade() -> None:
    bind = op.get_bind()
    has_fees = "(fixed_fees IS NOT NULL AND JSON_TYPE(fixed_fees) = 'ARRAY' AND JSON_LENGTH(fixed_fees) > 0)"
    rows = bind.execute(sa.text(
        f"SELECT lease_no, payment_cycle, {has_fees} AS has_fees FROM lease "
        f"WHERE (payment_cycle IS NOT NULL AND payment_cycle <> 'monthly') OR {has_fees} "
        "ORDER BY id"
    )).all()
    if not rows:
        return
    listed = "、".join(
        f"{no}（{cycle}{'，带固定费用' if fees else ''}）"
        for no, cycle, fees in rows[:_LIST_LIMIT]
    )
    more = f" 等共 {len(rows)} 份" if len(rows) > _LIST_LIMIT else f"，共 {len(rows)} 份"
    raise RuntimeError(
        "[0013] 拒绝迁移：库里还有非月付或带固定费用的合同——" + listed + more + "。"
        "本版本已删除季付 / 半年付 / 年付与固定费用的计费代码，带着它们升级会让这些合同被静默按"
        "月付、无固定费用计费。处理办法：先在库里把这些合同的 payment_cycle 改成 'monthly'、"
        "fixed_fees 清空（改前请先核对未出账的账期与已出账单，必要时人工调整），再重新升级；"
        "或联系开发。"
    )


def downgrade() -> None:
    pass
