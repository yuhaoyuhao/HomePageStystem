# 视觉优化方案 · 平房租房管理系统

> 编写时间：2026-09-27。依据：本仓库 `DESIGN.md`、`frontend/src/styles/index.css`、15 个 view 实读，
> 以及 `design-preview/` 下已有的 Terracotta 探索成果（14 页高保真 + 5 维评审）。
> 本文只提方案，尚未改动任何业务代码。

---

## 一、先说结论

**这个系统现在的问题不是"不好看"，而是三件事：**

1. **文档与代码已经对不上**，而 `DESIGN.md` 是每个 agent 改页面前的必读文件——照着它写会写出坏 CSS。
2. **已完成的设计探索从未落地**。`design-preview/` 里有 14 页 Terracotta 高保真和一份 7.7/10 的评审，
   但 `index.css` 至今还是靛蓝 + Slate。设计决策沉在预览目录里，代码没有吸收。
3. **零散硬编码在破坏两样现有优势**：暗色模式与适老四档字号。这两样是 Terracotta 原型里**没有**的，
   整体移植会把这个系统做得更差。

所以方案的顺序是：**先修一致性缺陷 → 再补高价值组件 → 最后才动品牌色**。不是推倒重做。

---

## 二、系统理解（用于校准方案）

| 维度 | 事实 |
|---|---|
| 使用者 | 个体房东，几间到几十间房；`industry-design-research.md` 已校准：不该抄 AppFolio/Yardi 那种几百上千间的重表格密度 |
| 技术栈 | Vue 3 + Element Plus + ECharts + Vite，15 个 view / 约 3900 行 |
| 设计系统 | `index.css` 497 行，令牌驱动，四档适老字号（标准/大字/特大/最大）+ 暗色模式 + 首屏防闪烁脚本 |
| 已做到位 | 骨架屏、加载失败重试、空态、`.num` 等宽金额、语义色令牌（`utils/format.js` 明确禁止页面硬编码色值） |
| 品牌 | 靛蓝 `#4F46E5`，与国内长租 SaaS（水滴管家/寓小二）同属"克制蓝"谱系 |

**判断：基础设施是合格的。** `kpi-card` 的 hover 上浮、`.page-card` 的细边框、
`kpi-delta` 环比徽标、`kpi-meter` 比率条、租客首字头像——这些都是成熟 SaaS 的水准。
不要重写这套骨架。

---

## 三、已验证的缺陷（带证据）

### 🔴 P0 · 正确性与可访问性

**1. `DESIGN.md` 令牌表 13 个里有 7 个在 CSS 里根本不存在**

DESIGN.md §2 声称的 `--ink` / `--ink-secondary` / `--ink-mute` / `--canvas` /
`--canvas-soft` / `--hairline` / `--primary-press`，在 `index.css` 中**一个都没有**。
CSS 里的真实名字是 `--text-title` / `--text-body` / `--text-muted` / `--card` /
`--bg` / `--border` / `--primary-hover`。另外 `--primary-soft` 语义也反了：
文档写 `#EEF2FF`（浅底），CSS 里 `#EEF2FF` 是 `--primary-light`，`--primary-soft` 其实是 `#c7d2fe`（深一档）。

> 这是本次最高杠杆的一条。`DESIGN.md` 按项目规定是改页面前的必读文档，
> 任何 agent 照它写 `:deep()` 样式都会静默失效，且 CSS 不会报错——最坏情况。

**2. 暗色模式切了，但浏览器顶栏没切** — `index.html:6` 写死 `theme-color: #4f46e5`，
`MainLayout.vue:163-168` 的 `toggleTheme` 只 toggle class 和 localStorage，从不更新 `<meta>`。
结果：Android PWA / 移动端切深色后，系统状态栏和地址栏仍是靛蓝，和页面割裂。

**3. 抄表输入目标不满足自定的适老基线** — DESIGN.md §8 明确写「抄表输入目标 ≥44px 高」，
但 `MeterSheet.vue:221-222` 只给了 `width:140px` 和字号，落到 Element Plus 默认高度（约 32px）。
平板是抄表主战场，这是全站最高频的触控动作，现在是最小的目标。

