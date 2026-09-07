# 平房租房管理系统 · 产品需求与技术方案

> 版本：v1.0 ｜ 日期：2026-08-30 ｜ 技术栈：Python (FastAPI) + MySQL 8.0 + Vue 3

---

## 1. 项目概述

### 1.1 背景与定位

平房出租业务与楼房小区有显著差异，系统设计必须贴合这些特点：

| 平房业务特点 | 对系统的要求 |
|---|---|
| 以"院落/独栋"为单位，院内多间独立房间分租 | 需要"院落 → 房间"两级房源模型，而不是"小区 → 栋 → 单元 → 房" |
| 每间房独立水表、电表，按月抄表计费 | 抄表模块是一等公民，要能自动算用量、算金额、并入账单 |
| 房东自管，通常无物业 | 报修、维修费用记账由系统承担 |
| 租客流动快，押一付一/付三常见 | 合同生命周期、到期提醒、退租结算要轻快 |
| 房源量小（几间 ~ 几十间）但账目琐碎 | 重心放在"该收多少、收到没有、谁逾期了"的账单管理 |

**定位**：给个体房东 / 小型二房东团队用的轻量级管理系统，围绕 **房 — 客 — 合同 — 账单** 四条主线，回答五个日常问题：

> 谁还住着？该收多少钱？收到没有？哪份合同快到期？哪里坏了要修？

### 1.2 设计目标

1. **好用**：录房态、抄表、登记收款三个高频操作 ≤ 3 步完成；
2. **好看**：卡片化布局 + 状态即颜色 + 数据可视化，参考成熟房产管理产品与 2026 设计趋势；
3. **可靠**：每一笔账可追溯，敏感操作留日志，数据每日备份；
4. **可扩展**：预留租客自助门户（查账单/在线报修）的接口与表结构。

### 1.3 用户角色

| 角色 | 说明 | 核心诉求 |
|---|---|---|
| 管理员（房东本人） | 系统所有者 | 经营全局数据、全部功能权限 |
| 房管员（可选） | 协助收租、带看、抄表 | 抄表、记账、报修跟进，不可见成本与利润数据 |
| 租客（远期 V1.1） | 只读门户 | 查看自己的账单/合同、在线报修 |

---

## 2. 产品需求（PRD）

### 2.1 功能地图

```
平房租房管理系统
├── 工作台 Dashboard      ← KPI 卡片 / 收入趋势 / 房态分布 / 到期日历
├── 房源管理              ← 院落管理 / 房间档案 / 房态看板 / 房间详情
├── 租客管理              ← 租客档案 / 证件信息 / 黑名单
├── 合同管理              ← 新签 / 续约 / 退租 / 到期提醒
├── 抄表与账单 ★核心      ← 月度抄表 / 账单生成 / 收款登记 / 逾期催缴 / 退租结算
├── 报修工单              ← 报修登记 / 流转处理 / 费用记账
├── 统计报表              ← 收入 / 入住率 / 空置分析 / Excel 导出
└── 系统设置              ← 用户权限 / 业务参数 / 操作日志 / 数据备份
```

### 2.2 模块详述

#### 2.2.1 工作台 Dashboard

参照房产管理 dashboard 的行业实践（首屏 4–6 个 KPI、状态灯、渐进式下钻）：

- **KPI 卡片行**（带红/黄/绿状态灯，无需滚动即可判断经营健康度）：
  - 本月应收 / 实收 / **回收率**（实收÷应收，<95% 亮黄灯）
  - 当前**入住率**（在租房间 ÷ 可租房间）
  - **30 天内到期合同数**（点击下钻到期列表）
  - **未处理报修数**
  - **累计欠款金额**（亮红灯则需优先催缴）
- **图表区**：
  - 近 12 个月收入趋势折线图（租金 / 水电分色堆叠）
  - 房间状态分布环形图（空置 / 已预订 / 在租 / 维修 / 停用）
  - 近 6 个月应收 vs 实收对比柱状图
- **待办列表区**：
  - **90 天租约到期日历**（滚动视图，提前应对空置）
  - **逾期账单账龄分桶**（30 / 60 / 90 天）
  - 最新操作动态
