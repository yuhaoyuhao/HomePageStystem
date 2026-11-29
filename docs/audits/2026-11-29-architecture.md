# 架构治理工作记录

起点为 `frontwhizzy@9317ffa`。本文记录本轮核实的依赖、偏离和验收结果。业务规则明细沿用 [AGENTS.md 的所有者表](../../AGENTS.md)、[领域词汇表](../../CONTEXT.md) 和 [ADR 索引](../adr/README.md)。已有的[专题架构图](../diagrams/drilldown/index.html)可用于按业务深入阅读。

## 依赖与状态所有权

```mermaid
flowchart LR
    UI[Vue 页面与业务组件] --> State[Pinia 和 composables]
    UI --> API[前端 api]
    State --> API
    API --> HTTP[Axios request]
    HTTP --> Routes[FastAPI 路由与依赖]
    Routes --> Read[展示与查询服务]
    Routes --> Write[合同、账单、收付等写服务]
    Read --> Rules[领域规则]
    Write --> Rules
    Routes --> ORM[SQLAlchemy 模型]
    Read --> ORM
    Write --> ORM
    ORM --> DB[(MySQL 8)]
    Time[utils.timez] --> Clock[可注入业务时钟]
    Clock --> Config[部署配置]
```

| 范围 | 所有者、接口与边界 |
|---|---|
| UI、设计规范 | `DESIGN.md` 与 ADR-0009 定义组件选型。页面组合 Nuxt UI、`components/ui`、共享样式和图表；构建检查 token、对比度与组件栈。 |
| 业务模型 | 账期、费用行、房态、逾期、接续按 `domain/` 中的纯函数判断。签约、出账、退租、收退款由相应服务组织事务。自检须保留独立复算。 |
| HTTP 契约 | `api/router.py` 装配认证、业务读时推进和路由，Pydantic 校验输入，`core.response` 包装结果。完整账单、合同摘要、公开收据快照有不同字段和权限。 |
| 客户端状态 | `stores/user` 持有会话，`stores/app` 管理本机偏好，`stores/meta` 管理枚举、配置等共享读数据。页面用 URL 保存可分享筛选，表单保留未提交草稿。 |
| 数据访问、缓存 | ORM 模型和 Alembic 负责持久化。写服务经命名锁、行锁与事务串行业务写入；报表批量聚合。工作台自检摘要有独立缓存及失效规则。 |
| 参数与环境 | `core/config.py` 读取部署环境，`SysConfig` 保存用户可改的业务参数，`SysState` 保存程序推进状态。历史迁移冻结当时的输入和默认值。 |
| 错误与重试 | `core.errors` 和应用异常处理器定义错误码及 HTTP 输出。合同写锁处理有限次数据库重试，收退款处理幂等键，HTTP 客户端负责令牌续期和重放。 |
| 日志、可观测性 | `core.logging` 管运行日志，`services.audit` 管操作日志，`invariants` 检查资金和房态。审计记录的事务边界、限频和隐私要求各异。 |
| 身份权限 | `core.deps` 解析身份和管理员权限，路由声明权限，签名扫描件与公开收据各有授权范围。前端依据服务端角色、状态和动作字段展示入口。 |
| 命名、模块边界 | 业务术语以 `CONTEXT.md` 为准。模型描述存储，领域层计算，服务组织用例；路由可以直接执行简单查询。业务层显式导入不得成环。 |
| 公共设施 | 时间经 `timez.now/today` 或注入的 Clock，真实墙钟取部署时区。金额精度、Excel 转义、序列号与查询字符串各有独立所有者。 |
| 测试、构建和部署 | pytest 规则单测与 MySQL 接口、迁移、并发测试并行分工；金额功能套件单独造库。前端 build 包含静态检查和 Vitest；CI 另跑浏览器、镜像与迁移检查。 |

## 任务池与历次验证

| 项目 | 调用证据与处理 |
|---|---|
| 业务时钟循环 | 已处理。`domain.clock → utils.timez → domain.clock` 原靠函数内延迟导入。现由部署配置解释时区，SystemClock 读取墙钟，业务入口读取当前可替换时钟。删除手写时区缓存，沿用 ZoneInfo 的缓存。 |
| 依赖方向 | 新增 pytest 静态扫描全体 `backend/app` 的显式 Python 导入，含相对导入和函数内导入。检查拓扑、领域与路由/存储边界；不涉及运行时字符串加载。独立复审修正包初始化文件漏检和包重导出误报。 |
| 业务参数 | 首启默认值、读值回退、表单范围在仓库内有多份。核对配置接口的标签、边界、备注、脏值和已有配置，再合并。 |
| 登录态 | 核对 Axios 后备存取器和 Pinia 对三个本机键的所有权，以及刷新失败与登出的行为。 |
| 合同读模型 | 核对列表、单份详情、房间和租客摘要的字段与批量查询语义。不同可见范围需单独验收。 |
| 展示格式 | 核对收退款、收据、报修时间和报表 query。房态看板只接收单值，报表接收重复参数的首项，分别保留。 |

时钟批次在 MySQL 8.2 专属测试库、业务日期 2026-09-29 验证。规则和摘要基线 61 项通过，改后规则、依赖、收付款 74 项通过。修订依赖检查后单独复跑 2 项通过。
