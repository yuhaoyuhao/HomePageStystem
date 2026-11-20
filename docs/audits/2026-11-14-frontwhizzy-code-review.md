# frontwhizzy 分支代码审查报告（2026-11-14）

- **范围**：`git diff main...frontwhizzy`，233 文件，+20055 / −2443，HEAD = `12330f0`，工作区干净。
- **方法**：4 个代码审查员 subagent 按风险分组并行审查，主会话逐条核实全部 High 与主要 Medium。
  原计划走 `ocr` CLI，因 LLM 凭证未配置，改为纯 subagent 审查（当前会话模型）。
- **分组**：① 账务核心（收款/退款/押金/收入/账单状态/自检）② 合同/房态/收据/水电/锁
  ③ 前端全部源码 ④ 迁移/基建/测试脚本/CI。纯文档与设计稿资产（docs/、PNG、HTML 原型）不在审查范围。
- **基线**：`backend/tests/test_billing_rules.py` **58 passed**（`TEST_TODAY=2026-09-29`，不碰数据库）。
  本轮为静态审查，未跑数据库级全量测试。
- **结论**：**3 High / 9 Medium / 19 Low**，另有 1 项待核实、3 项误报已排除。未修改任何代码。

## 摘要

| 优先级 | 数量 | 说明 |
|---|---|---|
| High | 3 | 2 个可直接修的 bug + 1 个需决策的部署阻断（有意取舍） |
| Medium | 9 | 性能/口径/事务边界/凭证语义/测试覆盖缺口 |
| Low | 19 | 注释、措辞、小护栏、非注入式映射等 |

分支整体质量高：规则所有者收拢（ADR-0008）彻底，并发修复（进程门锁、sync 原子提交、
黑名单锁内复检、报修删除行锁）有精确回归覆盖；收据幂等/快照、锁序、迁移护栏、脚本安全
均逐项核实通过。问题集中在**删除旧数据兼容分支时的两处遗漏**和**前端新逻辑的三处口径/字段错误**。

---

## High Priority

### H-1 撤销追加扣款丢失 legacy 多缴流水的冲回（资金不变量回归）

- **位置**：`backend/app/services/refund_adjustment.py:177-179`（`_undo`）
- **问题**：`_undo` 的 kind 白名单只剩 `flows.DEPOSIT`（`deposit_offset`）与
  `flows.DEDUCTION`（`overpaid_deduction`），删掉了 main 上对 `OVERPAID_OFFSET_PREFIX`
  （`ovp-offset` → `overpaid_offset`）流水的冲回，以及 `legacy_overpaid → overpaid_settled`
  的 meta 回补分支（main 版注释明写「功能上线前的旧扣款」）。
- **证据链**：
  - `git show main:backend/app/services/refund_adjustment.py` 的 `_undo` 用
    `RESERVED_KEY_PREFIXES` 三前缀匹配，含 `ovp-offset` 冲回与 `overpaid_settled` 回补。
  - 迁移 `0016_income_snapshots.py:47-52` 会把历史 `ovp-offset` 流水回填成
    `flow_kind='overpaid_offset'`（carry- 后缀的回填成 `overpaid_carry`）。
  - 迁移 `0019_drop_legacy_compat.py:26` 的 `_NON_INCOME_FLOWS` 含 `overpaid_offset`，
    拦截查询把它排除 → **纯多缴抵扣的旧扣款单能通过 0019 升级**（带 `dep-offset` /
    `ovp-deduct` 流水的旧扣款单会被拦，因为 `compensation` 计收入、这两种 kind 不在排除名单）。
- **后果**：撤销这类扣款时流水不冲回，`refund_adjustment.py:190` 却把单置 `voided` →
  `amount_received > 0` 触发自检第 3 项（`invariants.py:129`）；`restored_overpaid` 少算 →
  退还单多缴 meta 少回补，**租客少退钱**。
- **可达性**：窗口窄——仅 pre-D4、且抵扣全部来自多缴（无押金部分）的旧扣款单，
  所在库又没有其他历史收入流水（否则 0019 整体拒绝、强制重灌）。但属资金不变量回归，
  且是「删除旧数据兼容分支」（commit `f1121b9`）时的遗漏，不是有意设计。
