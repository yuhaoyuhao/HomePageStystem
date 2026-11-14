"""删除旧数据兼容：`bill.income_basis` 列，`receipt.snapshot` 改为必填

代码已不再回算旧流水的收入分桶、不再实时生成无快照的收据、不再按 meta 找追加扣款单。
升级前先查存量，库里还有依赖这些兼容分支的数据就**拒绝迁移**（写法同 0013）：

1. 无快照的收据；
2. 计收入却没有 `income_allocation` 的流水（收款、押金抵扣、撤销、普通退款）；
3. 只在 meta `refund_bill_id` 指回退还单、`refund_source_bill_id` 为空的追加扣款单。

降级只恢复列结构，`income_basis` 回到空值，不重建旧基准。

Revision ID: 0019
Revises: 0018
"""
import sqlalchemy as sa
from alembic import op

from app.domain import bill_kind

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

# 不计收入的系统流水类型（与 services/income.income_record_clause 一致）
_NON_INCOME_FLOWS = ("overpaid_offset", "overpaid_carry", "settlement_release")


def _blockers(bind) -> list[str]:
    found = []
    receipts = bind.execute(sa.text("SELECT COUNT(*) FROM receipt WHERE snapshot IS NULL")).scalar()
    if receipts:
        found.append(f"{receipts} 张收据没有快照")
    payments = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM payment_record p JOIN bill b ON b.id = p.bill_id "
            "WHERE p.income_allocation IS NULL AND b.type NOT IN :non_income "
            "AND (p.direction = 'in' OR p.refund_of_payment_id IS NOT NULL) "
            "AND (p.flow_kind IS NULL OR p.flow_kind NOT IN :non_income_flows)"
        ).bindparams(
            sa.bindparam("non_income", expanding=True), sa.bindparam("non_income_flows", expanding=True)
        ),
        {"non_income": list(bill_kind.NON_INCOME_CODES), "non_income_flows": list(_NON_INCOME_FLOWS)},
    ).scalar()
    if payments:
        found.append(f"{payments} 笔计收入的流水没有收入分桶")
    deductions = bind.execute(sa.text(
        "SELECT COUNT(*) FROM bill WHERE type = 'compensation' AND refund_source_bill_id IS NULL "
        "AND JSON_EXTRACT(detail, '$.refund_bill_id') IS NOT NULL"
    )).scalar()
    if deductions:
        found.append(f"{deductions} 张追加扣款单没有 refund_source_bill_id")
    return found


def upgrade() -> None:
    found = _blockers(op.get_bind())
    if found:
        raise RuntimeError(
            "[0019] 拒绝迁移：库里还有旧数据——" + "；".join(found) + "。"
            "本版本已删除这些数据的兼容代码。处理办法：用当前版本重灌数据，或联系开发。"
        )
    op.drop_column("bill", "income_basis")
    op.alter_column(
        "receipt", "snapshot", existing_type=sa.JSON(), nullable=False, comment="签发时冻结的收据内容",
    )


def downgrade() -> None:
    op.alter_column("receipt", "snapshot", existing_type=sa.JSON(), nullable=True, comment=None)
    op.add_column("bill", sa.Column("income_basis", sa.JSON(), comment="迁移时历史收款分摊估算基准"))
