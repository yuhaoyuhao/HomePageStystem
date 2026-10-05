"""收款流水备注 + 押金抵扣支付方式 + 取消合同的退租日归一

1. payment_record.remark：前端收款抽屉一直在提交备注，后端没有列可存，被静默丢弃。
2. payment_record.pay_method 增加 `deposit`（押金抵扣）：退租结算用实收押金冲抵欠缴时
   记的流水。只由结算生成，手工收款的 schema 不放行这个值。现有四个值原样保留。
3. 取消的待生效合同以前把 checkout_date 记成起租日，入住率/空置与出账都把它当成
   「住了 1 天」。现在约定记成起租日前一天（`occupancy.never_occupied_checkout`），
   这里把存量的取消合同归一过来；它们的取消退款单账期同步改到取消当月（= 退款单
   应缴日所在月），否则会落在「退租账期之后」被自检第 7 项当成残留。
   只认取消流程写下的备注「合同取消（未生效）」，真实的 1 天退租不受影响。

Revision ID: 0009
Revises: 0008
Create Date: 2026-10-04
"""
import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

OLD_METHODS = ("cash", "wechat", "alipay", "bank")
NEW_METHODS = (*OLD_METHODS, "deposit")
CANCEL_MARK = "%合同取消（未生效）%"


def upgrade() -> None:
    op.add_column("payment_record", sa.Column("remark", sa.String(255), nullable=True))
    op.alter_column(
        "payment_record",
        "pay_method",
        existing_type=sa.Enum(*OLD_METHODS, name="pay_method"),
        type_=sa.Enum(*NEW_METHODS, name="pay_method"),
        existing_nullable=False,
    )

    # 先改退款单账期（要用到改之前的 checkout_date = start_date 来识别），再改合同
    op.execute(
        sa.text(
            """
            UPDATE bill b JOIN lease l ON l.id = b.lease_id
               SET b.period = DATE_FORMAT(b.due_date, '%Y-%m')
             WHERE l.status = 'terminated'
               AND l.checkout_date = l.start_date
               AND l.remark LIKE :mark
               AND b.type = 'deposit_refund'
               AND b.remark LIKE '合同取消退还%'
            """
        ).bindparams(mark=CANCEL_MARK)
    )
    op.execute(
        sa.text(
            """
            UPDATE lease
               SET checkout_date = DATE_SUB(start_date, INTERVAL 1 DAY)
             WHERE status = 'terminated'
               AND checkout_date = start_date
               AND remark LIKE :mark
            """
        ).bindparams(mark=CANCEL_MARK)
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE lease
               SET checkout_date = start_date
             WHERE status = 'terminated'
               AND checkout_date = DATE_SUB(start_date, INTERVAL 1 DAY)
               AND remark LIKE :mark
            """
        ).bindparams(mark=CANCEL_MARK)
    )
    op.execute(
        sa.text(
            """
            UPDATE bill b JOIN lease l ON l.id = b.lease_id
               SET b.period = DATE_FORMAT(l.start_date, '%Y-%m')
             WHERE l.status = 'terminated'
               AND l.remark LIKE :mark
               AND b.type = 'deposit_refund'
               AND b.remark LIKE '合同取消退还%'
            """
        ).bindparams(mark=CANCEL_MARK)
    )

    # 收窄 ENUM 前先查存量：已有押金抵扣流水时收窄会把值截断成空串，宁可拒绝降级
    conn = op.get_bind()
    used = conn.execute(sa.text("SELECT COUNT(*) FROM payment_record WHERE pay_method = 'deposit'")).scalar()
    if used:
        raise RuntimeError(
            f"payment_record 里有 {used} 条押金抵扣（pay_method=deposit）流水，"
            "降级会丢失它们的支付方式，请先人工处理再降级"
        )
    op.alter_column(
        "payment_record",
        "pay_method",
        existing_type=sa.Enum(*NEW_METHODS, name="pay_method"),
        type_=sa.Enum(*OLD_METHODS, name="pay_method"),
        existing_nullable=False,
    )
    op.drop_column("payment_record", "remark")