- **建议**：白名单加回 `flows.OVERPAID` 并保留 `overpaid_settled` 回补；
  或在 0019 `_blockers` 增加「compensation 单挂 `flow_kind='overpaid_offset'` 流水」的拒绝条件，
  并补一条 legacy 扣款撤销回归测试。

### H-2 抄表页锁定计数恒为 0（字段名错误）

- **位置**：`frontend/src/views/MeterSheet.vue:486`（`roomTally`）
- **问题**：`roomTally` 用 `(row.cells || []).some(c => c.locked)` 判锁定，但行数据只有
  `row.water` / `row.electric`（同文件 476/488/502 行、后端 `meters.py` 行结构均如此；
  `cells` 只在 559 行 `renderStatus` 里局部构造，不在 row 上）。`row.cells` 恒为 undefined。
- **后果**：「已结算锁定」计数永远 0，锁定房间被错算进 done/prefill/blank，
  违背 481 行注释声明的「锁定 > 预填 > 未填 > 已录入」优先级。spec 无 `roomTally` 断言（测试缺口）。
- **建议**：改为 `if ([row.water, row.electric].some((cell) => cell?.locked)) { tally.locked++; continue }`，
  与 `MeterStatus` 的 `cells=[water,electric]` 口径一致，并补一条锁定计数测试。

### H-3 真实库无法升级到本分支（文档明示的有意取舍，需决策）

- **位置**：`backend/alembic/versions/0019_drop_legacy_compat.py:34-46`（`_blockers` 第 2 项）
- **问题**：到账分桶改成「只认写入时快照、绝不回算」，但**全仓没有任何地方回填
  `payment_record.income_allocation`**（grep 仅命中 models/0016/0019/services/tests）。
  0016 只加列并写 `bill.income_basis`，而 `income_basis` 无任何读取方、0019 又把它删掉。
  0019 于是对任何有历史收入流水的库直接拒绝升级，提示「用当前版本重灌数据」。
- **性质**：这是 commit `f1121b9`「删除旧数据兼容分支」的**既定设计**（迁移 docstring 明示），
  不是意外 bug。但真实库 `rental_system` 有历史收款即升不上去。
- **连带**：`settlement_reserved` 同样未回填，`payment_service.py:376` 对 NULL 一律判「无法核实」
  → 普通退款 400。重灌后新流水都会写入该列，此问题随之消失；仅在「未重灌」的假设下成立。
- **建议**：合并/部署前确认真实库的重灌方案与停机步骤；若不想重灌，需把 0019 的拒绝
  换成可执行的补数脚本（0016 按 `income_basis` 逐笔回填 `income_allocation` 与
  `settlement_reserved=0`），并明确写出停机窗口。**需要用户拍板。**

---

## Medium Priority

### M-1 自检快照引擎单连接 + 缓存无防击穿 → 工作台并发 500

- **位置**：`backend/app/services/invariants.py:537-544`，配 `backend/app/core/config.py:51`
- **问题**：快照引擎 `pool_size=1, max_overflow=0`，默认 `pool_timeout=30`。
  `cached_summary`（TTL 60s）无单飞锁，缓存过期时并发请求同时 miss → 全部串行抢这一条连接，
  而 `run_checks` 要跑 8 项全表聚合；排队超 30s 抛 `TimeoutError` → `/dashboard/stats` 500。
  引擎按 URL 永久缓存、从不 dispose。
- **建议**：`max_overflow` 给 2–4 或显式抬高 `pool_timeout`；`cached_summary` 加单飞
  （同 key 只让一个线程重算）；换库/退出时 dispose。

### M-2 报表路由重推「可用房源」规则（ADR-0008 违规）

- **位置**：`backend/app/api/v1/reports.py:76,80`
- **问题**：手写 `current_status != "disabled"` 判「某日是否计入可用房源分母」，
  而该规则唯一所有者是 `room_status_history.is_available_on`（`room_status_history.py:65`，有单测）。
  全仓 `is_available_on` **零生产调用方**，等于在路由里重推第二份规则。
  所有者将来把「维修中」等纳入不可用时，入住率/空置报表静默偏离。
- **建议**：改调 `is_available_on(events, cursor)`（或让所有者暴露区间版），删掉路由里的字面量比较。

### M-3 读端点 forget_summary 提交调用方事务（边界外溢）

