# 贡献指南

个体房东 / 小型二房东团队的自用系统，单人维护为主——这里的规约目的不是官僚流程，
而是让「半年后回来的自己」和 AI 协作时少踩坑。

## 环境

```bash
./scripts/dev.sh            # 本地裸机开发：后端 8001 + 前端 5173
./scripts/dev.sh --mysql    # 数据库端口没有 MySQL 时，用 Docker/Podman 临时起一个
```

## 测试

```bash
cd backend && ../.venv/bin/python -m pytest tests/ -v   # 后端全量（生产同款 MySQL）
cd frontend && npm run test                              # 前端 vitest
cd frontend && npm run build                             # check-imports → lint → test → build
```

- 测试库 `rental_test` 不存在会自动创建，每个用例一套干净库
- 不碰数据库的规则单测（`tests/test_billing_rules.py`）可以单独快速跑
- CI 还会验证：迁移从零建库、`alembic check` 模型一致、downgrade/upgrade 往返、
  演示数据可灌、覆盖率 ≥ 80%、pip-audit / npm audit、双镜像可构建

## 改代码前先读

| 文件 | 什么时候读 |
|---|---|
| [DESIGN.md](DESIGN.md) | 新增/修改页面：配色用主题令牌，语义色走 `SEMANTIC`，不写死十六进制 |
| [CONTEXT.md](CONTEXT.md) | 命名领域概念：先对齐词汇表再写代码，改名先改这里 |
| [docs/adr/](docs/adr/README.md) | 动账务口径、状态机、删除策略、权限边界这类「换个做法会很贵」的东西 |

## 代码规约

- **金额**：一律 DECIMAL，经 `domain/charges.py` 行项目求和，不在别处直接写
  `amount_due`；舍入用 `q2`（四舍五入到分）
- **错误**：业务异常抛 `AppError(status, message, error=机器码)`，
  机器码登记在 `core/errors.py`；前端按 `error` 字段分支，永远不要
  `message.includes('中文')`
- **账务规则**写 service 层（`bill_service` / `payment_service`），路由层只做
  鉴权、序列化与操作留痕
- **状态机与房态**：合同状态推进在 `lease_lifecycle`，房态在 `occupancy`，
  读接口推进（免定时器），不要另起一份副本
- **权限**：破坏性与钱出的操作要求管理员（`require_admin`）；
  权限边界的取舍记 ADR
- **时间**：业务时间一律走 `utils/timez` / `domain/clock`，测试可换 FrozenClock；
  不要直接 `datetime.now()`
- **令牌**：任何新「免请求头」的下载场景，走签名直链（`sign_download_path`），
  不要把 access token 拼进 URL

## 提交

- 提交信息用中文说清「为什么」，正文列要点；参考 `git log` 现有风格
- 数据库变更必须走 Alembic（有 downgrade），`alembic check` 必须绿
- 涉及钱、权限、删除策略的决定，顺手补一条 ADR

## 反馈问题

自用系统，直接改或提 issue 都行；报 bug 时带上响应里的 `request_id`
（每个请求的日志都用它串起来）。
