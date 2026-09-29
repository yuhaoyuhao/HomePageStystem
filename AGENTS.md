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
- **押金**：是负债不是收入，`domain/bill_kind.py` 定义收入口径，报表与 KPI 都用它过滤（ADR-0005）
- **收款/退款**：全部走 `services/payment_service.register_payment`（幂等键 + 行锁 + 方向规则），
  不要在路由里直接改 `amount_received`；退款仅管理员（ADR-0007）
- **删除**：带护栏（有关联数据即拒绝），不要改成级联硬删（ADR-0006）
- **数据库**：只支持 MySQL 8，测试也跑生产同款 MySQL，不接受 SQLite 兼容层（ADR-0001）；
  迁移失败即拒绝启动，所以迁移里要先查存量数据再加约束

## 自检端点

`GET /api/v1/system/invariants`（管理员）跑账务与房态的不变量校验，
工作台 `/api/v1/dashboard/stats` 的 `integrity` 字段是它的轻量版。
发现违规只报告、不自动修数据；告警写操作日志每天最多一条。

## 常用命令

```bash
# 后端（在 backend/ 目录）
../.venv/bin/python -m pytest tests/ -v            # 全量测试，需要 MySQL（默认 127.0.0.1:3307）
../.venv/bin/python -m pytest tests/test_billing_rules.py -v   # 不碰数据库的规则单测
../.venv/bin/python -m alembic upgrade head        # 迁移
../.venv/bin/python -m alembic check               # 校验模型与迁移一致

# 前端（在 frontend/ 盢录）
npm run dev                                        # 本地开发 5173
npm run build                                      # 构建

# 换测试库实例
TEST_DATABASE_URL=mysql+pymysql://root:pass@127.0.0.1:3306/rental_test ../.venv/bin/python -m pytest tests/
```

## 约定

- API 一律 `ok(data)` / `paginate(...)` 包装，错误用 `core/errors.py` 的错误码 + `AppError`
- 时间只从 `utils/timez.py` 取，业务时区 `Asia/Shanghai`；模拟某一天用 `domain/clock.py`
- 中文枚举标签只在 `domain/` 定义，前端从 `/api/v1/meta/enums` 取，不要写第二份
- Excel 导出的用户自由文本先过 `utils/excel.py: safe_excel_text`（防公式注入）
- 文件导入先过 `services/import_service.py` 的护栏（大小/解压后大小/sheet 数/列数/行数）
- 新增表结构改动：改模型 → 手写下一个编号的迁移（`alembic/versions/00NN_*.py`）→ `alembic check`