- **位置**：`backend/app/services/invariants.py:598` + `backend/app/api/v1/system.py:327`
- **问题**：`forget_summary` 从「只清进程内 dict」变成在调用方请求会话上执行裸 SQL 并 `db.commit()`。
  `GET /system/invariants` 是读端点，现在会提交调用方事务；日后任何挂在同一 session 上、
  位于 `run_checks` 之后的未提交写入都会被顺带提交（与 `test_audit_transaction_boundaries.py`
  关注的边界同类）。
- **建议**：版本行写入放独立短事务，`forget_summary` 只清缓存，提交由调用方决定。

### M-4 收据把应收押金当实收押金印给租客

- **位置**：`frontend/src/views/Receipt.vue:128`（`depositAmount`，57 行标签「本期实收押金」）
- **问题**：把 `charge_lines` 中 deposit/electric_deposit 的 `line.amount` 求和，
  但 `charge_lines.amount` 是**应收口径**（后端 `bill_presentation.py:19` 文档「等于 amount_due」）。
  收据支持部分收款（116 行 stampText「部分收讫」）。押金单未收齐时，凭证会把应收押金当成实收押金。
  同页 `RoomDetail.vue` 已正确用后端 `account_summary.deposit_received`。
- **建议**：最小改法把标签改为「本期押金（应收）」以符其实；若要显示实收，
  需后端在公开快照补 `deposit_received` 字段后引用。

### M-5 工作台房态面板「可租」数含 disabled

- **位置**：`frontend/src/views/Dashboard.vue:140`（`roomTotal`）+ 84 行标签「共 N 间可租」
- **问题**：`roomTotal` 对 `room_status` 全部状态求和（含 disabled）。后端 `dashboard.py:146`
  明确 `rentable = total − disabled` 并注释「前端副行必须用这个数」；同页 151 行入住率副行
  已正确用 `k.rentable_rooms`。`Dashboard.spec.js:36` fixture `{rented:6,vacant:3,disabled:1}`、
  `rentable_rooms:9`，152 行断言「9 间可租」，而新面板会显示「10 间可租」自相矛盾，且该面板无测试。
- **建议**：84 行改用 `kpi.rentable_rooms`（与入住率同分母），或若本意是房间总数则把文案改为「共 N 间房」。

### M-6 签约预览首期应缴日与后端规则不一致 + 租期推导无测试

- **位置**：`frontend/src/views/LeaseCreate.vue:498`（`derivedTerm.firstDue = form.start_date`，189 行标「首期应收」）
- **问题**：后端首期应缴日 `periods.py:118-119` 为 `max(缴费日, 起租日)`；当交租日
  （`payment_day`，1–28）晚于起租日号数时（如 1 号起租、20 号交租）预览日期错误，
  且属对 `due_date` 规则的二次推导。另：整套新租期推导（`computeEndDate`/`applyTermMonths`/
  `derivedTerm`，491–505 行）会算出提交给后端、决定每期账期的 `end_date`，却无任何 spec 覆盖
  （跨年/2 月/月末边界全靠手算）。
- **建议**：`firstDue` 按 `max(payment_day 夹到月末, start_date)` 计算、或直接改标「起租日」；
  并为 `computeEndDate` 补月末/短月/跨年算例测试。

### M-7 抄表预警载入全部历史读数

- **位置**：`backend/app/services/utility_billing.py:131`（`reading_warning_contexts`）
- **问题**：取 `MeterReading.billing_month <= previous_period` 的**全部历史**读数载入 Python 分组，
  但每条合同只用「上账期 + 其链上前一条」两期（151–160 行只取 `candidates[-1]` 与 `chain[row_index-1]`）。
  随系统年限线性增长，且抄表页/批量保存每次都跑。
- **建议**：加下界 `MeterReading.billing_month >= _previous_period(previous_period)`，只取相邻两期，口径不变。

### M-8 押金「只认账单」删除 legacy 回退（有意变更，残余风险窄）

- **位置**：`backend/app/services/deposit_settlement.py:255-271`（`breakdown`）
- **问题**：删除 `_legacy_house_base()` / `house_due_by_lease`，docstring 明示「押金只认账单：
  链上没有某种押金单，那种押金就是 0」，同时删掉唯一覆盖它的
  `test_deposit_settlement_rules.py::test_legacy_lease_without_deposit_bill_keeps_base_after_renewal_raise`。
  没有迁移为「`lease.deposit>0` 且链上无押金单」的老合同补开押金单。
