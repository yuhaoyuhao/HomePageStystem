# AGENTS.md

平房租房管理系统（HomePageStystem）的 agent 导航。这里只负责指路和守住不变量，
细节读下面列出的文档，不要凭直觉重建第二份规则。

## 改代码前必读

1. `README.md` —— 功能总览、部署、测试命令、核心业务规则
2. `CONTEXT.md` —— 领域词汇表，**改名前先改这里**
3. `docs/adr/` —— 已定的架构决定，改行为前先查有没有相关 ADR
4. `DESIGN.md` —— 新增或改动前端页面前必读

## 分层与职责

```
backend/app/
├── domain/      # 纯业务判断，不碰 HTTP、不碰事务（账单类型/费用行项目/逾期/房态派生/时钟）
├── models/      # ORM 模型，14 张表
├── services/    # 业务流程：账单生成、押金结算、收款流水、状态机推进、导入、不变量自检
├── api/v1/      # 路由：鉴权、参数、把请求翻译成 service 调用
├── core/        # 配置、错误码、依赖注入、响应包装
└── utils/       # 时间、加密、序号、Excel 文本安全
frontend/src/
├── views/       # 页面
├── composables/ # useListPage：分页列表的统一形态
└── stores/      # user / app / meta
```

## 不变量（改到相关代码时必须保持）

- **金额**：`Bill.amount_due` 唯一写入口是 `domain/charges.py` 的 `Charges.apply_to`，
  由费用行项目求和得出；减免记成独立 `discount` 行，不倒算回租金行（ADR-0002）
- **房态**：`Room.status` 只由 `domain/occupancy.derive` 从合同派生，维修中/停用是人工意图
  不被覆盖；不要在路由里自行推导房态（ADR-0003）
- **合同状态**：读时推进（每日收敛），`api/router.py` 给业务路由统一挂 `sync_state`；
  新增业务路由时判断是否要进 `business` 列表（ADR-0004）
- **押金**：是负债不是收入，`domain/bill_kind.py` 定义收入口径，报表与 KPI 都用它过滤（ADR-0005）；
  退租时押金抵扣欠缴要落成 `pay_method=deposit` 流水，退回的多缴从收入冲回。
  「收了多少」的两种口径（到账月 / 账期）只在 `services/income.py`（`cash_income_by_month` /
  `period_totals` / `capped_received` / `income_flow_clause`），路由只排版；
  押金台账只在 `services/deposit_settlement.py`（`ledger`）
- **收款/退款**：全部走 `services/payment_service.register_payment`（幂等键 + 行锁 + 方向规则），
  不要在路由里直接改 `amount_received`；退款仅管理员（ADR-0007）
- **删除**：带护栏（有关联数据即拒绝），不要改成级联硬删（ADR-0006）
- **条款**：只有月付、没有固定费用（决定 D1 / D8）。入口校验在 `schemas` 与
  `lease_creation.check_terms`（周期名单 `periods.SIGNABLE_CYCLES`）；季付 / 固定费的出账代码
  **已移除**，不要放开入口也不要重加分支；迁移 0013 在库里残留这类合同时拒绝升级
- **出账并发**：状态推进与 `POST /bills/generate` 在 `lease_lifecycle.lease_write_lock`（MySQL 命名锁）
  里串行（ADR-0004 补充）；新增批量改 `lease` 状态的路径也要进这把锁。新增写路由要么包
  `run_lease_write`，要么在 `tests/test_route_lock_policy.py` 的豁免表里写明理由，否则测试失败
- **行锁顺序**：同一事务里按 房间 → 租客 → 合同 → 账单 取锁，入口只在 `services/locks.py`；
  固定形态用 `lock_*`，其余查询经 `locks.for_update(db, query, 层级)` 加锁；裸 `with_for_update()`
  只允许 `tests/test_lock_order.py` 白名单里的四处（不锁这四张表）。测试开着 `LOCK_ORDER_STRICT=1`，
  层级按根事务计（savepoint 不重置），回头锁前面的层级直接抛 `LockOrderError`；例外只有两条：
  再锁已持有的行、锁已持有房间名下的合同。批量路径逐条调 `locks.new_round`，且必须在 `run_lease_write` 里
