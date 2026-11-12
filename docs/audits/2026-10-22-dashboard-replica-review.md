# 院落经营台改版：整体 review 与修复的决策记录

任务：`/poteto-mode` 整体 review 本分支「院落经营台」改动的代码，做重点测试，发现的问题全部修复。
分支：`frontwhizzy`。改动全程在工作区未提交。

## 环境边界（先说清楚哪些没验到）

- 后端 pytest **跑不了**：本机无 `docker` / `podman`，3306 与 3307 均无监听，测试库容器起不来。
  pytest 会在 `conftest.py` 里 `DROP DATABASE` 整库重建，所以整轮没有执行任何后端数据库级测试。
  替代做法：纯 Python 层的路由契约核对 + 新写一个不依赖 DB 的测试文件。
- 后端 8000 端口跑的是**另一个项目**（DeepUI），本仓库后端未起，前端拿不到真实数据，
  所以页面走查看到的是骨架屏。
- 因此：**新端点 `/bills/period-summary` 的真实 SQL 聚合结果未经数据库验证**，只做了口径代码核对。

## 审查方式

三个独立 verifier 并行分区审（前端视图 / 布局与令牌 / 后端接口与护栏），自己同步通读 21 个文件 diff。
第二轮派独立 verifier 复审修复结果。

## 确认并修掉的问题

### A 组：可复现的显示级故障

1. **工作台 92px 主数字溢出压住右列**（major）
   - 复现：用真实 CSS 构建离线验证页，浏览器实测数字从 x=347 画到 x=1058，完全盖住「各院回收进度」。
   - 根因：`.key-panel` 两列 `1fr : 1.15fr`，第一列在 1280 视口只有约 393px，92px 字号下 9 位金额需要约 667px。
   - 修法：主数字独占整行，回收进度落到下一行；字号改用容器查询
     `clamp(var(--fs-kpi), 12cqi, var(--fs-display))`，数字 `white-space: nowrap` 不折行。
   - 验证：宽窄两端各截一次图，金额都单行完整、不溢出。
   - 中途返工一次：先改用 `overflow-wrap: anywhere`，结果最大字号档下金额被拆成三行
     「¥100,0 / 41,059. / 94」，比溢出更难读。改成容器查询才真正解决。
2. **窄屏（≤1023px）完全没有登出入口**（major）
   - 账号菜单挂在侧栏底部，侧栏在窄屏 `display: none`，全仓没有第二个登出入口。
   - 修法：账号区也放进侧滑抽屉底部。
3. **桌面侧栏的折叠按钮行为误导**（major）
   - 图标是「收起侧栏」，实际打开的是从**右侧**滑出的重复导航。
   - 修法：按钮整个删掉；导航抽屉改 `side="left"`。
4. **`--fs-hero` 被定义两次**（major）
   - 26px 被后面的 32px 覆盖，且缩放档仍按 26px 基线写死 → 「特大」档的报表主数字反而变小。
   - 修法：合并为一条，缩放档基线同步改成 29/35/38。
5. **`--fs-display: 92px` 不在任何字号缩放档里**（major）
   - 全站最大的元素反而是唯一不受适老字号控制的。
   - 修法：补进三档（78/100/108）。测试又暴露出 `--fs-icon` / `--fs-input-mobile` / `--fs-chart`
     也漏了，一并补上。
6. **侧栏选中态对比度只有 1.24:1**（major）
   - 选中项白底叠侧栏白底，唯一图形指示是 1.24:1 的边线，基本读不出来。
   - 修法：改 `background: var(--fill)` + `border-color: var(--text-muted)`（白底 5.36:1）。
   - 护栏盲区：`check-contrast.mjs` 全是「文字色×底色」，没有 3:1 的非文字检查。补了 4 组新检查。
7. **护栏断言空转**（major）
   - 原断言切的是已不存在的 `.topbar-nav`，`indexOf` 返回 -1，`slice(-1, ...)` 得到空串，恒真。
   - 修法：改切 `.sidebar-nav`，并加 `expect(navStart).toBeGreaterThan(-1)`。
8. **收据品牌色与系统主色不一致**（major）
   - 收据 `#2f5d50` vs 系统 `#2f7d4f`，肉眼是两种绿；收据浅色阶还是旧绿衍生物。
   - 修法：整套 `--rc-brand*` 换成新主色；测试断言改为「收据品牌色 == 系统主色」而非写死值。

### B 组：功能级故障

9. **RoomBoard 左侧色条对所有房态都是同一条绿**（major）
   - 色条写死 `--success`，空置/预订/维修房也都是绿条，状态读不出来。
   - 修法：每档房态各有色条。
10. **账单页月柱永不渲染**（major，且是假绿测试）
    - `BillList.spec.js` 的 mock 缺 `getPeriodSummary`，Vitest 抛的错被组件 `catch {}` 吞掉，
      月柱永远不出现，而 642 个测试全绿。
    - 修法：补 mock + 加 4 条月柱回归测试（柱高、列数、口径文案、空态）。