- 渐进式披露：卡片和图表均可点击下钻到明细列表页。

#### 2.2.2 房源管理

- **院落管理**：院落名称、地址、照片、默认水电单价、备注。
- **房间档案**：房间号、面积、朝向、月租定价、房间图片（多图上传）、设施清单（独立卫浴 / 空调 / 洗衣机 / 暖气 / 网络…）。
- **房态看板**（首页级页面）：按院落分组的房间卡片墙，状态色区分，支持按状态/院落筛选，一屏看清全部房态。
- **房间详情**（聚合页）：基本信息 + 当前租约 + 历史租约 + 账单记录 + 抄表记录 + 报修记录。

#### 2.2.3 租客管理

- 档案字段：姓名、性别、电话、**身份证号（加密存储）**、紧急联系人、职业、来源渠道、备注。
- 与租约关联，自动区分"在住租客 / 历史租客"。
- **黑名单机制**：欠租、纠纷标记，新签合同时若命中黑名单给出强提醒。

#### 2.2.4 合同（租约）管理

- **新签流程**：选房间 → 选/建租客 → 录入租期、月租、押金、付款周期（月付/季付/半年付/年付）、每期交租日 → 上传合同扫描件 → 生成合同编号。
- **生命周期状态机**：`待生效 → 履行中 → 即将到期（提前 30 天自动标记）→ 已到期`；分支动作：**续约**（生成新租约，房间无缝衔接）、**退租**（进入结算流程）、**提前退租违约**。
- **到期提醒**：工作台日历 + 列表筛选 + 可选短信/微信提醒（V1.1）。

#### 2.2.5 抄表与账单 ★ 平房业务核心

- **月度抄表**：为每个在租房间录入水表 / 电表读数；系统自动计算 `用量 = 本次读数 − 上次读数`、`金额 = 用量 × 单价`（单价取院落默认值，可按房间覆盖）。
- **账单生成**：一键/定时生成当月账单 = 租金 + 水费 + 电费 + 固定费用（网费等），支持手工调整、追加杂费项。
- **收款登记**：登记收款方式（现金/微信/支付宝/银行），支持**部分收款**，自动核销账单，生成收据编号。
- **逾期管理**：超过应缴日自动标记逾期，账龄分桶（30/60/90 天），可记录催缴备注。
- **退租结算**：按实际退租日**按日折算**当期租金与水电，自动生成结算单：`应退押金 = 押金 − 欠缴账单 − 赔偿扣款`。

#### 2.2.6 报修工单

- 报修登记：房间 + 类别（水电 / 门窗 / 家电 / 家具 / 其他）+ 问题描述 + 图片。
- 流转状态机：`待受理 → 处理中（指定处理人）→ 已完成（填写维修费用）`。
- 维修费用自动计入当月成本报表。

#### 2.2.7 统计报表

- 收入报表：月/季/年维度，租金 vs 水电构成，同比环比。
- 入住率曲线：按月历史入住率。
- 空置分析：每间房累计空置天数、空置损失估算（空置天数 × 日租金）。
- 成本报表：维修费用分类统计。
- 全部列表支持 **Excel 导出**。

#### 2.2.8 系统设置

- 用户与权限（RBAC：管理员 / 房管员，按钮级权限）。
- 业务参数：水电单价、逾期标记天数、到期提前提醒天数。
- 操作日志：登录、金额修改、退租结算等敏感操作留痕（操作人、时间、前后值）。
- 数据备份：每日自动 `mysqldump`，保留 30 天。

### 2.3 非功能需求

| 维度 | 要求 |
|---|---|
| 性能 | 常规列表查询 < 500ms（规模：≤ 20 院落 × ≤ 50 房间/院） |
| 安全 | 密码 bcrypt 哈希；身份证号 AES 加密存储；JWT 访问令牌 + 刷新令牌；接口幂等（收款防重复提交） |
| 兼容 | Chrome / Edge / Safari 最近两个大版本；响应式适配平板（方便现场抄表） |
| 可靠 | 每日自动备份；关键金额字段使用 DECIMAL，禁止浮点 |

### 2.4 版本规划