- **可达性**：0019 强制重灌后，新签/续约合同都由 `lease_creation` 开押金单，此场景基本消失；
  残余风险仅限「无收款记录（能通过 0019）的库里 pre-押金单老合同」→ 退租少退押金。
  审查员原评 High，主会话核实 docstring 与 0019 重灌设计后降为 Medium。
- **建议**：确认重灌覆盖该场景，或在 0019 `_blockers` 增加该存量检查；恢复被删用例或补等价回归。

### M-9 到账月「窗口起点前已有流水」回归被删

- **位置**：`backend/tests/test_income_rules.py`（删除 `test_d04_received_before_counts_flows_outside_the_window`）
- **问题**：唯一钉住「报表窗口起点之前还有流水时，累计已收按账单全部流水算」的回归被删，无等价替代。
  新增的 `test_later_bill_adjustment_does_not_reallocate_existing_income` 只覆盖「改单不重分」。
  `split_payment` 的累计差分（`income.py:203-217`）与 `record_checkout_adjustment` 的 `before` 约定
  （`income.py:334-343`，遇退款 `continue` 不累计）是两套口径，靠 telescoping 性质相等，目前无测试钉住。
- **建议**：补「窗口起点前已有收款/退款」的到账月回归，断言三桶之和 = 该笔金额且与全窗口口径一致。

---

## Low Priority（19 项）

### 账务

| # | 位置 | 问题 |
|---|---|---|
| L-1 | `backend/app/services/ledger.py:16-26` | `_PREFIXES` 中 OVERPAID 与 CARRY 同值 `ovp-offset`，`kind_for_prefix` 用 `next()` 取首个匹配，CARRY 永远取不到（现靠 `carry_overpaid` 显式传参绕过）；映射非单射，误用会把转结标成挪抵，进而让 `deposit_settlement.py:480` 误判该合同已结算 |
| L-2 | `backend/app/services/invariants.py:472` | 自检第 8 项缺 `income.py:368` 的作废单排除（`or_(Bill.status!="voided", income_allocation.isnot(None))`），对「作废单 + 无快照」流水误报，而那笔钱并不进收入统计 |
| L-3 | `backend/app/services/deposit_settlement.py:482` | `settled.add(record.settlement_lease_id)` 可能加入 `None`（0016 正则未匹配的历史流水该列为空），且丢掉 main 上 `offset_key_lease(key) or bill_lease` 的兜底，这类合同的多缴会被当成未结算再退一次 |
| L-4 | `backend/app/services/invariants.py:530-534,587-597` | 显式 `sqlite` 短路与非 MySQL ORM 分支（测试替身用），与 ADR-0001「只支持 MySQL 8」措辞冲突，建议注释说明仅限测试替身 |
| L-5 | `backend/tests/test_bill_state.py` | 未覆盖 `bill_state.has_payment_history`（`bill_state.py:69`），而它是 `bill_service.py:92` 作废护栏的唯一判据 |

### 合同 / 收据

| # | 位置 | 问题 |
|---|---|---|
| L-6 | `backend/app/services/overdue.py:60` | `outstanding_by_room` 用 `.all()` 拉全部逾期单在 Python 聚合，可下推 SQL `GROUP BY room_id`；看板单页、规模小，影响有限 |
| L-7 | `backend/app/services/lease_creation.py:379` | 注释仍写「口径与 domain/succession.has_successor_clause 相同」，该函数已移居 services/succession，属陈旧引用 |
| L-8 | `backend/app/services/receipt_service.py:186` | 重签时 `payment_id` 与旧码不符抛 400 却复用 `RECEIPT_NOT_FOUND` 错误码，语义略错位（不影响行为） |
| L-9 | `backend/tests/test_route_lock_policy.py`（set_blacklist 豁免项） | 理由称「租客写入使用行锁」，但 `tenants.py:199` 的 `set_blacklist` 用 `db.get` 无显式 `FOR UPDATE`；竞态实际靠 `create_lease` 锁内复检 + UPDATE 隐式行锁闭合，措辞不够精确（修复本身有效） |

### 前端

