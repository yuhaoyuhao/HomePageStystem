// 按需注册 ECharts（整包引入约 1MB，按需后仅打包用到的图表与组件）
import * as echarts from 'echarts/core'
import { BarChart, LineChart, PieChart } from 'echarts/charts'
import {
  GridComponent,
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
  TooltipComponent,
  LegendComponent,
  MarkLineComponent,
  TitleComponent,
  CanvasRenderer,
])

// ---------- 主题令牌：颜色全部取自 CSS 变量，明暗主题切换后无需两套硬编码 ----------
export function chartTokens() {
  const s = getComputedStyle(document.documentElement)
  const v = (name, fallback) => s.getPropertyValue(name).trim() || fallback
  return {
    primary: v('--primary', '#4f46e5'),
    primarySoft: v('--primary-soft', '#c7d2fe'),
    success: v('--success', '#10b981'),
    warning: v('--warning', '#f59e0b'),
    danger: v('--danger', '#ef4444'),
    info: v('--info', '#3b82f6'),
    secondary: v('--text-secondary', '#64748b'),
    muted: v('--text-muted', '#94a3b8'),
    title: v('--text-title', '#0f172a'),
    font: parseFloat(v('--fs-chart', '13px')) || 13,
    axisLine: v('--chart-axis', '#e2e8f0'),
    splitLine: v('--chart-split', '#f1f5f9'),
    tooltipBg: v('--card', '#ffffff'),
    tooltipBorder: v('--border', '#e2e8f0'),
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
export function withAlpha(hex, alpha) {
  const m = String(hex).replace('#', '')
  const full = m.length === 3 ? m.split('').map((c) => c + c).join('') : m
  const n = parseInt(full, 16)
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`
}

// 主题切换联动：监听 app:theme 事件后重绘图表；返回解绑函数
export function bindThemeChange(cb) {
  const handler = () => cb()
  window.addEventListener('app:theme', handler)
  return () => window.removeEventListener('app:theme', handler)
}

export default echarts
