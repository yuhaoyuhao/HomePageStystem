# 金额功能测试报告 · T1u 第二轮（出账侧：租金 / 账期 / 折算 / 水电 / 改额 / 出账）

> 范围：修复轮之后按新规则更新 T1 的功能测试，并补充出账侧新规则的用例：D1（只有月付）、D8（没有固定费用）、D2（部分收款后改额）、
> U-05（调增归桶）、D-04（多缴来源单多笔收款的分桶）、日期 / 账期范围 2000~2099（U-12 / U-13 / U-24）、读数两位小数（U-15）、
> 金额超上限跳过并报告（U-11 / U-16）、并发出账不 500（U-10）、租金折算为 0 的综合单（U-14 / U-17）、超期合同补续约的账单承接（U-03）。
> 本代理专属场景 SC-01~15、SC-54、SC-57（本轮只读核对）；SC-16~24 只读。
>
> 期望值全部来自《金额场景数据清单》（2026-10 重做版，测试**直接解析文档**的账单表、备注列「行项目 / 流水 / meta」、收入分桶表、退租结算响应）
> 或本代理用 `Fraction` / `Decimal` **独立手算**（`t1_helpers.py` 不 import 被测的 domain / services；公式写在用例 docstring 里），没有从接口输出反推。
> 唯一取系统输出的地方是 SC-10/11/13/14 的收入分桶：按清单的做法调用被测的 `split_payment` 逐笔拆分，期望仍是文档的真实构成。
>
> 库：`rental_test_func_t1u`（3307 容器，用完已删除）。业务日期冻结在 2026-09-29。没有改任何系统代码、`conftest.py`、`tests/`、`scripts/`。

## 运行

```bash
cd backend
export FUNC_TEST_DATABASE_URL="mysql+pymysql://root:root@127.0.0.1:3307/rental_test_func_t1u?charset=utf8mb4"
../.venv/bin/python -m pytest tests_functional/test_smoke_fixture.py tests_functional/test_t1_*.py -p no:cacheprovider -q -rfExX
# 约 4 分钟。只看新 bug：加 -k "signing or renewals or rounding_to_zero" --runxfail
```

最近一次完整运行（重灌后）：**1081 passed, 7 xfailed**，7 个 xfail 全部是本轮新发现的 BUG-NEW-01 / BUG-NEW-02（`strict=True`）；
之后补了 1 个用例（t1_05 JSON 数字读数），重灌后与 t1_05 一起单独跑通过（冒烟 + t1_05：118 passed）。合计 1089 = 1082 passed + 7 xfailed。
两条新 bug 都在三次独立运行里复现（两次完整运行 + 两次 `--runxfail` 单独跑）。所有会改数据的用例结束后都断言 `/system/invariants` 全绿。

注意：`tests_functional/` 里同时有 T2/T3 的文件，各用各的库；只跑 T1 时按上面的文件名通配。

## 1. 文件清单