11. **月柱网格列数写死 12**（minor）：改为按返回账期数动态设置。
12. **前端重推「封顶实收」规则**（minor，ADR-0008）：`.mb-fill` 不再自己套 `Math.min`。
13. **月柱 tooltip 缺账期口径**（minor）：「实收」改「账期实收」，与报表页的到账月口径区分开。
14. **Dashboard 主数字标题写死「本月还差」但 kpi 随账期变**（minor）：按账期显示「本月还差」/「账期还差」。
15. **TenantList 窄屏切「卡片」一屏空白**（minor）：卡片被包在 `.desktop-only` 里（767px 以下 `display:none`），
    已移出。
16. **LeaseCreate 的 `position: sticky` 被重复定义顶掉**（minor）：合并成一条，sticky 保留
    （sticky 本身也是定位上下文，待签章照样能绝对定位）。
17. **系统设置预览的逾期口径括号文案错**（minor）
    - 用后端 `cutoff` 函数实测：grace=0 时是**次日**才逾期，应缴当天不算。
    - 原来写「当天未缴即逾期」，已改。
18. **LeaseList 时间轴只处理 Enter**（minor）：补 `@keydown.space.prevent`。

### C 组：死代码与注释漂移

19. MainLayout 四个顶栏时代的死常量（`PRIMARY_PATHS` / `primaryNav` / `overflowNav` / `overflowMenu`）已删。
20. `navGroups` 与 `mobileNavGroups` 是同一段逻辑的两份副本（ADR-0008），已合并。
21. 死令牌 `--fs-figure` / `--rail-bg` / `--radius-panel` 已删。
    （`--shadow-panel` / `--header-bg` / `--menu-text` / `--menu-icon` / `--group-label` 也是死令牌，
    但改版前就存在，不属本轮范围，没动。）
22. index.css 的失效注释已更新：「深色 centerpiece」「--primary-ink 7.48:1」「圆角卡片 14」
    「暖米纸」「--ink-3」「--primary 2.9:1」。
23. DESIGN.md 已同步：断点描述、字号表、圆角表、组件接入状态表、深色 centerpiece 章节标注为已撤销。
24. `check-contrast.mjs` 删检查后留下的孤立注释已清，并补 4 组新检查。

## 第二轮独立复审的结论与处理

独立 verifier 复审判定 FAIL，指出 3 项 major + 10 项 minor。逐条核实后处理如下。

### major

25. **前端「不再封顶实收」是假的**（复审 #1）
    - 注释说「再套一层 Math.min 就是重推规则」，下一行就是 `Math.min(Math.max(received, 0), due)`。
    - 已改：只保留「负数不画成负高度」，封顶交给后端。补了回归测试：
      用 `received > due` 的数据验证前端原样画（150%），删掉封顶这行测试会红。
26. **窄屏搜索入口彻底消失**（复审 #2）
    - 搜索按钮在侧栏里，窄屏侧栏 `display:none`，命令面板只剩键盘快捷键——手机上没有 ⌘K 可按。
    - 与 #2 同类（我修了账号菜单，漏了搜索按钮）。
    - 已改：顶栏加 `.topbar-search-trigger`，≤1023px 显示、桌面隐藏（桌面侧栏已有搜索框）。
27. **RepairList 看板被包在 `.desktop-only` 里，窄屏切「看板」一屏空白**（复审 #3）
    - 与我给 TenantList 修掉的那个 bug 同一型，同一批改动里又犯了一次。
    - 已改：看板移出 `.desktop-only`。它本来就有 1023px 单列规则（`.kanban`），本来就该在窄屏折成一列。
    - 补了回归测试：`closest('.desktop-only')` 为 null。

### minor

28. `--rail-bg` 暗色档残留（复审 #4）：已删。
29. 「深色 centerpiece」注释同型残留（复审 #5）：index.css、Reports.vue（3 处）、Dashboard.vue（2 处）、
    index.spec.js（2 处）已改写；echarts.js 的 fallback 色值与「--success 与 --primary 同值」注释也过期了，一并同步。
30. DESIGN.md 组件表类名写错（复审 #6）：我写的是不存在的 `.repair-board` / `.repair-col` / `.tenant-cards`，
    实际是 `.kanban` / `.kcard` / `.people` / `.person`。已改回设计稿里的原名。
31. 单院落时进度条横贯整块面板（复审 #7）：`auto-fit` 会把剩余空间全给唯一那项。
    已改：`minmax(180px, 320px)` + `justify-content: start`，多余空间留白。
32. LeaseList 时间轴用 `new Date()`（复审 #10）：与仓库业务时区约定冲突（`LeaseDetail.vue` 明写「别直接 new Date()」）。
    `new Date('YYYY-MM-DD')` 按 UTC 零点解析，「今天到期」的合同在非 UTC+8 浏览器上会显示 -1 天。
    已改：改用 `todayStr()` + `daysBetween()`，与 LeaseDetail / RoomBoard 一致。