| # | 位置 | 问题 |
|---|---|---|
| L-10 | `frontend/src/views/BillList.vue:417` | `depositNet = deposit_received − refund_received` 标「押金结余」，未减押金抵扣欠缴（applied），与报表「在手押金 = 收取−退还−抵扣」口径不一致；若意在表示在手负债则偏高（待核实标签语义） |
| L-11 | `frontend/src/views/LeaseDetail.vue:323` | `const termProgress = computed(...)` 插在 337 行 `import {daysBetween,…todayStr}` 之前；靠 import 提升可运行、essential lint 不报，但组织脆弱、易误改 |
| L-12 | `frontend/src/layout/MainLayout.vue:206` | `roleLabel` 写死「平房一院」，多院落系统里与 `companyName`（取 meta）不一致 |
| L-13 | `frontend/src/views/Login.vue:14` | 该行 `<UFormField>` 顶格、上方注释缩进错乱（纯排版，无 lint 规则拦截） |
| L-14 | `frontend/src/components/ui/BrandLogo.vue:13` | 注释称「琥珀渐变 + glow」，实际代码是纯色 `background: var(--primary)`、无渐变/投影，注释与实现不符 |
| L-15 | `frontend/src/views/Receipt.vue:152` | `chargeRows` 以 `line.code` 作 key，若同一账单出现重复 code 行会撞 key（需确认后端 charge_lines 是否按 code 唯一） |

### 基建 / 脚本

| # | 位置 | 问题 |
|---|---|---|
| L-16 | `backend/alembic/versions/0018_room_availability.py:58` | downgrade 无条件 `drop_table("room_status_history")`，不像 0016/0017 先查存量；降级会丢人工房态历史（影响历史空置报表）。属操作审计而非资金，建议与兄弟迁移一致加护栏 |
| L-17 | `backend/scripts/seed_scenarios.py:2282` | `SET FOREIGN_KEY_CHECKS=0` 未包 try/finally，循环中途异常会让回池连接保持 FK 关闭（conftest 同类操作有 finally）。短命脚本影响小 |
| L-18 | `backend/tests/test_init_db_schema_version.py:24` | 生产启动校验只用 FakeConn/monkeypatch 单测，`_migration_heads()` 真实读 alembic.ini 与 `_assert_migration_head` 的真实 SQL 没有对已迁移库的集成测试（CI 也未设 APP_ENV=prod 跑 init_db） |
| L-19 | `frontend/scripts/check-contrast.mjs:42` | `parse()` 不支持 4 位 hex（#RGBA），若令牌用到会误算；当前令牌似为 6/8 位，影响有限 |

> 另：`backend/alembic/versions/0019_drop_legacy_compat.py:25` 注释写
> `services/income.income_flow_clause`，实际所有者函数名是 `income_record_clause`
> （口径本身一致，仅注释名错）。归入 L 级备注，不单独编号。

---

## 待核实

- **`backend/app/services/lease_checkout.py:43`** — `_carried_adjustments` 将 `refund_discount`
  **全额**带入结算（不随租金折算比例），而 discount/surcharge 按比例。需 charges/bill_state
  所有者确认这是有意口径（疑似正确，无测试反证）。

## 已排除的误报（主会话核实）

1. **RoomBoard 的 120 天「即将到期」**（`frontend/src/views/RoomBoard.vue:509`）：
   审查员原评 High（疑违反 ADR-0008），但 `docs/refactor-ui-v4.md:89` 明写
   「到期日在 120 天内的用 ochre 加粗」，是设计稿有意的视觉窗（提前谈续约），非 bug。
   若担心与后端 `reminder_days` 口径混淆，可考虑做成可配置，但不属缺陷。
2. **0016 回填 `refund_source_bill_id` 的 JOIN 歧义**：审查员提示「同一合同多张退还单时
   MySQL 多行 JOIN 取值不确定」。核实 `0016_income_snapshots.py:65-70` 的 JOIN 条件含
   `JSON_UNQUOTE(JSON_EXTRACT(b.detail,'$.refund_bill_id')) = CAST(r.id AS CHAR)`，
   由 meta 精确匹配到唯一退还单，**不存在多行歧义**。
3. **`format.js rateText` 精度**：跨组提示需确认 6→2 向下截断。第 3 组已逐行核实
   `money/moneyBrief/amountToChinese/rateText/toAmount` 边界正确，极小正数输出 `<0.01%`。

## 已核实无问题的重点区域（不作为问题）