| 文件 | 状态 | 用例数 | 说明 |
|---|---|---:|---|
| `t1_helpers.py` | 修改 | — | 出账模型只剩月付；签约默认不传 `payment_cycle` / `fixed_fees`（验证拒绝时显式传）；年份窗口 2040~2096 循环（日期上限 2099-12-31，2097~2099 留给金额上限用例）；房间号带进程批次号（不重灌复跑时不撞号）；新增 `update_bill` / `manual_bill` / `renew` / `income_row` |
| `test_smoke_fixture.py` | 未改 | 3 | 冒烟（62 个场景灌库、时钟、登录、自检全绿）照常通过 |
| `test_t1_00_concurrent_generate.py` | 重写 | 6 | 并发出账全部 200（去掉 BUG-05 xfail）；同账期 2/4/8 线程每份合同恰好一张；**BUG-NEW-01** 两条 |
| `test_t1_01_scenarios_readonly.py` | 修改 | 271 | 改为解析新版清单：账单表 93 行、行项目 64、流水 18、meta 8、收入分桶 4、退租结算响应 6（SC-04/05/12/13/14/15，含 `offset_bills` / `manual_offset_bills`）、数量 / 读数 / 水费 / 合同详情 |
| `test_t1_02_proration_property.py` | 修改 | 251 | 性质测试改为只有月付、无固定费用：226 组（起租日 × 月租 × 结束日 × 交租日）+ 上限大额 + 抽查 516.13 / 500.01 |
| `test_t1_03_generate_idempotent.py` | 重写 | 43 | 幂等（含调增后再出账）、乱序、并发、账期格式与 2000~2099 范围、作废重出、**超上限跳过并报告**、**租金折算 0 的综合单**与删水费不留 0 元单 |
| `test_t1_04_monthly_only_no_fixed_fees.py` | **新增** | 40 | D1 / D8：签约、续约、Excel 导入三个入口；**BUG-NEW-02**（导入）一条 |
| `test_t1_04_fixed_fees.py` | **删除** | −77 | 固定费用功能已取消（D8），见第 4 节 |
| `test_t1_05_electric.py` | 修改 | 115 | 读数三位小数先量化（去掉 BUG-06 xfail，扩成 6 组 + PUT 一组）；读数跨度极大 400（去掉 BUG-07 xfail）；删掉非月付用例 |
| `test_t1_06_water.py` | 修改 | 122 | 非月付 / 固定费的 4 个用例改成月付综合单等价；直接填金额 99999999.99 用「月末起租 + 月租 0.01」的综合单承载；删掉 BUG-08（月付同类问题移到 t1_03） |
| `test_t1_07_manual_adjust.py` | 重写 | 89 | discount / surcharge 互斥；**D2** 部分收款后改额全部分支；U-18（0.004）去掉 xfail；**U-05** 手工单 / 租金单 / 综合单调增归桶；减免按正额行占比；**D-04** 多笔收款跨过应收的分桶；改额与收款并发 |
| `test_t1_08_rounding.py` | 修改 | 16 | 逐项舍入改用 租金 + 电费 + 水费；读数先量化再算；全库读数扫描去掉 BUG-06 豁免；列表汇总 = 明细之和（待核对项已通过） |
| `test_t1_09_lifecycle_billing.py` | 修改 | 40 | 全部月付；**U-03** 超期补续约承接 4 条（去掉 BUG-10 两条 xfail，另补涨租 / 降租）；**BUG-NEW-02**（签约 / 续约）四条 |
| `test_t1_10_stateful_sequences.py` | 修改 | 61 | 差分模型按 D2 + surcharge 改写；月付序列 30 → 60 个；删掉 30 个非月付序列；新增「部分收款后改额 / 低于已收 / 已结清 / 原值保存」四个分支的覆盖断言 |
| `test_t1_11_extreme_inputs.py` | 重写 | 32 | 账期 0000-01 四个入口、`1e999` 等奇异数字、起租日 0001-01-01（去掉 6 个 xfail）；合同 / 读数 / 抄表 / 水费的 2000~2099 范围边界 |
| **合计** | | **1089** | **1082 passed + 7 xfailed**（上一轮 982：979 + 3 冒烟） |

## 2. 去掉的 xfail 与结果

全部按修复后的规则改写断言，**全部通过**，没有「修了但仍失败」的项。

