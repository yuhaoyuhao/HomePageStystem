# 平房租房管理系统

为个体房东 / 小型二房东团队打造的轻量级平房出租管理系统，围绕 **房 — 客 — 合同 — 账单** 四条主线，覆盖：房源、租客、合同、抄表、账单、收款、押金、报修、报表、系统管理。

> 产品需求与技术方案详见 [PLAN.md](./PLAN.md)，界面规范见 [DESIGN.md](./DESIGN.md)（新增页面请先读它），
> 领域词汇见 [CONTEXT.md](./CONTEXT.md)，做过权衡的决定记在 [docs/adr/](./docs/adr/)。

## 功能总览

| 模块 | 能力 |
|---|---|
| 工作台 | 应收/已收/回收率/入住率/到期/逾期/未处理报修/待退押金 8 项 KPI、12 个月收入趋势、房态分布、90 天到期合同、逾期账单、报修待办、最近收付 |
| 房态看板 | 按院落分组的房间卡片墙，状态色（空置/已预订/在租/维修中/停用），到期未退租红色标注，一键"立即出租" |
| 院落与房间 | 院落 CRUD（默认水电单价）、房间档案（定价/面积/设施/单价覆盖）、状态管理、房间详情聚合页 |
| 租客管理 | 档案（身份证 AES 加密 + 默认脱敏 + 管理员按需查看并留痕）、同证件号查重、黑名单与强制签约拦截 |
| 合同管理 | 三步签约向导（新租客与合同同事务创建）、时间段冲突校验、**月/季/半年/年付**、**每月固定费用**、续约、退租结算、到期自动标记 |
| 抄表录入 | 按院落/账期的批量抄表页，自动算用量与金额，已结算账单锁定读数 |
| 账单管理 | 一键生成月度账单（按付款周期出租金、水电按月结算，幂等）、部分收款核销（幂等键 + 行锁防重）、逾期自动标记与账龄分桶、调整/作废、Excel 导出 |
| 押金 | 签约生成押金账单走正常收款，退租按**实收**押金结算，应退部分生成退款单并登记退款；押金台账单列，不混进经营收入 |
| 报修工单 | 登记 → 处理中 → 完成，指派处理人、维修费用，费用可计入房东成本或转为租客账单 |
| 统计报表 | 收入统计（应收/实收/租金/水电/维修成本/净收入）、押金台账、维修成本分类、入住率曲线、空置分析、Excel 导出 |
| 系统设置 | 用户与角色（管理员/房管员，按钮级权限）、到期提醒天数、逾期宽限天数、操作日志、登录锁定解除 |

## 技术栈

- **后端**：Python 3.12 · FastAPI · SQLAlchemy 2.0 · **Alembic** · MySQL 8.0（开发、测试、生产统一）· JWT(bcrypt) · 读时推进的状态机（每日收敛，免定时器）· openpyxl
- **前端**：Vue 3 · Vite · Pinia · Vue Router · Element Plus · ECharts 5 · PWA
- **部署**：Docker Compose（mysql + api + nginx），启动自动执行数据库迁移

```
HomePageStystem/
├── PLAN.md               # 产品需求与技术方案
├── DESIGN.md             # 界面设计规范
├── CONTEXT.md            # 领域词汇表（改名前先改这里）
├── docs/adr/             # 架构决策记录
├── .github/workflows/    # CI：后端(MySQL)+前端+迁移+镜像构建
├── docker-compose.yml    # 生产部署编排
├── backend/              # FastAPI 后端
│   ├── app/domain/       # 领域层：账单类型 / 费用行项目 / 逾期谓词 / 时钟 / 枚举标签
│   ├── app/api/v1/       # 路由（auth/meta/courtyards/rooms/tenants/leases/meters/bills/repairs/dashboard/reports/system）
│   ├── app/models/       # ORM 模型（14 张表）
│   ├── app/services/     # 账单生成 / 押金结算 / 合同状态机 / 业务参数 / 操作日志
│   ├── app/utils/timez.py# 全局时间入口（业务时区，可被时钟替换）
│   ├── alembic/          # 数据库迁移
│   ├── tests/            # 规则单测 + 分模块 HTTP 测试
│   └── scripts/seed_demo.py  # 演示数据
└── frontend/             # Vue3 前端
    ├── src/composables/  # useListPage：分页列表的统一形态
    ├── src/stores/       # user / app / meta（枚举·院落·业务参数）
    └── src/views/        # 工作台/看板/房源/租客/合同/报修/抄表/账单/报表/系统
```

## 部署与启动