**4. 表格行 hover 弱到没有视线锚点** — `index.css:230-236` 把 hover 设成 `--fill`（`#f4f5f9`），
压在 `--card`（`#fff`）上只差约 2 个色阶。20 行的大表格里扫行时几乎看不出当前行。

### 🟡 P1 · 一致性

**5. `RoomManage.vue` 整体脱离令牌体系** — 303-364 行有约 10 处硬编码 `font-size`
（18px/15px/13px/12px/14px），外加 `#d7dee7`、`#c0cbd8`、`#f1f4f8`、`#fee2e2`、
`linear-gradient(180deg,#fbfbff,#f5f6ff)` 等硬编码色。四档字号切换在这些文字上**完全失效**，
暗色模式下这些浅色硬编码会直接刺眼。房源管理是使用频率最高的页面之一。

**6. `Receipt.vue` 是全站唯一完全硬编码的页面** — 84-110 行把背景、卡片、金额、状态色、
字号全部写死（`#4F46E5`、`#0D253D`、`#E3E8EE`、10-13px）。
收据是要发给租客/截图分享的独立页面，"不跟随主题"可以理解，
但**写死 `#4F46E5` 意味着换品牌色时它会第一个掉队**。至少把品牌色抽成变量。

**7. 账单表 11 列在窄容器下挤压** — `BillList.vue:52-111` 有 11 列
（房间/租客、类型、账期、租金、水费、电费、应收、已收、应缴日、状态、操作），
其中水费/电费/应收/已收是窄数字列，金额正是这张表的灵魂。
全项目 `overflow-x` 只在 `RoomManage.vue:311` 出现过一次，`BillList` 没有任何横向滚动兜底。

**8. 间距未收敛到 8pt 网格** — `--table-cell-pad: 13px`、`pay-row` 的 `9px 4px`、
`.room-body` 的 `12px 14px`、`.kpi-card` 的 `18px 20px`、`.page-card` 的 `20px`、
Receipt 里的 `22px 20px` / `34px 20px`。同类卡片在不同页呼吸感不一致（评审也指出了这点）。

**9. 状态标签散落各处** — 各页各自写 `el-tag :type` + 文案，`.dot` 状态点在
Dashboard 用 `style="background: var(--warning)"` 内联写。
`utils/format.js` 已有 `REPAIR_STATUS` / `ROOM_STATUS` 映射表，但**没有抽成组件**，
新页面必然重写一遍。应抽 `<StatusTag>` / `<Money>` / `<StateDot>` 三个组件收口。

### 🟢 建议但非缺陷

- `kpi-grid` 默认 3 列放 8 张卡 → 末行 2 张留白。`font-sm` 档是 6 列（8 张→末行 2 张）。
  可考虑 4 列让 8 张正好两行。

---

## 四、关于 Terracotta：建议**不要**整体移植

`terracotta-hifi.html` 视觉上是目前最好的一版，但把它搬进代码会**同时丢掉两样现有优势**：

| 能力 | 现有代码 | terracotta-hifi.html |
|---|---|---|
| 暗色模式 | 完整（`html.dark` 全令牌覆盖 + `chartTokens()` 重绘） | **0 处** dark 引用 |
| 适老四档字号 | 完整（4 档 + 顶栏切换 + 首屏预加载） | **0 处** 档位引用，字号写死 10.5–13px |
| 颜色走令牌 | `format.js` 明文禁止页面硬编码 | 大量写死 |

一个面向老人的系统，字号写死 11px 是**倒退**——这正是四档字号要解决的问题。

**建议采纳 Terracotta 的 3 样东西，其余留在预览目录：**

1. **账本时间线**（评审给的最高评价：收/支/待收三色节点 + 时间分组）
   → 全站最有记忆点的表达，把"钱的历史"变成可扫的叙事。当前 `BillList` 是平铺表格，缺这条叙事线。