| 版本 | 范围 | 预估工期 |
|---|---|---|
| **MVP (V0.9)** | 登录鉴权、院落/房间、租客、合同、抄表+账单+收款、基础 Dashboard | 4 周 |
| **V1.0** | 报修工单、统计报表、到期/逾期提醒、Excel 导出、操作日志、Docker 部署上线 | +2 周 |
| **V1.1** | 深色主题、批量抄表、合同模板打印、租客自助门户、消息提醒（短信/微信） | 按需 |

---

## 3. 技术方案

### 3.1 总体架构

前后端分离单体架构（规模适中，不上微服务）：

```
┌──────────────┐    HTTP/JSON     ┌──────────────────┐    SQLAlchemy    ┌───────────┐
│  Vue 3 SPA   │ ───────────────► │  FastAPI REST    │ ───────────────► │ MySQL 8.0 │
│  (Nginx 托管) │                  │  API 服务        │                  │  (utf8mb4) │
└──────────────┘                  └──────────────────┘                  └───────────┘
                                         │            ▲
                                         │            └── 本地磁盘/MinIO（房间图片、合同扫描件）
                                         ▼
                                  ┌──────────────────┐
                                  │ APScheduler 定时任务│  每月生成账单 / 标记到期与逾期 / 触发备份
                                  └──────────────────┘
```

- Nginx：托管前端静态资源 + 反向代理 `/api` 到后端；
- Docker Compose 一键部署：`mysql` + `api` + `web` 三个容器。

### 3.2 后端：Python + FastAPI

**选型**：Python 3.12 + FastAPI + Uvicorn。

选 FastAPI 而非 Django/Flask 的理由：
- 接口自动生成 Swagger 文档，前后端联调效率高；
- Pydantic v2 强类型校验，账单金额等关键字段不易出错；
- 轻量、异步、部署简单；本系统体量小，Django Admin 的收益不显著。

| 职责 | 组件 |
|---|---|
| Web 框架 | FastAPI + Uvicorn |
| ORM / 迁移 | SQLAlchemy 2.0 + Alembic |
| 数据校验 | Pydantic v2 |
| 认证鉴权 | JWT（python-jose）+ passlib[bcrypt]，RBAC 依赖注入 |
| 定时任务 | APScheduler（月度账单生成、到期/逾期标记） |
| Excel 导出 | openpyxl |
| 测试 | pytest + httpx |

目录结构：

```
backend/
├── app/
│   ├── api/v1/        # 路由层：auth, courtyards, rooms, tenants, leases,
│   │                  #         bills, meter_readings, payments, repairs, dashboard, users
│   ├── models/        # SQLAlchemy ORM 模型
│   ├── schemas/       # Pydantic 请求/响应 DTO
│   ├── services/      # 业务逻辑：账单计算、退租结算、账龄分桶
│   ├── core/          # 配置、安全(JWT/加密)、依赖注入、异常
│   └── utils/         # 序号生成、Excel、日期工具
├── alembic/           # 数据库迁移
├── tests/
└── pyproject.toml
```

### 3.3 数据库设计（MySQL 8.0 · utf8mb4 · InnoDB）

**ER 关系**：`院落 1—N 房间`；`房间 1—N 租约（历史）`；`租客 1—N 租约`；`租约 1—N 账单`；`账单 1—N 收款记录`；`房间 1—N 抄表记录`；`房间 1—N 报修工单`。

核心表 DDL（摘要）：

