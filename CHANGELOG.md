# 更新日志

格式参照 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)；
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### 修复（质量审计：4 代理全面验证后的修复批次）

- **P1** 前端登出未携带令牌，服务端吊销从未生效——现在先摘令牌再清本地，显式带 Authorization 吊销
- **P1** 收款/退款幂等键作用域为全系统：跨账单复用同一 key 会静默吞掉收款并返回别家账单的结果；
  现在键限定在账单内，跨账单命中返回 409 `idempotency_key_conflict`
- **P1** 退租结算对「部分收款」的当月租金单不打折，租客被按整月多收——应收调整到按天折算的
  公平值（不低于已收），多缴部分随押金退还
- **P1** 部分收款的水电/固定费单在退租时被作废导致已收金额蒸发——改为公平值调整，
  已全额收清的同样参与折算；多缴并入押金退还
- **P1** `start.sh restore` 上传文件分支双重解压，恢复必然失败
- **P1** 老 `.env` 缺必需变量时 `start.sh` 全部子命令瘫痪（含每日备份 cron 静默失败）——启动前自动补齐
- **P2** 退租结算的未收赔偿账单 + `compensation` 参数双扣；季付合同覆盖月退租被重复收当月租金
  （审计后人工复核新发现）；改密瞬间在途请求 401 会把用户踢回登录页；备份中断留残包并被
  同步异地；rclone 同步失败让整个备份退出码变 1；`--demo` 文案谎报 admin123；
  dev 前缀密钥能在生产模式通过校验；deploy.sh 老 .env 补齐与 compose 强制变量不对齐
- **P3** 路由级 404/405/422 补 `error` 机器码；伪造令牌与过期令牌分开报错；登录锁定提示分钟数
  取整修正；expired 合同月中到期末月按天折算出账；退租后未来账期预收款在结算结果中提示；
  `/uploads/sign` 拒签不存在的文件；改密失败不再弹英文双 toast；dependabot 补 Dockerfile 基础镜像；
  证书续期装进 crontab 等

### 升级注意

- 升级到包含「令牌版本号」（迁移 0004）的版本后，**所有在线会话立即失效一次**，需重新登录
- 若生产 `JWT_SECRET`/`AES_KEY` 以 `rental-dev-`/`dev-only-` 开头，新版本会拒绝启动——
  请换成随机密钥（生成方式见 CONTRIBUTING；换 AES_KEY 前先处理已加密的身份证数据）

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