2. **单强调色纪律**：红绿只出现在金额与状态语义上，强调色只用于可交互与关键数字。
   这条纪律**现有代码已经做到了**（`--danger`/`--success` 语义化），只需写进 `DESIGN.md` 明文。
3. **V-B 紧凑密度档**：只用在账单页与报表页（大屏重度使用、一屏看更多行），
   工作台保持 V-A。可作为 `html.density-compact` 第二档密度，不必全站默认。

**品牌色换不换（靛蓝 → 陶土 `#C2410C`）建议单独决策，不要和上面的缺陷修复混在一起。**
理由：换色是纯审美决策，而当前所有硬编码色值（`Receipt.vue`、`Login.vue`、`index.html` 的 theme-color）
会连带受影响。先把色值全部收进令牌，换色就退化成改一个变量的 5 分钟工作。

---

## 五、分阶段方案

### P0 · 一致性止血（预计 0.5–1 天，改动小、收益最大）✅ 已完成

| # | 动作 | 位置 | 状态 |
|---|---|---|---|
| 1 | 修 `DESIGN.md` 令牌表，对齐真实变量名；补 `--primary-light` vs `--primary-soft` 语义说明 | `DESIGN.md` §2 | ✅ |
| 2 | `toggleTheme` 里同步 `meta[name=theme-color]` 的 content；`index.html` 预加载脚本同样处理 | `MainLayout.vue:163` / `index.html:14-27` | ✅ 新增 `utils/theme.js` 作单一来源 |
| 3 | 抄表输入目标提到 ≥44px | `MeterSheet.vue:220-230` | ✅ 用 `--el-input-height` 驱动（原只改 `.el-input__inner` 会被 wrapper padding 抵消） |
| 4 | 表格行 hover 提亮 + 150ms 过渡 | `index.css` | ✅ 新增 `--table-row-hover`（浅色 `#f1f5f9` / 暗色 `#202736`） |
| 5 | `BillList` 金额列定宽 + 横向滚动兜底 | `BillList.vue` | ✅ 5 个金额列 `min-width`→`width`，根因是 `min-width` 让 EP 压缩而非滚动 |

> 第 1 条单独就值得先做——它每多存在一天，就多一个 agent 写出静默失效的 CSS。

### P1 · 收口与一致性（预计 1–2 天）✅ 已完成

- ✅ 抽 `components/StatusTag.vue`：收口 13 处重复的 `el-tag :type` + 文案，
  「颜色 + 文字」双编码这条规则从此只在组件里存在一次。
- ✅ 抽 `components/StateDot.vue`（收口 8 处 `.dot`）与
  `components/Money.vue`（收口账单页金额单元格，强制等宽 + 语义色）。
- ✅ `RoomManage.vue` 硬编码字号/色值全部换令牌（原先四档字号在该页**完全失效**）。
- ✅ `Receipt.vue` 抽 `--rc-*` 私有调色板 + 字号接 `--fs-*`；
  保留「刻意不跟随暗色」的原决策（收据是要发给租客的纸面凭据），但品牌色现在只有一处可改。
- ✅ `Login.vue` 同法抽 `--lg-*` 私有调色板。
- ✅ 间距收敛到 `--sp-1..4`（8/16/24/32）；补齐 `--on-primary`、`--scrollbar-thumb`、
  `--overlay-bg`、`--shadow-dialog/drawer/messagebox/logo` 等此前散落各处的值。
- ✅ **把口头约定变成红线**：`scripts/check-tokens.mjs`，已接入 `npm run build`。

> 顺手修掉两个既有守门脚本的缺陷（都是被新代码逼出来的）：
> 1. `check-imports` 会把 JSDoc 里提到的标识符当成引用 → 改为先剥注释再扫描；
> 2. 它**完全匹配不到** `:map="LEASE_STATUS"` 这种引号内的绑定值
>    （组件化后最常见的写法，漏导入要到运行期才炸）→ 补第三条匹配规则。
> 两处都做了反向测试确认能真的报错，不是空过。

### P2 · 视觉升级（预计 3–5 天）

