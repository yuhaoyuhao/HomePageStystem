# 更新日志

格式参照 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)；
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### 安全

- 会话可吊销：`sys_user.token_version`（迁移 0004），修改密码 / 管理员重置 / 启停账号 / 登出
  都会当场作废该账号全部旧令牌；此前 access token 签出后 12 小时内无法收回
- refresh token 每次续期轮换下发；修改密码的响应直接携带新令牌对，改密后无需重新登录
- 新增 `POST /auth/logout`：登出即服务端吊销（含其他设备），不再只是清前端本地存储
- 文件下载废弃 `?token=<access_token>`（会落进访问日志与浏览器历史），
  改为 `POST /uploads/sign` 换发 10 分钟 HMAC 短期直链
- 押金退款收紧为仅管理员（[ADR 0007](docs/adr/0007-refund-admin-only.md)）；
  收款仍是房管员的日常业务
- 部署脚本生成随机的管理员初始密码（只在部署完成时打印一次），
  `docker-compose.yml` 对 `ADMIN_INIT_PASSWORD` 强制显式提供，弱默认 `admin123` 移除

### 数据安全

- 每日备份补上 uploads 卷（合同扫描件，含身份证），与数据库一并纳入
  30 天清理与异地同步；`restore` 支持按文件名分流恢复

### 变更

- 收款 / 退款约 150 行副本账务逻辑合并为 `services/payment_service.py`，
  并补上退款路径缺失的幂等并发兜底
- 全部 71 处业务异常统一为带机器码的 `AppError`（前端按 `error` 字段分支，
  不再匹配中文文案），错误码目录见 `core/errors.py`
- 数据库补齐三处索引：`repair_order.bill_id`、`receipt.payment_id`、
  `operation_log(module, created_at)`（迁移 0005）

### 开发

- 后端测试 118 → 137：新增会话吊销、资金流水权限与幂等、院落/租客/用户管理
  CRUD 三组用例；前端落地 PaymentDrawer / CheckoutDialog 资金组件测试
- CI：pytest 覆盖率门槛 80%、pip-audit / npm audit 依赖漏洞扫描、Dependabot 自动升级
- PWA 补齐 PNG 192/512 与 apple-touch-icon（此前只有 SVG，影响手机安装提示）
- 补充 [CONTRIBUTING](CONTRIBUTING.md)、[LICENSE](LICENSE) 与本文件；
  新增 [ADR 0006](docs/adr/0006-hard-delete-with-guards.md)（守卫式硬删除）与
  [ADR 0007](docs/adr/0007-refund-admin-only.md)（资金操作权限边界）

## [1.0.0] - 2026-09-07

首个完整版本：房源、租客、合同、抄表、账单、收款、押金、报修、报表、系统管理全模块；
Docker Compose 一键部署（自动迁移 + 每日备份 + 可选 HTTPS）；CI 覆盖后端 MySQL 全量测试、
迁移一致性往返、前端构建与双镜像构建。

架构评审整改（A–D 组）：立起四个 domain module 并修复两处金额缺陷、房态收敛单点、
错误码机制与强制改密闸门、测试迁移到 MySQL、CI 建成、结构化日志与请求 id、
多 worker 并发配置、领域词汇表（CONTEXT.md）与首批 ADR。