- **数据库**：只支持 MySQL 8，测试也跑生产同款 MySQL，不接受 SQLite 兼容层（ADR-0001）；
  迁移失败即拒绝启动，所以迁移里要先查存量数据再加约束

## 自检端点

`GET /api/v1/system/invariants`（管理员）跑账务与房态的不变量校验，
工作台 `/api/v1/dashboard/stats` 的 `integrity` 字段是它的轻量版。
发现违规只报告、不自动修数据；告警写操作日志每天最多一条。

## 测试库与真实库

| | **真实库（业务数据）** | **测试库（每次重建）** |
|---|---|---|
| 地址 | `127.0.0.1:3306`（本机 MySQL） | `127.0.0.1:3307`（容器 `rental-mysql-dev`） |
| 库名 | `rental_system` | `rental_test` |
| 账号 | `rental`（`.env` 的 `DATABASE_URL`） | `root`（`TEST_DATABASE_URL`） |
| 生命周期 | 永久，靠迁移管理 | 每次 pytest 会话开始 `DROP DATABASE` 整库重建；每个用例前后再 `drop_all` / `create_all` 清空所有表 |

- 应用只读 `.env` 的 `DATABASE_URL`，连的永远是真实库；pytest 在 `conftest.py` 里
  把它覆盖成 `TEST_DATABASE_URL`（没设就用内置默认）。
- **库名是唯一可靠的辨别依据**：测试会整库 DROP，指错就是删数据。
  `conftest._assert_test_database` 会拒绝库名不含 `test` 的连接，别绕过它。
- 测试库容器随手会停，报「连不上 MySQL」时 `podman start rental-mysql-dev` 恢复，
  `podman ps -a` 看状态。

## 常用命令

```bash
# 后端（在 backend/ 目录）
# 跑测试前先导出测试库变量：每次会话都会 DROP DATABASE 整库重建，
# 指到真实库(rental_system)等于删业务数据（conftest 护栏会拦，但别依赖它）
export TEST_DATABASE_URL="mysql+pymysql://root:root@127.0.0.1:3307/rental_test?charset=utf8mb4"
# TEST_TODAY 同样必导：test_money_cases*.py 的算例冻结在 2026-09-29（见该文件
# docstring 与 docs/testing/金额逻辑黑盒测试用例.md）。不设就用系统当天日期，
# 账期整体偏移一天，折算/周期/押金那 20 条会集体误报失败——看着像代码坏了，
# 其实是没给日期。CI 与本地都用这个值。
export TEST_TODAY=2026-09-29
../.venv/bin/python -m pytest tests/ -v            # 全量测试（约 700 个，约 13 分钟）
../.venv/bin/python -m pytest tests/test_billing_rules.py -v   # 不碰数据库的规则单测
../.venv/bin/python -m alembic upgrade head        # 迁移（对真实库，慎用）
../.venv/bin/python -m alembic check               # 校验模型与迁移一致

# 前端（在 frontend/ 目录）
npm run dev                                        # 本地开发 5175（vite.config.js strictPort；5173 常被别的项目占用）
npm run build                                      # 构建（内含 lint + 约 580 个前端测试）

# 换测试库实例（库名仍须含 test）
TEST_DATABASE_URL="mysql+pymysql://user:pass@host:3307/other_test" ../.venv/bin/python -m pytest tests/
```

## 约定

