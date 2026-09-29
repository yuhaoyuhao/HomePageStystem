# DESIGN.md · 平房租房管理系统 设计系统

> 基底:[awesome-design-md](https://github.com/VoltAgent/awesome-design-md) 的 Stripe 样例(`design-md/stripe/DESIGN.md`),
> 按本项目「财务信任 + 适老大字 + Element Plus 技术栈」做了三处本地化。
> 任何 AI agent / 开发者给本项目新增页面时,**先读本文件**再动手。

## 本地化三原则(与原样例的差异)

1. **主色沿用品牌靛蓝** `#4F46E5`(不引入样例的 `#533afd`);两者只差几个色阶,如需完全对齐样例,改一行 `--primary` 即可。
2. **字号叠加适老四档**:样例的字阶以 CSS 变量 `--fs-*` 落地,默认「大字」档(正文 16px),支持 标准/大字/特大/最大 切换;细字重只用于 ≥20px 的标题与 KPI 大数字,正文一律 400 以上保证老人可读。
3. **组件映射到 Element Plus**:不换组件库,样式通过 EP 的 CSS 变量与覆写实现(按钮胶囊化、表格密度、弹窗圆角)。

---

## 1. 视觉主题与氛围

财务基础设施般的**克制与精确**:近白表面、发丝级分隔线、墨蓝灰文字、等宽数字。
气质关键词:可信、安静、留白充足、数字是主角。没有大面积彩色色块;颜色只出现在语义(状态/品牌)与主按钮上。

## 2. 调色板与语义角色

> 下表是 `frontend/src/styles/index.css` 里**真实存在**的变量名。
> 早期版本此表沿用了 Stripe 样例的墨蓝灰命名(`ink` / `canvas` / `hairline` 一类),
> 那些变量在本项目里一个都没有,照着写会静默失效——已按真实变量名校正。

### 品牌色

| Token | 值 | 角色 |
|---|---|---|
| `--primary` | `#4F46E5` | 品牌主色：主按钮、选中态、链接、KPI 强调 |
| `--primary-hover` | `#6366F1` | 主色悬停态（按压态没有单独变量，EP 用 `--el-color-primary-dark-2`） |
| `--primary-light` | `#EEF2FF` | **浅底**：选中底、软徽标底、头像底 |
| `--primary-soft` | `#C7D2FE` | **深一档**：需要与 `--primary-light` 拉开层次时用 |
| `--brand-gradient` | `linear-gradient(135deg,#6366F1,#8B5CF6)` | 仅用于 logo、头像等标识性元素 |

> ⚠️ `--primary-light` 与 `--primary-soft` 只差一档、极易记混：
> **浅底用 `--primary-light`，需要更实的一档用 `--primary-soft`。**

### 语义色

| Token | 值 | 角色 |
|---|---|---|
| `--success` | `#10B981` | 在租、已收 |
| `--warning` | `#F59E0B` | 维修、临期 |
| `--danger` | `#EF4444` | 逾期、欠款 |
| `--info` | `#3B82F6` | 已预订 |
| `--neutral` | `#94A3B8` | 空置、中性 |

> 暗色主题下这五个**不翻转**，仍靠 `--text-*` 的对比度保证可读。

### 文字（墨蓝灰阶，禁用纯黑/纯灰）

| Token | 值 | 角色 |
|---|---|---|
| `--text-title` | `#0F172A` | 标题文字（近黑墨蓝） |
| `--text-body` | `#334155` | 正文 |
| `--text-secondary` | `#475569` | 次要正文、表单 label |
| `--text-muted` | `#64748B` | 说明文字、表头 |

### 表面与分隔线

| Token | 值 | 角色 |
|---|---|---|
| `--bg` | `#F6F7FB` | 页面底色 |
| `--card` | `#FFFFFF` | 卡片表面 |
| `--line` | `#EDF0F5` | 布局级分隔线（侧栏右边、卡片边框） |
| `--line-soft` | `#EEF1F6` | 组件内细线（表格边、弹窗头尾分隔） |
| `--fill` | `#F4F5F9` | chip / 浅底 / **表格行 hover** |
| `--fill-hover` | `#F2F3F7` | 更浅一档的悬停底（弹窗关闭按钮等） |
| `--table-header` | `#F8FAFC` | 表头底 |
| `--footer-bg` | `#FCFCFE` | 弹窗/抽屉底部操作条 |
| `--border` | `#E2E8F0` | 边框（比 `--line` 略实） |

### 其他

| Token | 值 | 角色 |
|---|---|---|
| `--radius` | `12px` | 卡片圆角 |
| `--shadow-card` / `--shadow-hover` | 见 `index.css` | 卡片静置 / hover 投影 |
| `--header-bg` | `rgba(255,255,255,.85)` | 顶栏毛玻璃底 |
| `--menu-text` / `--menu-icon` / `--group-label` | 见 `index.css` | 侧栏菜单文字、图标、分组标题 |
| `--chart-axis` / `--chart-split` | 见 `index.css` | 图表轴线与分割线 |

金额永远用 `font-variant-numeric: tabular-nums`（工具类 `.num`，或直接用 `<Money>` 组件）。

> ECharts 画在 canvas 上，认不了 `var()`。图表颜色一律走
> `src/utils/echarts.js` 的 `chartTokens()`，它在主题切换时重绘——
> 不要在图表配置里写死十六进制。

## 3. 排版规则(适老四档)

字族:系统栈 `'PingFang SC', 'Helvetica Neue', -apple-system, sans-serif`(中文无细字重,标题用 600 而非样例的 300;仅 KPI 大数字可用 300+。
四档字号(默认大字),token 见 `src/styles/index.css`:

| Token | 标准 | **大字(默认)** | 特大 | 最大 |
|---|---|---|---|---|
| `--fs-2xs` 徽标 | 11px | 12.5px | 13.5px | 15px |
| `--fs-xs` 辅助/表头 | 12.5px | 14px | 15px | 17px |
| `--fs-sm` 表格/菜单 | 13.5px | 15px | 16px | 18px |
| `--fs-md` 正文 | 14.5px | 16px | 17.5px | 20px |
| `--fs-title` 页面标题 | 18px | 20px | 22px | 25px |
| `--fs-kpi` KPI 数字 | 26px | 30px | 34px | 40px |

规则:标题 `letter-spacing: -0.2px`(编辑密度感);正文行高 1.6;全站禁止出现小于 `--fs-2xs` 的文字;数字一律 `.num`。

## 4. 组件样式(Element Plus 映射)

| 组件 | 样式 |
|---|---|
| 主按钮 | 胶囊形(`border-radius: 999px`),主色底白字,悬停 `--primary-hover`,高度随字号档 32/40px |
| 次按钮 | 白底主色字、发丝边框,同胶囊 |
| 输入框 | `--el-border-radius-base: 8px`,焦点环 `--primary` 1.5px |
| 表格 | 表头 `--text-muted` + `--table-header` 底、行分隔 `--line-soft`、金额列右对齐 `.num`、行 hover `--fill` |
| 卡片 | `--card` 底、圆角 `--radius`、阴影 `--shadow-card`,hover 上浮 3px |
| 弹窗/抽屉 | 圆角 16px,标题带 4px 主色竖条 |
| 状态标签 | 软底胶囊(`--primary-light` 类语义色底),不用深色实底(逾期除外) |
| 房态条 | 5px 状态色顶条 + 剩余天数微进度条(≤30 天琥珀、≤15 天红) |

### 4.1 本地组件(写页面时优先用,别重写)

`frontend/src/components/` 下这三个是**语义收口件**,统一了「颜色 + 文字」双编码与金额排版。
新页面直接用,不要在模板里手写 `el-tag :type` / `span.dot` / `span.num`:

| 组件 | 用途 | 例子 |
|---|---|---|
| `<StatusTag>` | 状态标签,内部查 `utils/format.js` 的状态映射表 | `<StatusTag :map="BILL_STATUS" status="overdue" size="small" strong />` |
| `<StateDot>` | 状态圆点,颜色 + 紧邻文字 | `<StateDot :color="SEMANTIC.warning" />` |
| `<Money>` | 金额,内部强制 `.num` 等宽,`tone` 决定语义色 | `<Money :value="row.amount_due" strong />` |

用法要点:

- `<StatusTag>` 的 `map` 传 `BILL_STATUS` / `LEASE_STATUS` / `REPAIR_STATUS` / `ROOM_STATUS`,
  `status` 传 code;`strong` 用于逾期等需要实底强调的场景。
- `<StateDot>` 的 `color` 传 CSS 变量引用(如 `SEMANTIC.warning`)或 `ROOM_STATUS[x].color`。
- `<Money>` 的 `tone` 取 `default` / `ok` / `bad` / `muted`;`short` 走 `moneyShort`(万位缩写)。
- 三个组件都靠 CSS 变量上色,暗色模式与四档字号自动跟随。

> 中文标签一律由后端 `/api/v1/meta/enums` 覆盖(`format.js` 的 `applyEnums`),
> 组件只负责表现,不要在前端另建一份中文枚举表。

## 5. 布局原则

- 骨架:左侧栏(216px,可折叠 64px)+ 玻璃拟态顶栏(56px)+ 内容区(`max-width` 不限,分栏用 `el-row`)。
- 内容自上而下:KPI 行 → 图表行 → 列表/待办行;每行卡片高度一致。
- 高频操作 ≤3 步:收款走行内按钮 + 抽屉;看板卡片 hover 常显快捷入口。
- 空态、加载失败态必须有(失败给重试按钮),禁止静默空白。

## 6. 阴影与层级

- 卡片静置:`0 1px 3px rgba(16,24,40,.06), 0 1px 2px rgba(16,24,40,.04)`
- 卡片 hover:`0 8px 24px rgba(79,70,229,.12)`(带品牌色温)
- 弹窗:`0 24px 64px rgba(2,6,23,.32)`;遮罩 `rgba(2,6,23,.55)` + 2px 背景模糊
- z-index 只用于:顶栏 10、遮罩/抽屉(EP 管理)、错误提示(EP 管理);禁止随手 `z-50`

## 7. 设计禁忌

- ❌ 纯黑 `#000` / 纯灰 `#333` 文字(用墨蓝灰阶)
- ❌ 状态只用颜色区分(必须带文字标签)
- ❌ 小于 `--fs-2xs` 的文字;正文用细字重(300 仅限大数字)
- ❌ 大面积彩色渐变背景、彩色阴影(阴影只允许品牌色温的柔和投影)
- ❌ 表格金额左对齐、非等宽数字
- ❌ 无空态/无失败态的页面;按钮无按压反馈
- ❌ 深色模式下出现白底卡片(颜色一律走令牌)

## 8. 响应式行为

- ≥1200px 完整布局;<992px KPI 两列;<768px 侧栏自动折叠、表格切卡片视图;<480px 抽屉全宽、用户名隐藏
- 平板是「现场抄表」主战场:抄表输入目标 ≥44px 高,支持 Enter 跳格

## 9. Agent 提示词指南

给 AI 生成新页面的标准指令模板:

> 请先阅读项目根目录 `DESIGN.md` 与 `frontend/src/styles/index.css` 的令牌定义。
> 新页面必须:使用既有令牌(`--fs-*` 字号档、`--bg` 背景、`--text-*` 文字、`--line`/`--line-soft` 分隔);
> 复用 `.page-card` / `.page-header` / `--sp-*` 间距工具类,以及
> `<StatusTag>` / `<StateDot>` / `<Money>` 三个本地组件(见 §4.1);
> 金额右对齐等宽(用 `<Money>`);状态用「色 + 文字」双编码(用 `<StatusTag>`);
> 包含加载骨架与失败重试态;适配四档字号与暗色模式
> (颜色一律走 CSS 变量,**禁止在 `.vue` 文件里写裸十六进制色值**——
> `npm run check-tokens` 会在构建前拦截)。
