# 金额功能测试报告 · T2u 第二轮（收付结算侧：收款 / 退款 / 押金 / 退租 / 续约 / 取消）

> 测试对象：`backend/`（FastAPI + MySQL 8），业务日期冻结在 **2026-09-29 18:00**，场景数据为按新规则重做的 62 个场景
> （`backend/scripts/seed_scenarios.py`，期望见 `docs/testing/金额场景数据清单.md`）。
> 期望值全部来自**清单文档**（第二轮改为直接解析文档的期望表）或测试里**独立用 Decimal 手算**（公式写在用例注释里；
> `t2_checkout.py` / D4 模型不 import `app.domain` / `app.services`），不从被测接口输出反推。
> 库：`rental_test_func_t2u`（主跑）、`rental_test_func_t2u_b`（探索与加大模糊测试），用完已删除。未连 3306 / `rental_system`，未改系统代码，未做 git 写操作，未调用 Weaver MCP。

## 1. 结果摘要

| 项 | 数量 |
|---|---:|
| T2 测试文件 | 19 个 `test_t2_*.py`（新增 4、修改 13、未改 2；另删除 1 个）+ 辅助模块 `t2_util.py` / `t2_checkout.py` |
| 用例总数 | **738** |
| 通过 | **736** |
| xfail（新发现的系统缺陷，`strict=True`，修好会 XPASS） | **2**（BUG-NEW-01、BUG-NEW-02） |
| 失败 | 0 |
| 上一轮 xfail 去掉 | 16 个（11 个 BUG），修复后全部通过 |
| 全量耗时 | 约 7 分钟（含重灌） |
| 性质测试组数（退租，新公式） | **227**：月付 140（含退租前手工单维度）+ 超期居住 30 + 减免 56（含 20 组「部分收款后 D2 减免」）；另 D4 随机序列 30 组、模糊测试 48 种子（另在独立库上加大跑 160 种子全绿） |

每组退租性质测试都先跑 `?dry_run=true` 预览：预览前后账单/流水/台账快照完全一致，预览结果与随后的正式退租逐项一致。
资金守恒检查保留并按新规则：`租客实付现金 P − 退款(已退+待退) + 抵扣后仍欠 S == 应有费用 F（各月应收 + 退租月公平值 + 手工单 + 赔偿）`；
D4 另有 `实付 − 应退 == 公平租金 + Σ未作废扣款`。

## 2. 文件清单

### 新增

| 文件 | 用例 | 内容 |
|---|---:|---|
| `test_t2_10_d3_offset_and_preview.py` | 8 | D3：全类型退租前手工单（其他/赔偿/手工电费部分收/手工水费/燃气/网费/报修收费单）全部从押金扣，抵扣顺序 (账期, 应缴日, 建单先后)、结算参数赔偿单最后；`offset_bills` 行内容与 `new` 标记、`manual_offset_bills` 只含退租前手工单、字段集合、醒目提示与单号；多缴挪抵合并成一行、未抵到的手工单不列；**退租预览**：账单/流水/读数/水费/合同/房态/台账/操作日志全无副作用，预览两次结果相同，**不占账单号与收款凭证号**（预览后开单/收款拿到的正是预览里的号），预览 == 正式（含补办退租清理、有续约时房态），校验错误与正式一致，房管员可预览，预览后数据变化则正式按新数据算 |
| `test_t2_11_d4_refund_adjust.py` | 38 | D4：独立模型（R / 上限 C / 多缴 / 已退 / 扣款栈）逐步比对 退还单金额-多缴-行项目-状态、扣款单（赔偿类、账期 9 月、应缴日今天、`refund_bill_id`、押金/多缴两笔流水）、撤销单（作废 + 流水净额 0）、台账 6 项增量、收入报表 2026-09 的 received / other_received / overpaid_returned / due / period_received 增量、守恒（实付 − 应退 = 公平租金 + Σ扣款）、自检；SC-14 / SC-15 同形态手算；改高超上限 400、低于已退 400、结清后改额 400、0 元 422/400、房管员 403；**30 组随机改低/改高/部分退款序列**；并发改低 vs 退款；取消合同的退还单改低；续约链 × D4（接续合同继承始终为 0）；BUG-NEW-02 |
| `test_t2_12_d6_backdated_checkout.py` | 4 | D6：退租日 7/20、已录 8/9 月水费与读数：8/9 月水费删除、读数 `lease_id` 置空且链上上次读数改为终读、承载单作废、提示「补办退租」、再出账不补单、自检全绿；不带终读时退租月已录读数按金额回退；未来账期已部分收款的承载单不作废、不追缴、提示预收款；普通退租无清理提示 |
| `test_t2_13_paid_at_and_keys.py` | 34 | E2：收款 paid_at 10 种可接受写法（等于此刻、Z/+01:00/+08:00 换算、起租日 0 点、换算后才落在起租日、只给日期、微秒截断不进位跨月）与 9 种越界（晚 1 秒、换算后晚 1 秒、早于起租日含截断后/换算后）→ 400 `paid_at_invalid` 且不入账；非法日期 422；时区换算后按到账月计收入；缺省取业务当前时间；**退款同一规则**（5 组）；U-21/U-22：键先去空白再判重放、保留前缀（大小写/前导空白）拒收、形似前缀的普通键可用 |