| 原用例 | 原 bug | 修复编号 | 本轮断言 | 结果 |
|---|---|---|---|---|
| t1_00 `test_concurrent_generate_never_returns_500` | BUG-05 | U-10 | 20 轮 × 6 并发出账全部 200，终态每月一张 | 通过（另 2/4/8 线程同账期也全 200） |
| t1_03 `test_generate_period_year_0000_is_client_error_not_500` | BUG-01 | U-13 | 422 | 通过 |
| t1_03 `test_cycle_bill_over_money_max_is_rejected_cleanly` | BUG-02 | U-11 | 季付造数改为月付等价：`test_monthly_rent_at_max_plus_electric_is_skipped_and_reported_not_500`（月租上限 + 电费 1.50 → 200、`skipped` 一条 100000001.49、原因含「上限」、同账期另一合同照出；更正读数后补出 99999999.99） | 通过 |
| t1_03 `test_one_overflowing_lease_must_not_block_billing_of_other_leases` | BUG-02 | U-11 | 并入上条与 `test_water_near_max_on_monthly_bill_is_skipped_and_other_leases_still_billed`（月租 1000 + 水费 99999999.99 跳过，另两份合同照出，删水费后补出 1000） | 通过 |
| t1_03 `test_monthly_rent_at_max_plus_fixed_fee_is_rejected_cleanly` | BUG-03 | U-11 / U-16 | 固定费改为水电：`test_monthly_rent_at_exactly_max_is_billed_and_later_utility_over_max_is_400`（上限单之后录读数 / 水费 → 400 `amount_over_limit` / 行级错误，不落库） | 通过 |
| t1_03 `test_monthly_prorated_rent_rounds_to_zero_still_bills_fixed_fee` | BUG-04 | U-14 | 改为月租 0.01 + 水费：`test_monthly_prorated_rent_rounds_to_zero_still_bills_water`（只有 water 行 15.00、应缴日 3/31）+ 电费版 | 通过 |
| t1_05 `test_three_decimal_reading_amount_consistent_with_stored_usage` | BUG-06 | U-15 | 参数化 6 组（100.125→100.13 金额 0.20 等）+ 下一条读数以量化值为上次读数 | 通过 |
| t1_05 `test_huge_usage_reading_rejected_cleanly_not_500` | BUG-07 | U-16 | 400 `amount_over_limit`；66666666.66 × 1.5 = 99999999.99 恰好可录；批量录入按行拒绝 | 通过 |
| t1_06 `test_deleting_only_charge_on_utility_bill_does_not_leave_zero_unpaid_bill` | BUG-08 | U-17 | 非月付不可达；月付同类路径改到 t1_03 `test_deleting_only_water_on_zero_rent_monthly_bill_does_not_leave_zero_unpaid_bill`（删掉唯一的水费 → 单据作废，重录后重建） | 通过 |
| t1_07 `test_manual_bill_rounding_to_zero_must_be_rejected` / `test_adjust_rounding_to_zero_must_be_rejected` | BUG-09 ×2 | U-18 | 400 `amount_invalid`，0.005 → 0.01 合法 | 通过 |
| t1_09 `test_overstay_then_renew_leaves_no_orphan_unpaid_bills_and_invariants_green` / `…_does_not_bill_the_same_month_twice` | BUG-10 ×2 | U-03 | 超期单改挂 B、A 名下无 7~9 月单据、自检全绿；再出 7~9 月不建单、同月一张 | 通过 |
| t1_11 账期 0000-01 的 4 个入口 | BUG-01 | U-13 | 422 / 4xx | 通过 |
| t1_11 `test_config_water_price_huge_exponent_is_400_not_500` | BUG-12 | U-19 | 400，另加 `-1e999` / `1e-999` / `Infinity` / `sNaN` | 通过 |
| t1_11 `test_lease_starting_on_date_min_is_rejected_or_harmless` | BUG-11 | U-12 | 422、不落库、列表 / 工作台 / 自检 200 | 通过 |
| t1_08 `test_list_summary_equals_sum_of_items_for_period`（待核对） | — | U-28 | 6 个账期汇总 = 逐条累加 | 通过 |

## 3. 新发现的 bug

严重度：P0 金额错/资金流出，P1 功能错，P2 边界/并发/影响面大，P3 轻微。

### BUG-NEW-01（P2）两个签约 / 续约同时提交（不同房间、不同租客）→ InnoDB 死锁 1213 → 500

- **位置**：`backend/app/services/lease_creation.py`：`create_lease`（:192 `find_overlaps` → :204 `next_no(db, "HT")` → 插 lease）、`create_renewal`（:334 → :354 同样顺序）；
  `find_overlaps`（:114 / :127 `with_for_update(read=True)`）；`backend/app/utils/seq.py: next_no`（`INSERT INTO sys_sequence … ON DUPLICATE KEY UPDATE`）。