```bash
# 首次部署(Linux/macOS，自动装 Docker → 生成随机密钥与初始密码 → 构建 → 启动 → 装每日备份)
./scripts/deploy.sh            # 加 --demo 灌演示数据；--check 只做环境预检
./scripts/deploy.sh --tls example.com --email me@example.com   # 顺带签发证书开 HTTPS

# 日常启停与运维
./scripts/start.sh             # 启动
./scripts/start.sh --build     # 代码更新后重新构建并启动（自动跑迁移）
./scripts/start.sh stop        # 停止(数据保留)
./scripts/start.sh status      # 运行状态
./scripts/start.sh logs        # 跟踪日志(api+web)
./scripts/start.sh backup      # 立即备份(数据库+合同扫描件)并清理 30 天前的旧备份
./scripts/start.sh restore backups/rental_xxx.sql.gz   # 从备份恢复
./scripts/start.sh migrate     # 单独执行数据库迁移

# 本地裸机开发(venv + npm + 本机 MySQL)
./scripts/dev.sh               # 启动 后端8001 + 前端5173
./scripts/dev.sh --mysql       # 顺带用 Docker 起一个开发用 MySQL(3307)
./scripts/dev.sh stop
```

**首次登录**：生产部署由 `deploy.sh` 生成随机初始密码并在部署完成时打印一次（只显示这一回）；
本地开发是 `admin / admin123`。首次登录都会强制要求先改密码才能使用其它功能。演示数据里的账号（`admin`、`xiaowang/staff123`）已关闭强制改密，方便直接体验。

> ⚠️ 不要绕过 `deploy.sh` 直接 `docker compose up`：`JWT_SECRET`、`AES_KEY`、`MYSQL_PASSWORD`、`ADMIN_INIT_PASSWORD` 没有默认值，缺失会直接拒绝启动。这是刻意的——用默认密钥上线等于任何人都能伪造管理员令牌。
> `AES_KEY` 一旦有数据就不能再改，改了已存的身份证号将无法解密。

## 领域层

`backend/app/domain/` 不碰 HTTP、也不碰事务边界，只回答业务问题；路由与服务层从这里取答案，不再各自重写一遍。

| module | 负责 |
|---|---|
| `bill_kind.py` | 账单类型的**全部行为**：中文标签、是否计入收入、是否承载水电、能否手工开单、收付方向。加一个类型只改这里 |
| `charges.py` | 账单的费用行项目。`amount_due` 由行项目求和得出，`apply_to` 是唯一写入口；手工减免记成独立的 `discount` 行，抄表重算水电时不会被冲掉 |
| `overdue.py` | 逾期谓词，一条规则两种求值：单张账单在 Python 里判，列表与统计下推到 SQL |
| `clock.py` | 时钟 interface。生产 `SystemClock`，测试 `FrozenClock`——模拟「第二天再打开系统」不必去数据库改数据 |
| `enums.py` | 其余枚举的中文标签与合同状态常量。前端通过 `/api/v1/meta/enums` 取，不再维护第二份 |
| `occupancy.py` | 房间占用状态由合同派生（`derive`）。此前 5 个写入点各自推导，漏改一处房态就长期错；维修中/停用是人工意图，派生不覆盖 |

**改枚举/类型时只动 `domain/`**：中文标签、收入口径、手工白名单、入参校验的正则全部由它派生。

## 数据库迁移

表结构由 Alembic 管理，`api` 容器启动时自动执行 `alembic upgrade head`；迁移失败则拒绝启动，不会拿旧表结构跑新代码。

```bash
cd backend
../.venv/bin/python -m alembic upgrade head       # 升级到最新
../.venv/bin/python -m alembic current            # 当前版本
../.venv/bin/python -m alembic revision --autogenerate -m "说明"   # 改完模型后生成迁移
../.venv/bin/python -m alembic check              # 校验模型与迁移是否一致
```

从引入迁移之前的旧库升级：entrypoint 会自动识别（有业务表但无 `alembic_version`），先 `alembic stamp 0001` 再升级，不需要手工干预。

## HTTPS

`certs/fullchain.pem` 和 `certs/privkey.pem` 存在时，web 容器启动会自动开 443 并把 80 改成跳转。

```bash
./scripts/deploy.sh --tls example.com --email me@example.com
```

证书 90 天到期，脚本会打印续期命令，建议加进 crontab 每月执行一次。

## 备份

`deploy.sh` 会装一条 cron：每天 03:15 执行 `./scripts/start.sh backup`，**数据库与上传文件（合同扫描件，含身份证）一起备**到 `backups/`（`rental_*.sql.gz` + `rental_uploads_*.tar.gz`；数据库 gzip 压缩、`--single-transaction` 不锁表），保留 30 天，日志在 `backups/cron.log`。备份产出为空时会自动删除并报错，不会让空文件顶掉好备份。

