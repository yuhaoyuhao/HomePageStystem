# 0001 · 只用 MySQL，不维护 SQLite 兼容

**状态**：已采纳（2026-09）

## 背景

测试原本默认跑 SQLite（快、无依赖），生产跑 MySQL。为此代码里有若干兼容层：
主键的 `with_variant(Integer, "sqlite")`、Alembic 的 `render_as_batch`、迁移里的方言分支。

## 决定

开发、测试、生产统一 MySQL。测试库自动创建，不再支持 SQLite。

## 为什么

用 SQLite 测出来的绿灯说明不了生产没问题，两者行为在几个要害上都不一致：

- **DECIMAL**：SQLite 存成浮点，金额舍入行为与 MySQL 的定点数不同——而这是个记账系统
- **ENUM**：SQLite 当字符串处理，写入非法值不报错
- **`SELECT ... FOR UPDATE`**：SQLite 直接忽略，并发收款的行锁根本没被测到
- **`func.concat` / `SUBSTR` 等**：可用性与语义都有差异，逼着业务代码绕路

维护两套兼容的成本，换来的只是测试快几秒。

## 代价

- 跑测试需要有 MySQL 在跑（`./scripts/dev.sh --mysql`）
- 全量测试从约 40 秒变成约 65 秒

## 缓解

- 测试库不存在会自动创建，连不上时给的是带启动命令的提示
- 2026-11 补充：用例增长到约 835 个后全量涨到约 16 分钟，主要耗时是夹具，不是 MySQL 本身。
  测试用 4 轮 bcrypt（`BCRYPT_ROUNDS`，生产仍是 12），用例之间 `TRUNCATE` 清表、不再反复删表建表，
  全量回到约 4 分钟，仍然只用 MySQL
- **不碰数据库的规则单测（`tests/test_billing_rules.py`，63 个）不需要 MySQL**，0.07 秒跑完，
  日常改账务规则用它拿反馈