- **问题**：签约事务里 `find_overlaps` 的加锁读在 `ix_lease_tenant_id` 上拿了 S 间隙锁（新租客的 tenant_id 最大，锁的是 supremum 间隙），
  随后 `next_no` 拿 `sys_sequence` 当日合同号行的 X 锁、再插 lease 需要 `ix_lease_tenant_id` 的插入意向锁。两个签约各持一把等对方：
  InnoDB 日志「(1) HOLDS `ix_lease_tenant_id` lock mode S, WAITING `sys_sequence` PRIMARY X；(2) HOLDS `sys_sequence` X, WAITING `ix_lease_tenant_id` insert intention」。
  被选为牺牲者的那个请求 500（事务已回滚，合同没建成；数据不脏，但前端只看到「服务器错误」）。U-10 只把**出账**放进了合同写入锁、加了死锁重试，签约 / 续约没有。
- **复现**：任一灌过场景数据的测试库，建 4 间空房；4 个线程同时 `POST /api/v1/leases`（各自 `new_tenant`，起止 2043-02-01 ~ 2043-12-31，月租 1000，押金 0）
  → 每轮 2~3 个 500 `OperationalError (1213, 'Deadlock found…')`，SQL 停在 `INSERT INTO sys_sequence`。续约同理：3 份不相干合同同时 `POST /leases/{id}/renew`。
  - `pytest tests_functional/test_t1_00_concurrent_generate.py -k "signing or renewals" --runxfail`（8 轮 × 4 签约：23/32 个 500；8 轮 × 3 续约 + 2 出账：6~7 个续约 500，出账全部 200）
- **期望**：互不冲突的签约 / 续约全部 200（同房同客的冲突仍应是 400 `lease_overlap`）。修法方向：统一加锁顺序（先取合同号再查重叠，或合同号不在签约事务里取），或像出账一样在路由层对 1213 重试。
- **业务影响**：两位管理员 / 房管员同时签约（月初、开学季集中签约）时其中一人报错，需要重试；Excel 导入与页面签约同时进行也会撞。
- **验证**：独立复现 5 次以上（探针 3 次 + 两次完整运行 + 两次 `--runxfail`）。

### BUG-NEW-02（P3）月租在「> 0 校验之后」才舍入：0.004 签出月租 0.00、永远不出账的合同（U-18 同族，签约 / 续约 / 导入三个入口都漏了）

- **位置**：`backend/app/schemas/schemas.py: LeaseCreateIn.rent_price` / `RenewIn.rent_price`（`Field(gt=0, …)` 判的是未舍入的入参，落库 DECIMAL(10,2) 再舍成 0.00）；
  `backend/app/services/import_service.py: dec(…, gt_zero=True)`（同样先判 > 0、不先量化）。U-18 只给手工开单与改额加了「先 q2 再判 > 0」。
- **复现**：
  1. `POST /api/v1/leases {"room_id":…, "new_tenant":{"name":"x","phone":""}, "start_date":"2040-01-01", "end_date":"2040-12-31", "rent_price":"0.004"}` → **200**，合同 `rent_price=0.0`；
  2. `POST /api/v1/bills/generate {"period":"2040-01"}` → 该合同一张单都不出（0 元不建单）；
  3. 续约 `POST /leases/{id}/renew {"end_date":"…","rent_price":"0.004"}` → 200，新合同月租 0.00；`0.001`、`1e-999` 同样；
  4. Excel 导入「月租」填 0.004 → 预览 `valid`，导入后月租 0.00。
  - `pytest tests_functional/test_t1_09_lifecycle_billing.py tests_functional/test_t1_04_monthly_only_no_fixed_fees.py -k rounding_to_zero --runxfail`（5 条）
- **期望**：按分舍入后 ≤ 0 → 400/422「月租必须大于 0」，不落库；对照 `0.005` → 0.01 合法（`test_sign_lease_rent_half_cent_rounds_up_to_one_cent` 通过）。
- **业务影响**：手滑多打小数点（0.004 万元？）就签出一份免费合同，之后每月出账都静默跳过，房东只能从「本月应收少了」倒查。
- **验证**：独立复现 4 次。