33. `.mb-row` CSS 里仍写死 `repeat(12, …)`（复审 #11）：已删，列数只由模板内联设置。
34. check-contrast 注释里的对比度数字过期（复审 #12）：已更新为实测值 5.04:1 / 5.46:1。
35. RoomBoard 空置与停用变成同一状态（复审 #9）：
    空置虚线框用 `--border`（在 `--fill` 底上 1.10:1，等于看不见），停用也是同底同条色。
    已改：空置虚线用 `--text-muted`（5.36:1）；停用改成白底 + 无色条 + 实线浅边，与空置拉开。
36. MainLayout 守护测试挡不住回归（复审 #13）：原来只数「打开导航菜单」按钮个数，
    有人加一个 aria-label 不同的折叠按钮测试照样绿。已改为断言 `.sidebar-collapse` 不存在。
37. 复审 #8（`overflow-wrap: anywhere` 劈开金额）**在复审读代码时已修**：我已改成容器查询
    `clamp(var(--fs-kpi), 12cqi, var(--fs-display))` + `white-space: nowrap`，宽窄两端各截图验证过。

## 真实数据走查（第三阶段：后端连上以后）

中途发现本仓库后端其实跑在 **8001** 端口（8000 是别的项目），vite 代理指向 8001。
重启后端加载新代码后，用真实数据走查了工作台、账单、房态看板、合同管理四页，抓到两个静态审查都漏掉的问题：

38. **新端点在旧后端进程上 404 成 422**（不是代码 bug，是进程没重启）
    - 现象：账单页弹「参数错误：bill_id 应为整数」——`/bills/period-summary` 被 `/{bill_id}` 匹配了。
    - 定位：`git show HEAD:backend/app/api/v1/bills.py` 显示**旧代码**里 `/bills/{bill_id}` 排在 `/bills/export` 之前。
      新代码把 `period-summary` 放在路由表第 0 位正是为了躲这个。
    - 结论：修复本身正确且必要；重启后端（PID 82918 → 23334）后端点 200 正常返回。
    - 教训：静态路由表核对通过 ≠ 运行时通过。**后端进程要重启才加载新路由。**
39. **月柱的线性刻度被离群账期毁掉**（真 bug，三轮静态审查都没抓到）
    - 真实数据：2026-09 应收 1.5 亿、2026-10 应收 1.0 亿，前面十个月是 0 ~ 4.8 万（差 3000 倍）。
    - 现象：图上只剩两根柱，前十根被压成 0.3% 不可见。
    - 根因：柱高用 `due / maxDue` 线性刻度。
    - 修法：改用对数刻度 `log1p(due) / log1p(maxDue)`，绝对值仍在 tooltip 里给。
    - 验证：真实页面 12 根柱全部可见，趋势清晰（12→08 稳步上升、09 跳高、10 最高但几乎没收）。
    - 补了回归测试：用真实量级形态（4.8 万 vs 1.5 亿）断言常规月柱高 ≥ 50%。

## 复审情况汇总

三轮独立 verifier：

- 第一轮（分区并行，3 个 agent）：前端视图 12 项 + 布局令牌 15 项 + 后端接口 8 项。
- 第二轮（1 个 agent，verdict FAIL）：13 项，全部逐条处理（见上）。
- 第三轮（2 次尝试，均超时未返回）：范围太大导致卡住。这 16 条我改为自行独立核对——
  grep 逐条查代码、node 复算对数刻度边界值、真实浏览器走查四页。

自行核对的 16 条结果：全部成立。

## 实际跑过的验证

- `npm run build`：令牌检查 ✓、新 UI 检查 ✓、对比度 58 组 0 不达标 ✓、47 个测试文件 657 个测试全过 ✓、vite build ✓
- 后端：`../.venv/bin/python -m pytest tests/test_bill_period_summary_route.py` → 3 passed（不依赖 DB）
- 后端路由顺序：`period-summary` 在第 0 位、`/{bill_id}` 在第 4 位（重启后实测）
- 浏览器（真实数据，dev server + 重启后的后端）：
  - 工作台：真实金额 `¥100,029,654.55` 单行完整不折行不溢出（默认档与最大字号档各验一次）
  - 账单页：新端点 200，月柱 12 根全部可见（对数刻度生效）
  - 房态看板：在租绿条、空置灰虚线框 + 月租
  - 合同管理：时间轴月份刻度与条长对应正常
  - 报修工单：看板三列各自计数正常
- 离线验证页（引用真实 index.css + Dashboard 规则）：92px 溢出的复现与修复，宽窄两端各截一次图
- 对数刻度边界值（node 复算）：maxDue=0 → 0%；单账期 → 100%；4.8 万 vs 1.5 亿 → 57% / 100%；
  无除零、无 NaN
- 字号缩放档覆盖（node 复算）：13 个字号令牌 × 3 档全部覆盖
- 走查截图存 `docs/audits/2026-10-22-shots/`（4 张）

## 已知遗留（不属本轮）

- 后端 pytest 全套未跑（环境无容器）
- `docs/design/` 目录未纳入 git
- 全部改动仍未 commit
- `--shadow-panel` / `--header-bg` / `--menu-text` / `--menu-icon` / `--group-label` 仍是死令牌，
  但改版前就存在，不属本轮范围



