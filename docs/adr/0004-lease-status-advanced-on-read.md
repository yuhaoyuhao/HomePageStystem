# 0004 · 合同状态机在读接口推进，不用定时任务

**状态**：已采纳（2026-09）

## 背景

合同要随日期自动流转：待生效 → 履行中 → 即将到期 → 到期待退租。

## 决定

不跑定时任务。业务读接口进入前推进一次（`api/router.py` 的路由级依赖 `sync_state`），
用 `sys_state` 表里的日期戳把它收敛成**每天真正执行一次**。

## 为什么不用 cron / APScheduler

这是个单机部署的小系统（≤20 院 × 50 房），目标用户是个体房东：

- 多一个需要监控的进程，就多一处会静默失效的地方——没人会去看 cron 有没有在跑
- 定时任务失败时，用户看到的是「状态没变」，排查链路比读接口长得多
- 读时推进的坏处是读路径上有写操作，但每天只发生一次，且抢占是原子的（`UPDATE ... WHERE value != today`）

## 代价与缓解

- **代价**：当天第一个请求会多花几十毫秒；多 worker 下也只有一个能抢到标记
- **时间不可控**：改成接受 `clock` 参数，测试用 `FrozenClock` 模拟「第二天再打开系统」，
  不必再去数据库改数据（这也是引入 `domain/clock.py` 的原因）

## 什么情况下应该重新考虑

如果将来要发到期提醒短信/微信——那必须是定时任务，因为它不能等用户来打开页面。
届时状态推进可以顺带挪进同一个任务里。

## 补充（2026-10 修复轮 U-10）：状态推进与出账共用一把命名锁

读时推进的批量 `UPDATE lease SET status=…`（按状态索引扫描加锁）与出账的
`SELECT lease … ORDER BY id FOR UPDATE`（按主键加锁）顺序天生不同，并发「生成账单」时曾互相
死锁（MySQL 1213 → 500）。两条路径的扫描顺序对齐不了，所以在外面套一把**应用级命名锁**
（`lease_lifecycle.lease_write_lock`，MySQL `GET_LOCK`，锁名带库名）：

- `advance_lease_status` 与 `POST /bills/generate`（强制推进 + 出账）都在锁内执行，后到者等待，
  出账幂等返回 `created_count=0`；等锁超过 30 秒返回 409 `bill_generate_busy`
- 命名锁属于连接不属于事务，而 Session 每次 commit 都会归还连接，所以锁**单独占一条连接**；
  同一请求内嵌套用 ContextVar 判重入，不会自己等自己
- 出账路由外层再兜一次 1213 / 1205 重试（签约、续约等写路径不在这把锁里）

## 补充（2026-10 修复轮 G2）：写合同的入口都进这把锁

T1u 第二轮 BUG-NEW-01：两个互不相干的签约（不同房间、不同新租客）同时提交仍死锁 1213 → 500。
签约事务里 `find_overlaps` 的加锁读（FOR SHARE）在 `ix_lease_tenant_id` 上拿 S 间隙锁，
`next_no` 再拿 `sys_sequence` 行的 X 锁，插 lease 又要 `ix_lease_tenant_id` 的插入意向锁——
两个签约各持一把等对方。续约走同一套查询与取号，同样会撞。

加锁顺序同样不好对齐（签约、续约、导入、退租各处都得永远保持同一顺序，后续改动很容易打破），
所以沿用 U-10 的做法：**写合同的入口整体进同一把命名锁**，外壳是 `lease_lifecycle.run_lease_write`：

| 入口 | 位置 |
|---|---|
| 页面签约（含现场建租客） | `POST /leases` |
| 续约（含超期单承接） | `POST /leases/{id}/renew` |
| 取消未生效合同 | `POST /leases/{id}/cancel` |
| 退租结算与退租预览（`dry_run`） | `POST /leases/{id}/checkout` |
| Excel 合同导入（预览与入库，**整批持锁**） | `POST /imports/leases` |
| 补开电费押金 | `POST /system/electric-deposit-backfill` |
| 出账（含强制推进状态） | `POST /bills/generate` |
| 读时状态推进 | `advance_lease_status`（路由级依赖 `sync_state` 每天一次） |

- 整段业务（含 commit）在锁内执行：下一个排队者看到的是已提交数据，不会撞上前者未释放的行锁；
  业务抛异常时先回滚再放锁
- 嵌套（退租 / 出账里再强制推进状态）用 ContextVar 判重入，内层直接执行，不重试
- 锁外兜底：1213 / 1205 整段回滚重来，最多 3 次（`WRITE_ATTEMPTS`）；其他错误照常抛出
- 等锁超过 30 秒：出账 409 `bill_generate_busy`，其余入口 409 `lease_write_busy`
- 代价：写合同的请求彼此排队。房东手工操作的并发量很小（月初集中签约也就两三人），
  一次签约几十毫秒；Excel 导入整批持锁期间页面签约会等到导入结束
- 收款、手工开单、抄表等只锁账单行、不写合同，不进这把锁