### 修改

| 文件 | 用例 | 改了什么 |
|---|---:|---|
| `t2_checkout.py` | — | 退租独立公式按新规则重写：**不 floor**（来源单应收 = 公平值、多缴 = 已收 − 公平值、记 `overpaid_out`）、**手工单从押金扣**（Spec 新增 `manual` 维度）、抵扣顺序 (账期, 应缴日, 建单先后) + 结算赔偿单最后、`offset_bills` / `manual_offset_bills` 期望、预览快照与 `compare_preview`；删除季/半年/年付与固定费的 `expected_cycle` / `run_case_cycle` / `verify_cycle` |
| `test_t2_01_readonly_scenarios.py` | 147 | 只读核对改为**解析清单文档**：62 个场景每张账单（含作废，310 行）的类型/押金种类/账期/应收/已收/状态/展示状态/应缴日/行项目/meta（`overpaid_out`/`overpaid`/`refund_bill_id`）/流水（含 D4 负数冲回）；读数表、水费表与「水费记录不存在」；27 个退租结算响应 + `offset_bills` / `manual_offset_bills`；合同详情；账单数量；`paid_at`；全局：押金台账 8 项、工作台 KPI 与账龄、宽限 3 天、收入报表 10 个月 × 3 列；另有解析自检与 D4 扣款单回指检查。用变异测试确认解析后的比对能发现 1 分钱 / 1 天 / 一行流水的差异 |
| `test_t2_02_payment.py` | 70 | 去 BUG-01 xfail（空串/纯空白键 3 组）；「已收款不能改额」按 D2 重写（低于已收 400 带金额、改到 = 已收结清、结清后不能改额但能改应缴日/备注） |
| `test_t2_03_refund.py` | 18 | 去 BUG-01 xfail；管理员改低退还单补 D4 断言（扣款单）；分次退款台账拆分对全局差值放宽 1 分（见第 5 节观察 O-3） |
| `test_t2_05b_income_caliber.py` | 4 | 上一轮把「应收不降」记成特征用例，现按 E1 断言：来源单 due/period_received 按公平值、挪抵不重复计；新增 D-04 分桶（含水费行的多缴来源单） |
| `test_t2_06_checkout.py` | 38 | 不 floor 断言；手工赔偿单从押金扣（含押金不够时部分抵扣、应缴日先于结算单）；去 BUG-02（4 个）、BUG-11、BUG-06 xfail，BUG-06 改为断言拆单；新增未来账期手工单仍扣而周期单作废、补办退租终读 640 合法、BUG-NEW-01 |
| `test_t2_07_checkout_property.py` | 141 | 140 组性质测试：固定费维度换成「退租前手工单」维度（0~3 张，6 种类型，部分/全部已收，账期前后），每组先预览再正式退租；新增覆盖面断言 |
| `test_t2_07c_checkout_overstay_property.py` | 30 | 超期居住：固定费换成手工「其他」单；预览 == 正式 |
| `test_t2_07d_checkout_discount_property.py` | 56 | 减免带入 36 组 + **新增 20 组「先收一半 → D2 改额减免 → 退租」**（多缴不 floor） |
| `test_t2_08_renew_cancel_swap.py` | 36 | 续约新条款改月付；新增季/半年/年付、固定费续约 → 422；去 BUG-03/04/08 xfail（U-07/U-08/U-24）；U-08 补 9/9、8/1 被拒与 9/10 同日可签；取消合同不占用；U-07 补「退款单开出即扣」「押金正好抵完」；换租改成同日换租（D5，去网费） |
| `test_t2_08b_misc_permissions_receipt_tz.py` | 7 | SC-38 收据按新场景（剩余 −273.33、退款两笔）；去 BUG-05 xfail |
| `test_t2_08c_fuzz.py` | 48 | 只签月付、不带固定费；去掉「退租日不得早于已录水电账期」限制（D6 后补办退租必须保持自检全绿）；新增「预览无副作用」「管理员改退还单（含越界）」两种操作；每步核台账关系 |
| `test_t2_09_global_final.py` | 14 | 允许 D4 撤销留下的负数冲回流水（只能在作废扣款单上、净额 0），作废扣款单也取流水；去 BUG-09 xfail |
| `test_t2_99_known_dirty_run_last.py` | 9 | BUG-07（U-03）、BUG-10（U-22）已修：改为断言正确行为（超期单改挂、同月一张、按新租重算；保留前缀 6 种写法 400 且退租抵扣照常；退款同样拒收） |

