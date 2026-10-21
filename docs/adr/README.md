# 架构决策记录（ADR）

记录**做过权衡的**决定，以及当时为什么否掉另一个方案。目的是让后来的人（包括做架构评审的人）
不用把同一场讨论再走一遍。

只记「换个做法会很贵」的决定；显而易见的、随时可改的，不必写。

| 编号 | 决定 | 状态 |
|---|---|---|
| [0001](0001-mysql-only.md) | 只用 MySQL，不维护 SQLite 兼容 | 已采纳 |
| [0002](0002-bill-amount-from-charges.md) | 账单金额由费用行项目派生 | 已采纳 |
| [0003](0003-room-status-derived-from-leases.md) | 房态由合同派生，人工状态除外 | 已采纳 |
| [0004](0004-lease-status-advanced-on-read.md) | 合同状态机在读接口推进，不用定时任务 | 已采纳 |
| [0005](0005-deposit-is-not-income.md) | 押金是负债，不计入经营收入 | 已采纳 |
| [0006](0006-hard-delete-with-guards.md) | 租客/房间/院落采用守卫式硬删除 | 已采纳 |
| [0007](0007-refund-admin-only.md) | 收款房管员可做，退款仅限管理员 | 已采纳 |
| [0008](0008-one-owner-per-rule.md) | 每条规则只有一个所有者，写入点不得重推 | 已采纳 |
| [0009](0009-ui-rebuilt-with-nuxt-ui.md) | 全前端使用Nuxt UI新组件体系 | 已采纳 |
| [0010](0010-electric-deposit-and-per-person-water.md) | 电费押金单独开单、退租与房屋押金合并结算；水费按人计 | 已采纳 |
| [0011](0011-motion-single-owner-and-state-change-only.md) | 动效参数单一所有者，动效只用于状态变化 | 已采纳 |
