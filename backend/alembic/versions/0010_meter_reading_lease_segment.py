"""抄表读数按合同分段：同房同表同月允许多段（月中换租）

月中换租时，上一任的退租终读占了 (房, 表, 月) 唯一键，新租客的月底读数录不进来，
只能改上一任的终读——新租客的用量被记进已退租的结算单，上一任已结清时新租客
干脆录不进。现在读数多一列 lease_id（归属合同），唯一键改成 (房, 表, 月, 合同)。

- lease_key = COALESCE(lease_id, 0) 的存储生成列参与唯一键：MySQL 唯一索引里
  NULL 互不相等，空置期（无合同）读数否则会失去唯一性保护
- 存量回填：读数日期（钳到账期内）当天占用该房的合同；同时有多份取起租最晚的；
  取不到（空置期）留空。旧唯一键保证每房每表每月至多一条，回填不会撞新唯一键
- 降级：若已存在同房同表同月多段，旧唯一键装不下，拒绝降级（不静默删数据）

Revision ID: 0010
Revises: 0009
Create Date: 2026-10-04
"""
import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

# 读数归属日：读数日期钳到账期首末日之间（次月初补录上月读数仍算上月月底）
_MONTH_START = "STR_TO_DATE(CONCAT(m.billing_month, '-01'), '%Y-%m-%d')"
_ATTR_DATE = f"LEAST(GREATEST(m.reading_date, {_MONTH_START}), LAST_DAY({_MONTH_START}))"


def _index_exists(bind, name: str) -> bool:
    return bool(
        bind.execute(
            sa.text(
                "SELECT COUNT(*) FROM information_schema.STATISTICS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'meter_reading' AND INDEX_NAME = :n"
            ),
            {"n": name},
        ).scalar()
    )


def upgrade() -> None:
    bind = op.get_bind()
    # 先探存量：旧唯一键之外若已有重复（手工改过表），新唯一键同样装不下，拒绝上线
    dupes = bind.execute(
        sa.text(
            "SELECT room_id, meter_type, billing_month, COUNT(*) AS n FROM meter_reading "
            "GROUP BY room_id, meter_type, billing_month HAVING n > 1 LIMIT 5"
        )
    ).fetchall()
    if dupes:
        detail = "；".join(f"房间 {r[0]} {r[1]} {r[2]}（{r[3]} 条）" for r in dupes)
        raise RuntimeError(f"meter_reading 存量有同房同表同月的重复读数，请先人工处理再升级：{detail}")

    op.add_column(
        "meter_reading",
        sa.Column("lease_id", sa.BigInteger(), nullable=True, comment="读数归属合同（段）"),
    )
    op.add_column(
        "meter_reading",
        sa.Column(
            "lease_key",
            sa.BigInteger(),
            sa.Computed("coalesce(`lease_id`,0)", persisted=True),
            comment="唯一键用：lease_id 空记 0",
        ),
    )
    op.create_index("ix_meter_reading_lease_id", "meter_reading", ["lease_id"])
    op.create_foreign_key("fk_meter_reading_lease", "meter_reading", "lease", ["lease_id"], ["id"])

    # 回填归属合同：与 services/meter_chain.covering_lease 同一口径（domain/occupancy.occupied_until）——
    # 起租日 ≤ 归属日 ≤ 占用截止日（已退租=退租日；在住含到期未退约=不设上限；待生效=合同结束日），
    # 多份取起租最晚的；取消的合同 checkout_date < start_date，自然落不进区间。
    # 迁移是一次性快照，不 import 应用代码（应用代码以后会变，迁移不能跟着变）
    op.execute(
        sa.text(
            f"""
            UPDATE meter_reading m
               SET m.lease_id = (
                   SELECT l.id FROM lease l
                    WHERE l.room_id = m.room_id
                      AND l.start_date <= {_ATTR_DATE}
                      AND (
                            l.checkout_date >= {_ATTR_DATE}
                         OR (l.checkout_date IS NULL
                             AND (l.status IN ('active', 'expiring', 'expired') OR l.end_date >= {_ATTR_DATE}))
                      )
                    ORDER BY l.start_date DESC, l.id DESC
                    LIMIT 1
               )
            """
        )
    )

    op.create_unique_constraint(
        "uk_room_type_month_lease", "meter_reading", ["room_id", "meter_type", "billing_month", "lease_key"]
    )
    if _index_exists(bind, "uk_room_type_month"):
        op.drop_constraint("uk_room_type_month", "meter_reading", type_="unique")


def downgrade() -> None:
    bind = op.get_bind()
    dupes = bind.execute(
        sa.text(
            "SELECT room_id, meter_type, billing_month, COUNT(*) AS n FROM meter_reading "
            "GROUP BY room_id, meter_type, billing_month HAVING n > 1 LIMIT 5"
        )
    ).fetchall()
    if dupes:
        detail = "；".join(f"房间 {r[0]} {r[1]} {r[2]}（{r[3]} 段）" for r in dupes)
        raise RuntimeError(
            "meter_reading 已有同房同表同月的多段读数（月中换租），旧唯一键 (房, 表, 月) 装不下，"
            f"降级会丢数据，请先人工合并再降级：{detail}"
        )
    op.create_unique_constraint("uk_room_type_month", "meter_reading", ["room_id", "meter_type", "billing_month"])
    op.drop_constraint("uk_room_type_month_lease", "meter_reading", type_="unique")
    op.drop_constraint("fk_meter_reading_lease", "meter_reading", type_="foreignkey")
    op.drop_index("ix_meter_reading_lease_id", table_name="meter_reading")
    op.drop_column("meter_reading", "lease_key")
    op.drop_column("meter_reading", "lease_id")