**备份文件在服务器本机，磁盘坏了就一起没了。** 配一份异地同步：在 `.env` 里设 `BACKUP_REMOTE`，
每次备份完会自动推一份过去（留空则跳过，只在本机保留）。

```bash
# rsync 到另一台机器
BACKUP_REMOTE=user@backup-host:/data/rental-backups
# 或对象存储（需要机器上装好 rclone 并配好 remote）
BACKUP_REMOTE=rclone:my-oss:rental-backups
```

同步失败只告警不中断——本机备份已经落地，异地失败不该让备份任务算作失败。

## 核心业务规则

- **账单生成**：按合同付款周期出租金——月付每月一张；季付/半年付/年付在周期起始月出一张覆盖多个月的账单（首末月按天折算）。**水电与固定费用始终按月结算**：月付并入综合账单，非月付单独出一张。已生成的不重复出（幂等）。
- **抄表**：`用量 = 本次 − 上次`（跨月取最近一次读数），`金额 = 用量 × 单价`（房间单价优先，否则院落默认）。承载当月水电的账单已结清后读数锁定。
- **收款**：支持部分收款、多笔累计核销；行锁 + 幂等键防止并发重复入账；收款金额不可超过剩余应缴。
- **押金**：签约生成押金账单走正常收款；退租按**实际收到**的押金结算，没收到就不退。应退部分生成 `押金退还` 单，房东实际退钱后登记退款。押金是负债不是收入，所有收入口径都排除它。
- **逾期**：应缴日 + 宽限天数（系统参数）已过且未结清 → 标记逾期，并按 30/60/90 天账龄分桶。
- **退租结算**：退租抄表快照 → 当期水电按读数出账 → 当期租金与固定费用按 `日均 × 已住天数` 折算 → 未来账期与未收押金单作废 → `应退 = 实收押金 − 欠缴 − 赔偿` → 房间释放（有未生效续约则转"已预订"）。
- **房态**：`空置/已预订/在租` 由合同派生（见 `domain/occupancy.py`），签约、续约、状态机、退租都只调 `sync_rooms` 对齐一次；`维修中/停用` 是人工标记，派生不会覆盖。
- **状态机**：`待生效→履行中→即将到期（提前 N 天，N 可配）→已到期` 由读接口推进，每天收敛执行一次。
  - 待生效合同生效时**房间同步转为在租**；
  - 合同到期**不自动释放房间**（到期 ≠ 人搬走），标记为"到期待退租"并进工作台待办，必须走退租结算或续约；
  - 到期后仍可退租结算、可续约（续约立即生效并接管房间）。

## 安全

- 密码 bcrypt 哈希，最短 8 位；初始密码与管理员重置的密码**首次登录必须修改**（未改前除改密外的接口一律 403）。
- 连续 5 次登录失败锁定账号 15 分钟；nginx 对登录接口另有 10 次/分钟/IP 的限速；管理员可手动解除锁定。
- 身份证号 AES(Fernet) 加密存储，列表页与详情页一律脱敏；管理员显式点击"查看"才返回原文，并记录操作日志。同证件号不允许重复建档（HMAC 摘要比对，不可反推）。
- 合同扫描件等上传文件**不再作为静态目录暴露**，改走 `/api/v1/uploads/...` 鉴权下载（`<img>` 场景支持 `?token=`），文件名与目录按生成规则校验，杜绝路径穿越。
- 令牌解析只有 `core/deps.py:resolve_user` 一处实现，登录态与强制改密闸门对**所有**接口一致（含合同扫描件下载）。
- 认证类错误带机器可读的 `error` 码（见 `core/errors.py`），前端据此分支——不再靠匹配中文提示文案。
- nginx 对登录接口限速 10 次/分钟/IP，对免登录的收据接口限速 60 次/分钟/IP。
- 操作日志记录真实来源 IP（读 `X-Forwarded-For`），关键金额操作留痕。
- 生产模式（`APP_ENV=prod`）关闭 `/docs` 与 OpenAPI，拒绝弱密钥启动。

## 日志

- 开发（`ENV=dev`）输出人类可读的一行，生产（`ENV=prod`）输出单行 JSON 便于采集。
- **每个请求分配一个 id**，贯穿这次请求产生的所有日志，并回写到 `X-Request-Id` 响应头；
  500 响应体里也带 `request_id`。线上有人报错，拿这个 id 就能把整条链路捞出来。