`t2_util.py`、`test_t2_04_overdue.py`、`test_t2_05_deposit.py` 未改（新规则下原断言仍成立，全部通过）。

### 删除

| 删除 | 原因 |
|---|---|
| `test_t2_07b_checkout_cycle_property.py`（整个文件，71 组） | 只验证季/半年/年付周期单截断与固定费水电杂费单的退租结算。D1/D8 后新合同只能月付、不能带固定费，这批形态已无法通过接口造出；内部周期单逻辑保留但不可达。月付侧对应的性质测试在 07 / 07c / 07d |
| `test_t2_06::test_overstay_quarterly_lease_rent_monthly_and_fixed_fee_on_utility_bill` | 季付 + 网费的超期居住，D1/D8 后不可达；月付超期居住由 `test_overstay_months_billed_full_and_checkout_month_prorated` 与 07c 覆盖 |
| `t2_checkout.expected_cycle / run_case_cycle / verify_cycle` | 同上（07b 的辅助） |
| 改写而非删除：`test_t2_08::test_renew_with_new_rent_cycle_fixed_fee...`（→ 月付新条款 + 422）、`test_mid_month_tenant_swap...`（→ 同日换租）、`test_t2_06::test_preexisting_manual_compensation_is_not_deducted...`（→ D3 从押金扣） | 规则变化 |

## 3. 去掉的 xfail 与结果