- **账本时间线组件**：账单/租客详情页加时间线视图（收/支/待收三色节点 + 按月分组），
  表格视图保留为可切换。这是投入产出比最高的一项。
- **密度档**：`html.density-compact` 第二档（去掉卡片壳、发丝线分组、收紧行高），
  账单页与报表页默认启用，对应评审 V-B。
- **KPI 层级**：按评审 Fix #1 拉开层级——`--fs-kpi` 30px 与 `--fs-title` 20px 目前差距偏小，
  眯眼测试下首屏入口不明确。KPI 标签行间距收到 6px。
- `kpi-grid` 改 4 列，让 8 张 KPI 两行排满。

### P3 · 结构性（后续版本，依赖业务排期）

- **移动端底部 Tab**：抄表与报修是天然移动场景（调研方向 2）。PWA 已就绪，
  补底部导航 + 大输入目标即可吃到该方向大部分收益。
- **房态图作为可选默认首页**（调研方向 4，国内产品 C 位）。
- 租客门户（调研方向 5，PLAN 里已是 V1.1 规划项）。

---

## 六、验收方式

改完按下述口径自查，都可机械验证：

```bash
# 1. 令牌一致性：DESIGN.md 里列的每个变量都必须在 CSS 里存在
#    （末尾过滤 markdown 产生的 '---' 与 '--fs-*' 通配噪声）
grep -oE '\-\-[a-z][a-z0-9-]+' DESIGN.md | sort -u | grep -v '^--fs-' | while read t; do
  grep -q -- "$t:" frontend/src/styles/index.css || echo "MISSING IN CSS: $t"
done

# 2. 零硬编码色值（应只输出白名单项）
grep -rnE '#[0-9a-fA-F]{3,6}\b' frontend/src --include=*.vue \
  | grep -vE 'brand-gradient|utils/echarts|chartTokens'

# 3. 字号无裸 px（应为空）
grep -rnE 'font-size:\s*[0-9]+(\.[0-9]+)?px' frontend/src --include=*.vue

# 4. 暗色下截图抽查：工作台 / 房源管理 / 抄表 / 收据，四个字号档各一张
# 5. 触摸目标：抄表页所有可点元素 ≥44px
```

**2026-09-27 基线快照 → P0/P1 完成后的现状**：

| 检查项 | 改前 | 改后 |
|---|---|---|
| 检查 1 · 缺失令牌 | 7 个 | **0** |
| 检查 2 · `.vue` 内颜色**消费处**写死 | 35 处 | **0** |
| 检查 3 · `.vue` 内裸 px 字号 | 32 处 | **0** |

> 改后 `.vue` 里仍有 20 处十六进制，但全部是**自定义属性的声明处**
> （收据页 `--rc-*`、登录页 `--lg-*` 这类页面私有固定调色板），不是消费处——
> 守门脚本按「声明合法、消费非法」判定。裸 grep 查不出这个区别，所以以
> `npm run check-tokens` 的结果为准。

### 已落地的守门

上面三条现在是**红线**，`npm run build` 会先跑：

| 命令 | 拦什么 |
|---|---|
| `npm run check-tokens` | 颜色写死在消费处；`font-size` 裸 px（会让四档字号失效） |
| `npm run check-imports` | 模板/脚本里用了但没导入的标识符 |
| `npm run lint` | 未定义组件、未定义标识符、未用变量 |

图标字号这类非文字场景，可在那一行写 `/* token-ok: 理由 */` 逐行豁免，
理由会被 reviewer 看见，不做静默放行。

---

## 七、给下一个 agent 的提醒

- `DESIGN.md` 里的令牌名要按本文档校正后使用，**不要**照抄 §2 现状。
- 中文枚举标签只在后端 `domain/` 定义，前端从 `/api/v1/meta/enums` 取（见 `AGENTS.md` 约定）。
- 金额永远走 `.num` + 右对齐；状态永远"颜色 + 文字"双编码。
- 改任何视觉相关代码前先读本文件与 `DESIGN.md`，不要凭直觉重建第二份规则。