- API 一律 `ok(data)` / `paginate(...)` 包装，错误用 `core/errors.py` 的错误码 + `AppError`
- 时间只从 `utils/timez.py` 取，业务时区 `Asia/Shanghai`；模拟某一天用 `domain/clock.py`
- 中文枚举标签只在 `domain/` 定义，前端从 `/api/v1/meta/enums` 取，不要写第二份
- Excel 导出的用户自由文本先过 `utils/excel.py: safe_excel_text`（防公式注入）
- 文件导入先过 `services/import_service.py` 的护栏（大小/解压后大小/sheet 数/列数/行数）
- 新增表结构改动：改模型 → 手写下一个编号的迁移（`alembic/versions/00NN_*.py`）→ `alembic check`

## 规则的所有者（ADR-0008）

**每条规则只有一个所有者，其他地方 import，不重推。** 这条最容易被无意违反：
手边没有那个函数时，把条件表达式手抄进当前文件看起来是合理的。

| 规则 | 唯一所有者 |
|---|---|
| 账期、按日折算、付款周期、某账期的租金行（含超期占用月整月） | `domain/periods.py` |
| 费用行项目、`amount_due` 落盘 | `domain/charges.py` |
| 账单类型的语义（哪些类型算收入） | `domain/bill_kind.py` |
| **收入怎么算（到账月口径的流水分桶与多缴冲回、账期口径的应收 / 封顶实收）** | `services/income.py` |
| 逾期判定与逾期天数、「已退租不再追缴」（只对出账周期单）、账龄分桶 | `domain/overdue.py` |
| 房态派生、可出租判定、新合同初始状态 | `domain/occupancy.py` |
| 金额 / 面积 / 读数的入库上限 | `domain/limits.py` |
| **实收押金、多缴、押金台账、退租算术、押金抵扣欠缴** | `services/deposit_settlement.py` |
| 系统流水的幂等键前缀与拼法（押金抵扣 / 多缴挪抵 / 多缴扣款） | `domain/ledger_keys.py` |
| **退租结算流程（抄表快照、当期折算、作废未来账期、押金收尾、开退还单）** | `services/lease_checkout.py` |
| **超期占用单：到期月重算、续约承接改挂与拆分到期月** | `services/overstay.py` |
| **行锁与锁序（房间 → 租客 → 合同 → 账单）** | `services/locks.py` |
| 应缴日（缴费日、短月取月末、不早于起租日） | `domain/periods.due_date` |
| 合同接续（有无接续合同） | `domain/succession.py` |
| **签约（可出租、黑名单、行锁、重叠含退租占用、初始状态、月付 / 无固定费 / 日期范围）** | `services/lease_creation.py` |
| 日期与账期的合理范围（2000-01-01 ~ 2099-12-31） | `domain/limits.py` |
| **电费押金开单（签约默认值、续约差额、老合同补开）** | `services/lease_creation.py`（实收/结转/退租合并归 `deposit_settlement`） |
| **水费按人计（单价、大人×价+小孩×价、水费记录怎么写、按合同账期汇总水电金额）** | `services/water_fee.py` |
| **水电入账（读数链校验与联动、读数 / 水费锁定的唯一口径、承载账单的水电同步、退租终读、水电单价、某账期要录水电的合同 `entry_leases`、还没录的水电项 `missing_entries`）** | `services/utility_billing.py` |
| 人为作废账单（护栏：已作废 / 押金退还单 / 已有收款） | `services/bill_service.void_bill` |
| 报修工单的维修费账单（何时开单、何时作废、改费用） | `services/repair_billing.py` |
| 审计来源 IP（只认 nginx 写入的 `X-Real-IP`） | `services/audit.client_ip` |

- 页面签约与 Excel 导入走**同一个** `lease_creation.create_lease()`；导入的行级错误靠捕获
  `AppError` 得到，所以错误文案也只有一份
- 自检 `services/invariants.py` 要**独立复算**（自己判自己卷子等于没判），但复算的**输入**
  来自所有者。纯函数（`overpaid()` / `days_overdue()`）可直接共用；涉及取数的部分各自聚合
- 发现别处有副本时**删掉副本**，不要「先两边都留着保证安全」