| 原 BUG | 修复编号 | 用例 | 结果 |
|---|---|---|---|
| BUG-01 空串幂等键 500 | U-21 | `test_t2_02::test_empty_string_idempotency_key_must_behave_like_no_key`（3 组）、`test_t2_03::test_refund_empty_string_idempotency_key` | 通过 |
| BUG-02 手工水/电费单被当抄表单 | U-01 | `test_t2_06::test_unpaid_manual_electric_or_water_bill_must_not_vanish_at_checkout[electric/water]`、`…partly_paid_manual_electric…`、`…fully_paid_manual_water…` | 通过（并加强：押金抵扣流水、抵扣清单、结算单不并入手工单金额） |
| BUG-03 续约继承不扣已抵扣押金 | U-07 | `test_t2_08::test_successor_must_not_inherit_deposit_already_applied_to_predecessor_arrears` | 通过（加强：退款单开出未付款时也不继承） |
| BUG-04 新签忽略已退租占用 | U-08 | `test_t2_08::test_new_lease_must_not_overlap_days_occupied_by_checked_out_predecessor` | 通过（加强：同日可签） |
| BUG-05 paid_at 丢时区 | U-06 / E2 | `test_t2_08b::test_paid_at_timezone_aware_values_are_converted_to_business_timezone` | 通过 |
| BUG-06 应退超列宽 500 | U-23 | `test_t2_06::test_checkout_whose_refund_exceeds_money_max_is_split_into_two_refund_bills`（按拆单改写） | 通过（两张 99999999.99 + 49999999.99、多缴记在后一张、台账与守恒） |
| BUG-07 超期补续约孤儿单 | U-03 | `test_t2_99::test_renewing_an_overstaying_lease_leaves_invariants_green`、`…must_not_bill_the_same_months_rent_twice` | 通过（加强：改挂与按新租重算） |
| BUG-08 9999-12-31 续约 500 | U-24 | `test_t2_08::test_renew_lease_ending_at_max_date_is_rejected_not_500` | 通过（签约 422、2099-12-31 续约 4xx） |
| BUG-09 导出退款单写「已收」 | U-25 | `test_t2_09::test_bills_export_uses_refund_wording_for_refund_bills` | 通过 |
| BUG-10 保留前缀幂等键 | U-22 | `test_t2_99::test_client_idempotency_key_must_not_collide_with_reserved_offset_keys`（6 组） | 通过 |
| BUG-11 终读低于本月已录读数 | U-09 | `test_t2_06::test_final_reading_below_already_recorded_mid_month_reading_is_rejected` | 通过（预览同样拒绝、读数不被覆盖） |

上一轮 16 个 xfail 全部转为通过，没有「修好后仍失败」的。

## 4. 新发现的缺陷

> 严重度口径：P0 金额错/资金流出，P1 功能错，P2 边界/口径，P3 轻微。两条都单独跑 + 全量跑共 3 次以上稳定复现。

### BUG-NEW-01（P3）补办退租时终读不受「同合同同月、日期在退租日之后的已录读数」约束，该读数被覆盖丢失

- **位置**：`backend/app/services/bill_service.py:486-512`（`_record_final_reading`：取邻居时 `exclude_id=existing.id` 把本合同本月那条读数排除；
  「不得小于本月已录读数」只在 `existing.reading_date <= checkout` 时检查；「不得大于之后已录读数」只看 `nxt`，而那条恰被排除）。
- **复现**（`test_t2_06_checkout.py -k above_later_recorded --runxfail`）：电价 1.50；7/31 基准 500；8/1 起租（月租 1000、押金 1000 已收）；8/30 抄 620，出 8 月账并收清 1180；
  出 9 月账；9/12 抄 660（本合同、9 月）；`POST /leases/{id}/checkout {"checkout_date":"2026-09-10","electric_reading":"670"}`。
  - 实际：200，`unpaid_total=408.33`（333.33 + (670−620)×1.5 = 75.00），9/12 的 660 被改写成 9/10 的 670。
  - 期望：400 `checkout_reading_below_last`（9/10 的读数不可能大于 9/12 的 660，与「终读不能大于之后已录的读数」同一条规则；下一条属于别的合同时系统确实会拒）。
- **影响**：补办退租误填终读时多收电费（本例多 15.00），原始读数丢失、无从核对。对照用例 `…with_plausible_final`（终读 640 ≤ 660）通过。

### BUG-NEW-02（P2）管理员「作废」押金退还单绕过 D4：押金滞留在手、不转收入；多缴两个口径永久对不上；接续合同会再继承一次

- **位置**：`backend/app/api/v1/bills.py:354-365`（`void_bill` 只看「有无收款」，不区分押金退还单）；
  `deposit_settlement._consumed_by_lease`、`ledger()`、`overpaid_returned_by_period` 都只取未作废退还单。