- 未捕获异常的栈进日志，响应只回 id——不把内部细节暴露给调用方。
- `LOG_LEVEL` 可在 `.env` 调整，默认 `INFO`。

## 并发

`api` 容器默认起 2 个 uvicorn worker（`WEB_CONCURRENCY`）。**连接池是每个 worker 一份**，
所以 `DB_POOL_SIZE`（默认 5）是单 worker 的值——调 worker 数时记得一起看，别把 MySQL 的
`max_connections` 顶满。

## 时区

账期、应缴日、逾期判定、单据编号全部走 `app/utils/timez.py` 的业务时区（默认 `Asia/Shanghai`，`.env` 的 `TZ` 可改），容器与 MySQL 时区一并设置。**不要在代码里直接用 `date.today()` / `datetime.now()`**——容器默认 UTC 会让东八区 0–8 点的操作整体差一天。

## 测试

```bash
cd backend  && ../.venv/bin/python -m pytest tests/ -v        # 后端 118 个（需要 MySQL）
cd backend  && ../.venv/bin/python -m pytest tests/test_billing_rules.py -q  # 规则单测，0.07 秒，不需要 MySQL
cd frontend && npm test                                        # 前端 38 个，约 0.8 秒
```

前端测试已接进 `npm run build`：导入检查 → lint → 测试 → 打包，任一步失败都不出产物。

**后端测试按生产同款的 MySQL 跑**，不用 SQLite——DECIMAL 精度、ENUM、`FOR UPDATE`
这些行为两者并不一致，拿 SQLite 测出来的绿灯说明不了生产没问题。

- 测试库 `rental_test` **会自动创建**，不需要手工 `CREATE DATABASE`；每个用例前重建表。
- 需要一个能建库的账号，默认连本机 `root@127.0.0.1:3307`。换实例：
  ```bash
  TEST_DATABASE_URL=mysql+pymysql://user:pass@host:3306/rental_test ../.venv/bin/python -m pytest tests/
  ```
- 没有 MySQL 时，**规则单测仍可单独跑**（它们不碰数据库），连不上会给出带启动命令的提示而不是一串连接错误。

起一个开发用 MySQL：

```bash
./scripts/dev.sh --mysql     # Docker 起在 3307
```

测试分两层：**规则层**直接调纯函数（不起服务、不连库、不建夹具，毫秒级，金额断言精确到分）；**HTTP 层**只测串接、权限与状态流转。

| 文件 | 覆盖内容 |
|---|---|
| `test_billing_rules.py` | 57 个规则单测：金额舍入（ROUND_HALF_UP vs 银行家舍入）、按天折算、账期与付款周期、费用行项目与减免留存、收款拆分、账单类型语义、逾期谓词、时钟 |
| `test_full_flow.py` | 登录鉴权与权限 → 房源/租客 → 签约（押金单）→ 抄表 → 出账（幂等）→ 收款（部分/超额/幂等）→ 工作台 KPI → 退租结算与押金退还 → 押金台账 → 逾期账龄 → 黑名单 → 续约 → 日志/参数/报表/导出 |
| `test_edge_cases.py` | 入参校验、读数倒退、退租作废未来账单与未收押金、有续约时房间转"已预订"、收款精度、手工账单类型限制 |
| `test_lifecycle.py` | 待生效→在租的房态联动、到期不误放房、到期后可退租/可续约、提醒天数参数、状态同步每日一次 |
| `test_billing_cycle.py` | 季付只在周期起始月出租金、水电按月独立出账、固定费用并入与退租折算、逾期宽限、单据编号不撞号 |
| `test_security.py` | 登录锁定与计数重置、强制改密闭环、最后一名管理员保护、上传鉴权与路径穿越、证件号脱敏/查重/留痕、refresh token、健康检查与安全响应头 |
| `test_repairs.py` | 工单流转、房东成本进报表、租客承担自动开账单（幂等）、工作台待办、筛选与删除保护 |
| `test_receipts_export.py` | 免登录收据端点（脱敏、短码幂等、作废即失效、收款归属校验）、两个 Excel 导出的**内容**断言 |

前端（`frontend/src/**/*.spec.js`，只测纯逻辑不测渲染）：

| 文件 | 覆盖内容 |
|---|---|
| `useListPage.spec.js` | 两种返回 shape 归一、空值不发给后端、改筛选回第一页、失败态与重试 |
| `format.spec.js` | 日期的时区安全（`addMonths('2026-01-31', 1)` 落月末而非溢出）、金额格式、`applyEnums` 的标签覆盖与样式保留 |
| `request.spec.js` | 403 认机器码而非中文文案、账号停用不浪费续期、重试不死循环、`fileUrl` 拼 token |