```sql
-- 用户
CREATE TABLE sys_user (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  username VARCHAR(50) NOT NULL UNIQUE,
  password_hash VARCHAR(128) NOT NULL,
  real_name VARCHAR(50) NOT NULL,
  phone VARCHAR(20),
  role ENUM('admin','staff') NOT NULL DEFAULT 'staff',
  status TINYINT NOT NULL DEFAULT 1,            -- 1启用 0停用
  last_login_at DATETIME,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) COMMENT '系统用户';

-- 院落
CREATE TABLE courtyard (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  name VARCHAR(100) NOT NULL,
  address VARCHAR(255) NOT NULL,
  images JSON,
  water_price DECIMAL(10,2) NOT NULL DEFAULT 5.00,   -- 元/吨，院落默认单价
  electric_price DECIMAL(10,2) NOT NULL DEFAULT 1.50,-- 元/度
  remark VARCHAR(500),
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) COMMENT '院落';

-- 房间
CREATE TABLE room (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  courtyard_id BIGINT NOT NULL,
  room_no VARCHAR(30) NOT NULL,
  area DECIMAL(6,2),
  rent_price DECIMAL(10,2) NOT NULL,           -- 月租定价
  facilities JSON,                             -- ["独立卫浴","空调",...]
  images JSON,
  status ENUM('vacant','booked','rented','repairing','disabled')
         NOT NULL DEFAULT 'vacant',            -- 空置/已预订/在租/维修中/停用
  water_price DECIMAL(10,2), electric_price DECIMAL(10,2), -- 覆盖院落默认价，NULL则用默认
  remark VARCHAR(500),
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_courtyard_room (courtyard_id, room_no),
  KEY idx_status (status)
) COMMENT '房间';

-- 租客
CREATE TABLE tenant (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  name VARCHAR(50) NOT NULL,
  gender TINYINT,
  phone VARCHAR(20) NOT NULL,
  id_card_no VARBINARY(256),                   -- AES 加密存储
  emergency_contact VARCHAR(100),
  occupation VARCHAR(50),
  source VARCHAR(50),                          -- 来源渠道
  is_blacklist TINYINT NOT NULL DEFAULT 0,
  remark VARCHAR(500),
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_phone (phone)
) COMMENT '租客';

-- 租约（合同）
CREATE TABLE lease (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  lease_no VARCHAR(32) NOT NULL UNIQUE,        -- 合同编号 HT20260830001
  room_id BIGINT NOT NULL,
  tenant_id BIGINT NOT NULL,
  start_date DATE NOT NULL,
  end_date DATE NOT NULL,
  rent_price DECIMAL(10,2) NOT NULL,           -- 签约月租（可与房间定价不同）
  deposit DECIMAL(10,2) NOT NULL,
  payment_cycle ENUM('monthly','quarterly','semiyearly','yearly') NOT NULL DEFAULT 'monthly',
  payment_day TINYINT NOT NULL DEFAULT 1,      -- 每期交租日
  status ENUM('pending','active','expiring','expired','terminated')
         NOT NULL DEFAULT 'pending',           -- 待生效/履行中/即将到期/已到期/已退租
  sign_date DATE,
  checkout_date DATE,                          -- 实际退租日
  contract_files JSON,                         -- 合同扫描件
  remark VARCHAR(500),
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_room (room_id), KEY idx_tenant (tenant_id),
  KEY idx_status_end (status, end_date)
) COMMENT '租约';

-- 账单
CREATE TABLE bill (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  bill_no VARCHAR(32) NOT NULL UNIQUE,
  lease_id BIGINT NOT NULL,
  room_id BIGINT NOT NULL,
  type ENUM('rent','water','electric','gas','network','other','deposit','compensation')
        NOT NULL,                              -- 租金/水/电/燃气/网/其他/押金/赔偿
  period VARCHAR(7),                           -- 账期 '2026-09'
  amount_due DECIMAL(10,2) NOT NULL,
  amount_received DECIMAL(10,2) NOT NULL DEFAULT 0,
  due_date DATE NOT NULL,
  paid_at DATETIME,
  status ENUM('unpaid','partial','paid','overdue','voided') NOT NULL DEFAULT 'unpaid',
  remark VARCHAR(500),
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_lease (lease_id), KEY idx_status_due (status, due_date)
) COMMENT '账单';

-- 抄表记录
CREATE TABLE meter_reading (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  room_id BIGINT NOT NULL,
  meter_type ENUM('water','electric') NOT NULL,
  reading DECIMAL(12,2) NOT NULL,              -- 本次读数
  previous_reading DECIMAL(12,2),              -- 上次读数（退租快照等场景可能为空）
  usage_amount DECIMAL(12,2),                  -- 用量 = 本次 - 上次
  unit_price DECIMAL(10,2) NOT NULL,
  amount DECIMAL(10,2),                        -- 金额 = 用量 × 单价
  reading_date DATE NOT NULL,
  billing_month VARCHAR(7) NOT NULL,
  operator_id BIGINT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_room_type_month (room_id, meter_type, billing_month)
) COMMENT '抄表记录';

-- 收款记录（账单可能多笔收款）
CREATE TABLE payment_record (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  bill_id BIGINT NOT NULL,
  amount DECIMAL(10,2) NOT NULL,
  pay_method ENUM('cash','wechat','alipay','bank') NOT NULL,
  paid_at DATETIME NOT NULL,
  operator_id BIGINT NOT NULL,
  voucher_no VARCHAR(32),                      -- 收据编号
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_bill (bill_id)
) COMMENT '收款记录';

-- 报修工单
CREATE TABLE repair_order (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  order_no VARCHAR(32) NOT NULL UNIQUE,
  room_id BIGINT NOT NULL,
  tenant_id BIGINT,
  category ENUM('plumb','electric','door_window','appliance','furniture','other') NOT NULL,
  description VARCHAR(1000) NOT NULL,
  images JSON,
  priority ENUM('normal','urgent') NOT NULL DEFAULT 'normal',
  status ENUM('pending','processing','done','canceled') NOT NULL DEFAULT 'pending',
  handler VARCHAR(50),
  cost DECIMAL(10,2),
  finished_at DATETIME,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_status (status)
) COMMENT '报修工单';

-- 操作日志
CREATE TABLE operation_log (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  user_id BIGINT NOT NULL,
  module VARCHAR(50) NOT NULL,
  action VARCHAR(50) NOT NULL,
  detail JSON,                                 -- 操作前后值
  ip VARCHAR(45),
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_user_time (user_id, created_at)
) COMMENT '操作日志';
```