- **复现**（`test_t2_11_d4_refund_adjust.py -k voiding --runxfail`）：月租 1000、押金 1000 已收，9 月整月已收；9/10 退租 → 退还单 1666.67（多缴 666.67），未退款；
  管理员 `POST /bills/{退还单}/void` → 200。
  - 实际：台账待退押金 −1000、在手押金**不变**（这 1000 留在一份已退租合同名下，没有任何单据指向它，不计收入）；来源单仍是「应收 333.33 / 已收 1000」，
    多缴 666.67 不再被冲回：到账月口径把它算回 9 月收入，账期口径只计 least(已收, 应收) = 333.33，两口径永久差 666.67；`/system/invariants` 全绿。
    有待生效续约 B 时（探索复现）：作废后 B 的 `deposit_total_paid` 从 0 变成 1000——U-07 刚修掉的「再继承一遍」从作废这条路回来了。
  - 期望：拒绝作废押金退还单（引导走 D4 改额），或把作废当「改低到 0」按 D4 开追加扣款、押金转收入。
- **为什么要改**：D4 正是为了消灭「差额永远留在在手押金里：不转收入、没有单据」，作废把同一问题原样带回，且自检看不出来。
  注：D4 改额要求金额 > 0（见待确认 4），「整笔都不退」目前只有作废这一条路，房东很可能就这么做。

## 5. 待确认（规则有歧义，未硬判）

1. **续约链前驱的欠款在接续合同退租时不从（继承来的）押金扣**（D3 的「该合同」只指本合同；P1 级资金风险，建议产品定）。
   复现：A 3/1~8/31（押金 1000 已收），8 月租金 1000 未收、8/20 手工赔偿 200 未收；`POST /leases/{A}/renew {"end_date":"2027-08-31"}` → B；出 9 月账；
   9/20 `POST /leases/{B}/checkout`：`deposit=1000`、`unpaid_total=666.67`、`refund=333.33`，`manual_offset_bills=[]`；A 的 1000 + 200 仍逾期，自检全绿。
   同一租客、同一房间、押金沿链继承，退押金时却不看前驱的欠款——正是 D3 要防的「押金照退、欠款变成收不回的逾期」。
2. **退租时退租月租金单上的「调增」（surcharge）被丢弃**：减免按 减免×折算÷原租金 带入，调增既不带、也不按比例。
   9 月租金 1000 改到 1200（surcharge +200），9/15 退租：未收 → 结算 500（不是 600）；已收 300 → 欠 200；已收清 1200 → 多缴 700 全退（含租客已付的 200 调增）。
   `bill_service._carried_discount` 注释说只带负数行是为了排除历史 floor 正 discount；U-05 之后的 `surcharge` 是房东有意加收的钱，退租时应怎么处理需要规则。
3. **退还单改到 = 已退金额即「已结清」，之后不能再改高撤销追加扣款**（`bill_only_unpaid_editable`）。D4 写「改高按后进先出撤销」，但对已结清退还单不成立，管理员改错了没有回头路。
4. **退还单不能改成 0**：金额须 > 0，想把剩余押金全部扣下只能改到 0.01（或走作废 → BUG-NEW-02）。
5. **待生效合同在签约当天收押金时显式传 `paid_at`=今天会被拒**（「早于起租日」，清单 O-06）。前端不传 paid_at 不受影响；直接调接口或将来前端补录收款时间会撞上。
6. **退款 `paid_at` 只校验「不早于起租日」**：可以早于退租日（甚至早于退还单生成），例如 9/10 退租、退款时间填 9/5 照样 200。是否应以退租日为下限？
7. （观察）**台账部分退款的比例拆分**：`ledger()` 对所有退款单的「未舍入」比例拆分先求和再舍入到分，而清单第 0 节按逐单舍入后相加；库里有多张部分退款单时两者可能差 1 分
   （`test_t2_03` 的增量断言因此放宽到 1 分）。属 ADR-0005 补充的「已知近似」，金额总额守恒。
