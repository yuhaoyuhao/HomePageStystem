// 按需注册 ECharts（整包引入约 1MB，按需后仅打包用到的图表与组件）
import * as echarts from 'echarts/core'
import { BarChart, HeatmapChart, LineChart, PieChart } from 'echarts/charts'
import {
  GridComponent,
  VisualMapComponent,
  GraphicComponent,
  LegendComponent,
  MarkLineComponent,
  TitleComponent,
  TooltipComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

echarts.use([
  BarChart,
  LineChart,
  PieChart,
  HeatmapChart,
  VisualMapComponent,
  GridComponent,
  GraphicComponent,
  TooltipComponent,
  LegendComponent,
  MarkLineComponent,
  TitleComponent,
  CanvasRenderer,
])

// ---------- 主题令牌：颜色全部取自 CSS 变量，明暗主题切换后无需两套硬编码 ----------
// fallback 只在 CSS 变量取不到时兜底（单测里会真的命中），所以它必须和 index.css 的令牌同色系
export function chartTokens() {
  const s = getComputedStyle(document.documentElement)
  const v = (name, fallback) => s.getPropertyValue(name).trim() || fallback
  const primary = v('--primary', '#2f7d4f')
  const info = v('--info', '#47698c')
  const muted = v('--text-muted', '#6b6b66')
  return {
    primary,
    primarySoft: v('--primary-soft', '#cfe3d4'),
    success: v('--success', '#266b2c'),
    warning: v('--warning', '#8a5f14'),
    danger: v('--danger', '#a8432c'),
    info,
    secondary: v('--text-secondary', '#4f4f4a'),
    muted,
    // 图表系列色板：主数据色（品牌墨绿）、第二色相（蓝灰）、第三色（中性灰）。
    // 三个系列必须能互相认出来 —— 图例上两块一样的色块，等于没图例。
    // 不能拿 success 当第二色：--success 与 --primary 不同值，但都偏绿，
    // 堆叠图里租金和水电会叠成难分的两层绿。
    series: [primary, info, muted],
    title: v('--text-title', '#24231f'),
    font: parseFloat(v('--fs-chart', '12.5px')) || 12.5,
    axisLine: v('--chart-axis', '#d9d2c2'),
    splitLine: v('--chart-split', '#efeade'),
    tooltipBg: v('--card', '#ffffff'),
    tooltipBorder: v('--border', 'rgba(36, 35, 31, .15)'),
  }
}

// 统一 tooltip / 坐标轴 / 图例样式
export function baseTooltip(tokens) {
  return {
    backgroundColor: tokens.tooltipBg,
    borderColor: tokens.tooltipBorder,
    textStyle: { color: tokens.secondary, fontSize: tokens.font },
    // 提示框跟着指针走，不慢半拍飘过去（ECharts 默认 0.4s 缓动，在一套 120ms 的界面里显得拖）
    transitionDuration: 0,
    extraCssText: 'box-shadow: 0 8px 24px rgba(36, 35, 31, .12); border-radius: 8px;', // taste-skill-ignore tooltip 是真浮层，投影给的是层级不是装饰
  }
}

export function axisX(tokens, data) {
  return {
    type: 'category',
    data,
    axisLine: { lineStyle: { color: tokens.axisLine } },
    axisTick: { show: false },
    axisLabel: { color: tokens.muted, fontSize: tokens.font },
  }
}

export function axisY(tokens, extra = {}) {
  return {
    type: 'value',
    splitLine: { lineStyle: { color: tokens.splitLine } },
    axisLabel: { color: tokens.muted, fontSize: tokens.font, ...extra },
  }
}

export function legend(tokens) {
  return { bottom: 0, icon: 'circle', itemWidth: 8, textStyle: { color: tokens.secondary, fontSize: tokens.font } }
}

// 空态：数据为空时给出居中提示，而不是一片空白网格
export function emptyChartOption(tokens, message = '暂无数据') {
  return {
    graphic: [
      {
        type: 'text',
        left: 'center',
        top: 'middle',
        style: { text: message, fill: tokens.muted, fontSize: tokens.font },
      },
    ],
  }
}

// hex → rgba（图表里需要透明度的填充色）
/**
 * canvas 用的颜色守卫。
 *
 * 背景：DOM 侧的色值现在是 CSS 变量字符串（var(--success)），这样换主题才会自动跟随。
 * 但 ECharts 画在 <canvas> 上，认不了 var() —— 喂进去会静默渲染成黑色或透明，
 * 不报错、测试也发现不了（实测踩过：环形图整圈变黑、折线颜色错乱）。
 *
 * 用法：canvas 侧一律用 chartTokens() 取真色值；若确实拿到了 var()，
 * 这里会把它换算成当前主题的实际色值，而不是默默画错。
 */
export function canvasColor(value, cssVar = null) {
  const v = String(value ?? '').trim()
  if (v.startsWith('var(')) {
    // 传入了 CSS 变量：读出它的真实值再交给 canvas
    const name = v.slice(4, -1).trim()
    const resolved = cssVar || getComputedStyle(document.documentElement).getPropertyValue(name).trim()
    return resolved || '#7d7059'
  }
  return v || '#7d7059'
}

export function withAlpha(hex, alpha, cssVar = null) {
  // 先把 var(--x) 换算成真色值：直接 parseInt 会得到 NaN，
  // 然后整条折线的半透明填充退化成中性灰 —— 颜色错乱但不报错（实测踩过）
  const resolved = canvasColor(hex, cssVar)
  const m = resolved.replace(/^#/, '')
  const full = m.length === 3 ? m.split('').map((c) => c + c).join('') : m
  const n = parseInt(full, 16)
  // 兜底：令牌哪天改成 oklch()/color-mix()/rgb() 等 canvas 解析不了的写法，
  // 这里会 parseInt 出 NaN。颜色只是装饰，认不出来就退回中性半透明灰，
  // 图形仍然可读 —— 但开发期应当报警，否则又会变成「静默画错」。
  if (!Number.isFinite(n)) {
    if (import.meta.env?.DEV) {
      console.warn(`[echarts] withAlpha 无法解析颜色「${resolved}」，已退回中性灰。canvas 只认十六进制/rgb。`)
    }
    return `rgba(100, 116, 139, ${alpha})`
  }
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`
}

// ---------- 入场动画：图表只在第一次画出数据时生长，之后的更新一律静态 ----------
// 换账期、换主题、切换显示方式都会重新 setOption；每次都重放，读的人就得重新找刚才看的那根柱子。
// 所以「该不该动」只在这里判一次，页面把返回值展开进 option，不自己写 animation（DESIGN.md「动效」）。
// 按图表实例记：实例被释放重建（错误态恢复）算一张新图，会再生长一次。
const entered = new WeakSet()
export function entryAnimation(chart) {
  const first = Boolean(chart) && !entered.has(chart)
  if (chart) entered.add(chart)
  const quiet = document.documentElement.classList.contains('simple-mode')
    || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  if (!first || quiet) return { animation: false }
  // 时长跟进度条的生长同一档；取不到令牌（单测）时用同值兜底
  const duration = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--dur-draw')) || 800
  return { animation: true, animationDuration: duration, animationEasing: 'cubicOut' }
}

// 主题切换联动：监听 app:theme 事件后重绘图表；返回解绑函数
export function bindThemeChange(cb) {
  const handler = () => cb()
  window.addEventListener('app:theme', handler)
  return () => window.removeEventListener('app:theme', handler)
}

export default echarts
