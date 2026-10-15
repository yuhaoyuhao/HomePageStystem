// 按需注册 ECharts（整包引入约 1MB，按需后仅打包用到的图表与组件）
import * as echarts from 'echarts/core'
import { BarChart, LineChart, PieChart } from 'echarts/charts'
import {
  GridComponent,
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
  return {
    primary: v('--primary', '#b87c16'),
    primarySoft: v('--primary-soft', '#e5c88c'),
    success: v('--success', '#2f7a55'),
    warning: v('--warning', '#c25a1e'),
    danger: v('--danger', '#c0392b'),
    info: v('--info', '#2e6b63'),
    secondary: v('--text-secondary', '#6b5d49'),
    muted: v('--text-muted', '#7d7059'),
    title: v('--text-title', '#1f1710'),
    font: parseFloat(v('--fs-chart', '13px')) || 13,
    axisLine: v('--chart-axis', '#d6cdbd'),
    splitLine: v('--chart-split', '#efe8dc'),
    tooltipBg: v('--card', '#fffdf9'),
    tooltipBorder: v('--border', 'rgba(48, 32, 20, .15)'),
  }
}

// 统一 tooltip / 坐标轴 / 图例样式
export function baseTooltip(tokens) {
  return {
    backgroundColor: tokens.tooltipBg,
    borderColor: tokens.tooltipBorder,
    textStyle: { color: tokens.secondary, fontSize: tokens.font },
    extraCssText: 'box-shadow: 0 8px 24px rgba(15, 23, 42, 0.12); border-radius: 10px;',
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

// 主题切换联动：监听 app:theme 事件后重绘图表；返回解绑函数
export function bindThemeChange(cb) {
  const handler = () => cb()
  window.addEventListener('app:theme', handler)
  return () => window.removeEventListener('app:theme', handler)
}

export default echarts