## 4. 删除的用例（只验证已删除功能，或已被月付等价用例取代）

| 文件 | 用例 | 原因 |
|---|---|---|
| `test_t1_04_fixed_fees.py`（整文件，77 个） | 固定费整月 / 折算、多项先加总再折算、重名、多项合计、首月固定费矩阵（40）、非月付固定费进水电杂费单、固定费金额 / 名称校验（10）、边界、三位小数、续约改 / 沿用 / 清空 / 月中分摊固定费、续约非月付固定费、固定费 × 四种周期对模型（12） | D8 取消固定费用、D1 取消非月付。替代：新文件 `test_t1_04_monthly_only_no_fixed_fees.py` 验证「非空固定费 422、空列表 / 不传通过」与续约 / 导入同样规则 |
| `test_t1_01_scenarios_readonly.py` | `test_cycle_bill_meta`（SC-12~15 周期单 meta，4 个） | 新版 SC-12~15 已换内容，没有周期单 |
| 同上 | `test_charge_lines_match_hand_calculation`（手抄 EXPECTED_LINES 表） | 换成直接解析文档备注列的 `test_charge_lines_match_doc`（64 个） |
| `test_t1_02_proration_property.py` | 季 / 半年 / 年付与固定费组合 | 组合全部改为月付、无固定费（仍 ≥200 组） |
| `test_t1_03_generate_idempotent.py` | `test_generate_quarterly_noncycle_months_create_no_rent_and_are_idempotent`、`test_quarterly_cycle_bill_exactly_at_max_is_billed_fine`、乱序出账的季付分支 | D1 |
| 同上 | `test_generate_far_past_and_far_future_periods_are_harmless`（1900/1999/9999/2999） | 这些账期现在超范围 → 422，并入 `PERIOD_BAD`；范围内无合同账期另写 `test_generate_in_range_periods_without_leases_are_harmless` |
| `test_t1_05_electric.py` | `test_reading_for_nonmonthly_goes_to_utility_bill_not_rent_bill` | D1 |
| `test_t1_06_water.py` | `test_water_in_quarterly_not_billed_twice`、`test_record_before_billing_is_included_when_generated`（半年付）、`test_water_with_electric_and_fixed_sum_in_one_bill`、`test_record_after_billing_…`（带网费） | 改成月付综合单等价用例（同名或 `test_water_not_billed_twice_on_repeated_generate` / `test_water_with_electric_sum_in_one_bill`） |
| 同上 | `test_deleting_only_charge_on_utility_bill_does_not_leave_zero_unpaid_bill`（BUG-08） | 非月付水电杂费单不可达；月付同类路径见 t1_03 U-17 用例 |
| `test_t1_07_manual_adjust.py` | `test_adjust_keeps_cycle_meta_on_periodic_rent_bill` | D1 |
| 同上 | `test_adjust_up_records_positive_discount_line_observation`、`test_any_payment_blocks_adjust_even_to_higher_or_equal`、`test_discount_survives_reading_edit_on_nonmonthly_utility_bill` | 规则变化：调高改记 surcharge（U-05）、部分收款可改额（D2）、非月付不可达 → 分别改写为 surcharge / D2 / 月付调增保留用例 |
| `test_t1_08_rounding.py` | `test_cycle_bill_rounds_per_month_then_adds`、`test_line_items_rounded_individually_then_summed`（固定费版） | D1 / D8；逐项舍入改用 租金 + 电费 + 水费 |
| `test_t1_09_lifecycle_billing.py` | `test_overstay_nonmonthly_rent_monthly_plus_utility_bills` | D1 |
| `test_t1_10_stateful_sequences.py` | `test_random_operation_sequence_nonmonthly_utility_bill_matches_model`（30 个） | D1；月付序列从 30 个加到 60 个 |

## 5. 新规则的覆盖（本轮新增 / 改写的主要用例）