**关键状态机**

| 对象 | 状态流转 |
|---|---|
| 房间 | 空置 → 已预订 → 在租 →（退租）空置；任意 → 维修中/停用 |
| 租约 | 待生效 → 履行中 → 即将到期(到期前30天定时任务标记) → 已到期 / 已退租 |
| 账单 | 待收 → 部分已收 → 已收；待收 →（超期）逾期；→ 作废（需权限+日志） |

### 3.4 API 设计规范

- RESTful，统一前缀 `/api/v1`；统一响应体 `{ "code": 0, "message": "ok", "data": {...} }`；
- 分页：`?page=1&pageSize=20` → 返回 `{ items, total }`；
- 认证：`Authorization: Bearer <JWT>`，access token 2h + refresh token 7d；
- 主要端点：

| 端点 | 说明 |
|---|---|
| `POST /auth/login` / `POST /auth/refresh` | 登录 / 刷新令牌 |
| `GET/POST/PUT /courtyards` `DELETE /courtyards/{id}` | 院落 CRUD |
| `GET/POST/PUT /rooms`；`GET /rooms/board` | 房间 CRUD / 房态看板聚合数据 |
| `GET/POST/PUT /tenants`；`GET /tenants/blacklist` | 租客管理 |
| `GET/POST /leases`；`POST /leases/{id}/renew` `/terminate` `/checkout` | 合同新签/续约/退租/结算 |
| `POST /meter-readings/batch`；`GET /meter-readings` | 批量抄表 / 查询 |
| `POST /bills/generate`；`GET /bills`；`POST /bills/{id}/void` | 生成月度账单 / 查询 / 作废 |
| `POST /payments` | 登记收款（幂等） |
| `GET/POST /repairs`；`PUT /repairs/{id}/status` | 报修流转 |
| `GET /dashboard/stats` | 工作台聚合数据（一次请求取 KPI+图表数据） |
| `GET /reports/income` `/occupancy` `/vacancy` `?export=xlsx` | 报表与导出 |
| `GET /users` `/logs` | 用户与操作日志（admin） |

### 3.5 前端：Vue 3

**技术栈**：Vue 3.4 + TypeScript + Vite 5 + Pinia + Vue Router + Element Plus + ECharts 5 + Axios（统一封装）+ UnoCSS/Tailwind（补充原子类）。

**基座模板选型对比**（调研主流开源 Vue3 后台模板）：