- **ordinary_refund 整数分 + 最大余数分摊**：`cents()` 用 `as_tuple()` 拒非整分/负数/超 `MONEY_MAX`，
  返回 Python int，余数 ≤2，不受 `localcontext().prec` 影响；`plan_refund` 全程 q2、
  `Charges(items, meta)` 深拷贝不改输入；与 `payment_service.py:489` 只在 discount/adjusted_pending
  时 `apply_to` 一致。
- **payment_service 释放/可退算术**：`_unreleased_reserve = reserved + released`（RELEASE 金额为负）正确；
  逐笔 `min(available, amount_i - reserved_i - paid_back_i)` telescoping 后 ≤ available，不会超发；
  RELEASE 流水满足 `ck_payment_refund_shape`、被 `TRANSFER_FLOWS` 排除。撤销保留原 direction，
  负额 "in" 冲回仍计收入，与 `income_record_clause` 一致。
- **收据幂等/快照**：issue/revoke/reissue 均经 `lock_bill` 串行；`uk_receipt_current_target`
  （computed 列，撤销转 NULL）保证「一目标一有效码」；重签带码幂等返回同一替代码；
  `public_snapshot` 只回冻结脱敏快照（不含 remark/电话/证件号），撤销或账单作废即 404。
- **房态不变量**：`RoomStatusIn` 仅允许 vacant/repairing/disabled；`update_room_status` 先 `lock_room`
  再查在租合同、改状态即 record 历史；`delete_room` 增加状态历史护栏（ADR-0006）；
  `floor_plan.validate` 矩形/天井/bool/越界校验正确。
- **锁与并发**：`lease_write_lock` ContextVar 判重入、进程门 + NullPool 专用连接避免池耗尽；
  `sync_lease_status` 标记与推进同事务、`bills.py:279` 在 `run_lease_write` 内 `commit=False` 原子提交；
  `lock_for_signing` 返回刷新对象，黑名单/可出租在锁内复检；裸 `with_for_update` 仅落在白名单 4 文件。
- **迁移**：0015/0016/0017 降级前查存量并拒绝；0016 幂等键解析与 `domain/ledger_keys.offset_key` 逐一吻合；
  0017 生成列 + 唯一索引先去重后建约束、revoked 行 NULL 不冲突；0020 与 0013 同口径查存量。
- **conftest 提速未牺牲隔离**：会话整库重建一次 + 每用例 TRUNCATE（FK 检查有 finally 复位）；
  文件锁防并发，单进程无 xdist。
- **auth/system 加固**：`lock_user`/`lock_admins_and_user` 带 `populate_existing()` 并按 id 排序，
  改密/登出版本复核、末位管理员护栏（含停用）真实有效；imports 由 commit 改 flush 后一次性提交，业务+审计原子。
- **脚本安全**：e2e-senior 强制 `E2E_ALLOW_ISOLATED=1` + 库名含 test + 端口 5190 三重护栏；
  walk/e2e 用 spawn 数组参数无 shell 注入，凭证走环境变量；check-contrast 的 WCAG 亮度/对比度/alpha 合成算法正确。
- **CI 与本地一致**：TEST_TODAY=2026-09-29、MySQL 8、build 串 check:contrast；迁移从零建库 +
  `alembic check` + downgrade 0001 往返 + schema parity 都跑到；pip-audit 两处例外有精确理由与回归测试。
- **前端其余**：`RoomCollectDialog` 删除后全 `frontend/src` 无残留引用；ECharts dispose + resize/theme
  解绑无泄漏；MainLayout 简洁模式退出按钮存在、路由守卫等价、顶栏时钟 interval 已整体移除；
  SimpleHome 用 `k.reminder_days`、48px 触控；RoomDetail `account_summary` 押金口径正确；
  `--primary→--primary-ink` 文本色迁移一致。

## 建议的下一步

1. **先修 H-1、H-2**（可直接修、有精确修法），各补一条回归测试。
2. **H-3 需要用户决策**：真实库重灌方案 vs 补数脚本，合并/部署前必须定。
3. Medium 里 M-2/M-3/M-4/M-5 影响口径与凭证准确性，建议随本分支一并修；
   M-1/M-7 属性能，可排后。
4. 本轮未跑数据库级全量测试；涉及账务/合同/并发/迁移的修复，按 AGENTS.md 在隔离 MySQL
   测试环境（`TEST_DATABASE_URL` 指向 `rental_test`、`TEST_TODAY=2026-09-29`）跑回归后再合并。