- **D1 只有月付**（t1_04）：签约季 / 半年 / 年付 → 422「仅支持月付」、不落库、房间仍空置；weekly / 空串 / 大写 / 中文 → 422；显式 monthly 与不传都按月出账；
  续约传非月付 → 422、不生成接续合同；Excel 导入「季付 / 半年付 / 年付 / quarterly」是行级错误（提示「仅支持月付」），「月付」与留空照常导入为 monthly，预览不落库、汇总 2 有效 6 失败。
- **D8 没有固定费用**（t1_04）：签约 `fixed_fees` 非空（含 0 元、超上限、两项）→ 422「不支持固定费用」、不留押金单；空列表 / 不传通过，账单只有 rent 行；
  续约同理（4 种组合接受、2 种拒绝，月中续约两份合同各按天折算）；导入模板只有「付款周期」列、没有固定费列，说明页写明只支持月付。
- **D2 部分收款后改额**（t1_07、t1_10）：改到 ≥ 已收仍 partial；= 已收即结清（discount −20，SC-10 同口径）；< 已收 → 400 `bill_amount_below_received`、提示带「300.00」；
  部分收款后上调记 surcharge；已结清改额 → 400 `bill_only_unpaid_editable`；改额结清后不能再改；应缴日 / 备注在部分收款与结清后都能改，带原金额（含 1000.004）保存视为没改；
  房管员可改非押金单；押金单部分收款后管理员改到 = 已收即结清；改额与收款并发 10 轮从不越界；差分模型 60 个序列 × 36 步与 D2 规则逐步一致。
- **U-05 调增**（t1_07、t1_03）：调高记 `surcharge`（标签「调增」），与 discount 互斥、来回切换正确；再出账不改回；抄表 / 水费重算保留 surcharge；
  收入归桶：手工水 / 电 / 燃气单调增 → 水电桶，网费 / 其他 / 赔偿单 → 其他桶，租金单 1000→1200 → 租金桶 1200，综合单 1030→1100 → 租金 1070 + 水电 30。
- **D-04 多缴来源单分桶**（t1_07，4 种收款拆法）：综合单 1015 分 1~3 笔收清、9/15 退租应收降到 515（`rent 500 + water 15`、`overpaid_out=500`）：
  2026-09 到账收入 租金 500.00 / 水电 15.00 / 合计 515（修复前水电会记成 29.56），并与独立的逐笔公式（应收以内按行项目比例、超出部分记租金、退回的多缴从租金桶冲回）逐分相等。
- **日期 / 账期范围**（t1_03、t1_07、t1_11、t1_04）：账期 0000-01 / 1999-12 / 1900-01 / 2100-01 / 2999-06 / 9999-12 → 422（出账、抄表单条 / 批量、水费批量、手工开单）；
  抄表页 0000-01 / 1999-12 / 2100-01 → 4xx；读数日期、合同起止、签约日期、应缴日 1999-12-31 / 2100-01-01 / 0001 / 9999 → 422 且提示带「2000-01-01 ~ 2099-12-31」；
  下界 2000-01-01 可签（签完退租结算收清）、上界 2099-12-31 可签可出账；原合同结束日在上界时续约 4xx（原 9999-12-31 续约 500）；导入日期超范围是行级错误。
- **读数两位小数**（t1_05、t1_08、t1_01 SC-57）：录入与修改都先 HALF_UP 量化（100.125→100.13、100.124→100.12、100.005→100.01、100.9999→101.00、1100.555→1100.56），
  金额 = 落库用量 × 单价，下一条以量化值为上次读数；JSON 数字 150.005（非字符串，二进制浮点略小于 150.005）同样落 150.01、金额 40.02；全库读数扫描无例外。