| 模板 | 技术栈 | 特点 | 结论 |
|---|---|---|---|
| **Geeker-Admin** | Vue3 + TS + Vite + Pinia + Element Plus | ProTable 二次封装强、按钮级权限、主题配置、文档全、社区活跃 | ✅ **推荐基座**：本系统表格/表单密集，ProTable 收益最大 |
| SoybeanAdmin | Vue3 + Vite + Pinia + UnoCSS | 高颜值、文件路由、主题丰富 | 备选：若更看重颜值可选用 |
| Art Design Pro | Vue3 + Element Plus | 视觉打磨好、组件覆盖 80% 常用场景 | 备选 |
| vue-pure-admin | Vue3 + Element Plus + Tailwind | ESM 规范、精简版 | 备选 |

前端目录结构：

```
frontend/
├── src/
│   ├── api/            # 按模块组织接口
│   ├── views/          # dashboard / courtyard / room / tenant / lease /
│   │                   # bill / meter / repair / report / system
│   ├── components/     # RoomCard / KpiCard / StatusTag / MeterInput 等业务组件
│   ├── stores/         # Pinia（user, app theme）
│   ├── router/         # 动态路由 + 权限守卫
│   ├── styles/         # 设计令牌（色彩/圆角/阴影变量）
│   └── utils/
└── vite.config.ts      # /api 代理到 FastAPI
```

### 3.6 UI 设计规范（基于调研）

设计关键词：**清爽、卡片化、状态即颜色、数据前置**。

**色彩系统**

| 用途 | 色值 |
|---|---|
| 主色（品牌/按钮/选中） | 靛蓝 `#4F46E5` |
| 点缀色（新建/提醒操作） | 暖橙 `#F97316` |
| 成功 / 在租 | 绿 `#10B981` |
| 信息 / 已预订 | 蓝 `#3B82F6` |
| 警告 / 维修中 | 琥珀 `#F59E0B` |
| 危险 / 欠款逾期 | 红 `#EF4444` |
| 中性 / 空置 | 石板灰 `#94A3B8` |
| 页面背景 / 卡片 | `#F6F7FB` / `#FFFFFF`，圆角 12px，轻投影 `0 1px 3px rgba(16,24,40,.06)` |

文字采用 Slate 灰阶（标题 `#0F172A`、正文 `#334155`、次要 `#64748B`）；数字统一 `tabular-nums`，KPI 大数字 28–32px。

**布局骨架**：左侧可折叠菜单（约 200px，图标+文字）+ 顶栏（面包屑、全局搜索、主题切换、用户菜单）+ 内容区。内容区自上而下：KPI 卡片行 → 图表行 → 待办/列表行。

**关键页面设计要点**

1. **工作台**：5 张 KPI 卡片（每张含数值、环比箭头、状态灯），点击卡片下钻；下方左 2/3 收入趋势折线图 + 右 1/3 房态环形图；底部"到期日历 + 逾期账龄"两栏列表。
2. **房态看板**：顶部院落 Tab + 状态筛选器；院落内房间以卡片网格呈现——卡片 = 房间号 + 状态色条 + 租客名/月租/到期日缩略；空置卡片带"立即出租"快捷入口。
3. **房间详情**：顶部房间信息卡（图片轮播 + 设施标签 + 状态），下方 Tab 聚合：当前租约 / 历史租约 / 账单 / 抄表 / 报修。
4. **抄表页**：按院落分组的表格，每行"上次读数 → 本次读数输入框 → 自动算出的用量与金额"实时联动；底部"保存并生成账单"主按钮；支持平板触控（大输入目标）。
5. **账单页**：状态 Tab（全部/待收/部分/已收/逾期）+ 账期选择；行内快捷"收款"按钮弹出收款抽屉（金额自动带出欠款、支持部分收款、选择支付方式）。
6. **表单类页面**（新签合同等）：分步向导式（选房 → 选客 → 条款 → 确认），降低录入出错率。

浅色为主，通过 Element Plus CSS 变量预留深色主题（V1.1）。移动端优先保证工作台与抄表页的可用性。

**调研参考来源**