8. （观察）`/reports/deposit` 不返回 `applied_overpaid`（多缴挪抵合计），`ledger()` 内部有；台账页面看不到「多缴挪去抵欠」这一栏，只能从流水备注区分。

## 6. 已核对没问题的主要口径

- **清单一致性（解析文档）**：62 个场景 310 行期望账单（含作废）逐行对上：类型/押金种类/账期/应收/已收/状态/展示状态/应缴日/行项目/meta/流水；23 条读数、8 条水费、SC-39 水费已删除；
  27 个退租结算响应与 `offset_bills`/`manual_offset_bills`；合同详情、账单数量、SC-62 的 `paid_at`；全局押金台账 8 项、工作台 KPI（应收 150044943.01 / 实收 150026389.17 / 逾期 42 张 23033.51 / 待退）、账龄 4 桶、宽限 3 天、收入报表 10 个月 × due/period_received/received。
- **不 floor（U-04/E1）**：来源单应收 = 公平值、已收不变、`overpaid_out` = 多缴、行项目改写成真实构成；退款单 `detail.overpaid` = 实际随单退回的多缴；E1 账期口径（due / period_received）与到账月口径（received、overpaid_returned）、挪抵不重复计、D-04 分桶。
- **D3**：全部未结清租客应付单（周期单只到退租账期；手工单不论账期，含报修收费单）都从押金扣；顺序 (账期, 应缴日, 建单先后)、结算赔偿最后；押金先、多缴后；手工单不作废不重算；未来账期周期单作废；押金不够时剩余照常逾期追缴；清单行字段与 `new` 标记；提示文案「将/已从押金中扣除」+ 单号。
- **退租预览**：与正式同一结果（金额、抵扣清单、`bills_created` 单号、note）；无任何副作用（账单、流水、读数、水费、合同、房态、台账、日志）；不占账单号与收款凭证号；校验错误一致。
- **D4**：改低先扣押金部分、不够才动多缴（`detail.overpaid` 同步调小）；扣款单字段与流水；改高后进先出撤销 + 差额重开；上限 / 已退下限 / 结清；台账 applied/holding/pending 与收入各口径增量；并发改额 vs 退款；取消合同的退还单；续约链继承不受影响。
- **D6**：补办退租清理水费与读数归属、承载单作废、读数链重算、预收款提示、再出账不补单、自检全绿。
- **U-07 / U-08 / D5 / U-09 / U-23 / U-03 / U-21 / U-22 / U-24 / U-25 / E2**：见第 3 节与新增文件；paid_at 19 组边界（时区、截断、起租日与此刻两端）收款退款一致。
- **其余沿用上一轮且仍通过**：收款（部分/分次/超额/非法金额/幂等/并发）、退款（权限/比例拆分/幂等/并发）、逾期账龄边界与宽限、押金与电费押金、续约差额押金、取消合同、全库扫描（状态⇔金额、已收=流水、全局资金守恒、台账独立重算、KPI=账龄=列表）。

## 7. 运行方式

```bash
cd backend
export FUNC_TEST_DATABASE_URL="mysql+pymysql://root:root@127.0.0.1:3307/rental_test_func_t2u?charset=utf8mb4"
../.venv/bin/python -m pytest tests_functional/test_t2_*.py -p no:cacheprovider        # 全量（先重灌场景数据）
FUNC_SKIP_RESEED=1 ../.venv/bin/python -m pytest tests_functional/test_t2_11_d4_refund_adjust.py -p no:cacheprovider   # 单文件（01 号只在干净种子上成立）
T2_FUZZ_N=160 ../.venv/bin/python -m pytest tests_functional/test_t2_08c_fuzz.py -p no:cacheprovider                   # 加大模糊测试
../.venv/bin/python -m pytest tests_functional/test_t2_06_checkout.py -k above_later_recorded --runxfail              # 复现 BUG-NEW-01
../.venv/bin/python -m pytest tests_functional/test_t2_11_d4_refund_adjust.py -k voiding --runxfail                  # 复现 BUG-NEW-02
```
文件名保证顺序：01（只读、依赖干净种子）最先。