- **金额上限跳过并报告**（t1_03、t1_05）：见第 2 节；跳过时 `skipped` 带 lease_id / lease_no / room_id / type / amount / reason，`skipped_count` 一致，正常出账 `skipped=[]`。
- **并发出账**（t1_00、t1_03）：不同账期 / 同账期 2/4/8 线程全部 200、不重复不丢；出账与手工开单、抄表、水费、收款并发也无 500（探针验证）。
- **U-03 超期补续约承接**（t1_09）：A 收口为已退租（退租日 6/30），7~9 月超期单（连同 8 月读数、9 月水费记录）改挂 B，备注写「续约承接」；
  续约涨租 1100：7 月（已收 1000）→ 1100 partial，8 月 1100 + 电费 120，9 月 1100 + 水费 35；改挂后改读数照常同步、补收结清；
  降租 900：已收 1000 的 7 月单金额不动、备注「低于已收」，未收的 8、9 月按 900；续约后再出 7~9 月本房间不建单、同月只有一张；自检全绿。
- **U-14 / U-17**（t1_03、t1_06）：月租 0.01 月末起租，当月综合单只有水费（或电费）；删掉唯一的水费 → 单据作废（不留 0 元待收单），重录后重新出账重建。
- **场景清单**（t1_01）：SC-01~24、54、57 的 93 行账单、64 组行项目、18 组流水（含押金抵扣、多缴挪抵、撤销负数流水）、8 个 meta（overpaid_out / overpaid / refund_bill_id）、
  SC-10/11/13/14 的收入分桶、SC-04/05/12/13/14/15 的退租结算响应（含 offset_bills 顺序与 manual_offset_bills）全部与文档一致。

## 6. 待确认 / 观察

1. **续约降租承接时、超期单只收了一部分**：规则是「重算后应收低于已收的金额不动、备注交人工退差」。若 7 月超期单原 1000 只收了 950、续约降到 900，
   按代码会走「低于已收」分支：金额仍 1000、状态 partial（还欠 50、照算逾期），备注却说「差额请人工退还」——账面欠款与备注方向相反。CONTEXT 只描述了「已预收」的情形，部分收款怎么处理需要产品确认（本轮没写断言）。
2. **超限跳过后自检会报红**：出账跳过的合同若当月有读数 / 水费，`/system/invariants` 的 `meter_without_bill` 报 1 条，直到更正读数后重新出账。这与「跳过并报告」是一致的信号，记录备查。
3. **同名院落 + 同号房间时，Excel 导入静默挑第一间**：院落名称可以重复（本轮复跑时 `T1-院落-IMP` 建了两次都成功），导入按「院落名 + 房间号」`.first()` 匹配；
   两个同名院落里都有「101」时会挂到先建的那间，不报歧义（租客那边已有「匹配到 N 份档案」的报错，房间没有）。不在 T1 范围内，建议导入的负责方确认。
4. **租金折算为 0 的综合单被手工调增后删掉水费**：单据只剩一条 `surcharge` 行（没有 rent 行），金额 > 0 照常待收。没有算错，但明细读起来奇怪，记录备查。

## 7. 已核对没问题的主要口径

- 折算：月额 × 重叠天数 ÷ 当月天数 HALF_UP（含 .005 中值）、整月不折算、0 天 / 0 元不出单；起租日 1/15/28/29/30/31、平年 / 闰年 2 月、跨年、住 2 天——226 组与独立模型逐张一致。
- 应缴日：账期月 `min(交租日, 当月天数)`，起租月取 `max(应缴日, 起租日)`。
- 出账幂等 / 乱序 / 作废重出 / 权限；超期占用整月逐月出账、到期月按天折算；续约同月按天分摊；取消的合同不再出账。
- 电费：用量 × 单价 HALF_UP（6 档单价 × 12 档用量）、价格优先级与快照、首条不计费、回退 / 相等 / 跨月、锁定、级联、批量部分失败、换租月两段读数。
- 水费：人数 × 单价（4 档 × 11 种人数）、只给金额、覆盖、快照与模式切换、同步 / 锁定 / 部分收款低于已收拒绝、历史水表读数。
- 舍入：逐项舍入、应收 = 行项目之和、全库两位小数、列表汇总 = 明细之和、导出与列表一致。
- 收入分桶：手工单按类型进桶、减免按正额行占比、调增跟账单类型、多缴超出部分进租金。

未调用 Jev（本任务没有需要模型参与的分类 / 筛选步骤）。