- 房产 Dashboard KPI 与设计实践（首屏 4–6 KPI、状态灯、账龄分桶、90 天到期视图、按角色分视图）：[Databrain – Property Management Dashboard](https://www.usedatabrain.com/blog/property-management-dashboard)、[RentViewer 设计指南](https://rentviewer.com/blog/property-management-dashboard-that-gets-used)
- 2026 房产后台模板趋势（房源列表/交易/客户门户四类核心页面、明暗双主题、开源方案 MicroRealEstate 的租约-租金-文档功能参考）：[AdminLTE.IO – Real Estate Dashboard Templates 2026](https://adminlte.io/blog/real-estate-dashboard-templates/)；开源功能对标：[MicroRealEstate (GitHub)](https://github.com/MicroRealEstate/MicroRealEstate)
- 视觉灵感：[Dribbble – Property Management](https://dribbble.com/search/property-management)、[Figma Property Management UI Kit](https://www.figma.com/community/file/1423862565654844475)
- Vue3 后台模板对比：[精选 12 款开源美观的 Vue 后台模板（博客园）](https://www.cnblogs.com/Can-daydayup/p/18906398)、[awesome-admin（GitHub）](https://github.com/boyazuo/awesome-admin)
- 业务模块参考：[SpringBoot 大学生租房系统模块设计（阿里云开发者社区）](https://developer.aliyun.com/article/1514812)、[墨刀租房 APP 原型模板](https://modao.cc/ad/blog/rental-app-prototype-template.html)

### 3.7 部署与运维

- `docker-compose.yml` 三容器：`mysql:8.0`（数据卷持久化）、`api`（FastAPI + Uvicorn）、`web`（Nginx 托管前端 dist + 反代 /api）；
- 配置走 `.env`（DB 密码、JWT 密钥、加密密钥），不入库版本控制；
- HTTPS：Caddy 或 Nginx + certbot；
- 备份：宿主机 cron 每日 `mysqldump` → 保留 30 天；
- 日志：Uvicorn access log + 应用结构化日志，Nginx 日志轮转。

---

## 4. 开发计划（参考工期 7 周）

| 阶段 | 时间 | 内容 | 交付物 |
|---|---|---|---|
| **M0 基础搭建** | 第 1 周 | 前后端脚手架、数据库建模与迁移、登录鉴权(RBAC)、前端布局骨架与设计令牌 | 可登录的空系统 + CI/代码规范 |
| **M1 MVP 核心** | 第 2–4 周 | 院落/房间 → 租客 → 合同 → 抄表 → 账单/收款 全链路；房态看板；基础 Dashboard | MVP 可演示、可录入真实数据 |
| **M2 完善增强** | 第 5–6 周 | 报修工单、统计报表与导出、到期/逾期提醒、退租结算打磨、操作日志 | 功能完整的 V1.0 |
| **M3 上线打磨** | 第 7 周 | UI 细节走查（对齐设计规范）、响应式适配、Docker 部署、备份脚本、使用手册 | 生产环境上线 |

MVP 验收标准：录入 1 个院落 5 间房、签 3 份合同、完成一次月度抄表并生成账单、登记收款后 Dashboard 数字全部正确。

---

## 5. 风险与对策

| 风险 | 对策 |
|---|---|
| 月中换租、退租的租金/水电按日折算边界情况多 | 租约起止时强制做抄表快照；折算逻辑集中在 service 层并写单元测试 |
| 收款重复提交导致账目错乱 | 收款接口幂等键 + 操作日志 + 前端防抖 |
| 身份证等敏感信息泄露 | AES 加密存储 + 列表脱敏展示 + RBAC 控制 |
| 需求蔓延（想做成平台） | 严格按 MVP 范围推进，租客门户等放入 V1.1 |
| 单人维护的数据安全 | 每日自动备份 + 异地拷贝；金额字段全部 DECIMAL |

---

## 6. 下一步

1. 确认本计划的模块范围与优先级（特别是：是否需要房管员角色、是否 V1.1 再做租客门户）；
2. 按 M0 启动：初始化 `backend/`（FastAPI 脚手架）与 `frontend/`（Geeker-Admin 基座），建库建表；
3. 开发前先出 5 个关键页面的高保真稿（工作台、房态看板、房间详情、抄表页、账单页），可直接依据 §3.6 的设计要点在 Figma 中绘制。
