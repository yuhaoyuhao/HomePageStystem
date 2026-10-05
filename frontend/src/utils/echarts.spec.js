import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { SVGRenderer } from 'echarts/renderers'
import echarts, { emptyChartOption, withAlpha, canvasColor } from './echarts'

// 生产代码只注册 CanvasRenderer；测试额外注册 SVGRenderer，便于在 jsdom 中走真实
// ECharts model，不依赖浏览器 canvas。这里验证的是 GraphicComponent 的真实注册结果。
echarts.use([SVGRenderer])

let chart
beforeEach(() => {
  // SVG 模式仍会向 Canvas 请求文字宽度；仅替换 jsdom 缺失的测量能力。
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    measureText: (text) => ({ width: String(text).length * 12 }),
  })
})
afterEach(() => {
  chart?.dispose()
  chart = null
  vi.restoreAllMocks()
})

describe('ECharts 空态', () => {
  it('注册 GraphicComponent 后可建立 graphic model 并保留提示文字', () => {
    const element = document.createElement('div')
    chart = echarts.init(element, null, { renderer: 'svg', ssr: true, width: 240, height: 120 })
    chart.setOption(emptyChartOption({ muted: '#777', font: 12 }, '暂无数据'))

    expect(chart.getModel().getComponent('graphic')).toBeTruthy()
    expect(chart.getOption().graphic[0].elements[0].style.text).toBe('暂无数据')
  })

  it('withAlpha 对非 hex 令牌退回中性色而不是 NaN', () => {
    expect(withAlpha('#4f46e5', 0.2)).toBe('rgba(79, 70, 229, 0.2)')
    expect(withAlpha('#fff', 0.5)).toBe('rgba(255, 255, 255, 0.5)')
    // 主题令牌哪天改成 oklch()/rgb()，不能画出 rgba(NaN, NaN, NaN)
    expect(withAlpha('oklch(0.4 0.2 270)', 0.2)).toBe('rgba(100, 116, 139, 0.2)')
    expect(withAlpha('rgb(79, 70, 229)', 0.1)).toBe('rgba(100, 116, 139, 0.1)')
  })
})

describe('canvasColor · canvas 颜色守卫', () => {
  it('原样返回十六进制', () => {
    expect(canvasColor('#115e59')).toBe('#115e59')
  })

  it('把 var(--x) 换算成真色值 —— 这正是 canvas 认不了的那类输入', () => {
    // 不换算的话 ECharts 会静默画成黑色，且不报错
    expect(canvasColor('var(--success)', '#047857')).toBe('#047857')
  })

  it('未提供 cssVar 时回落到读取计算样式', () => {
    document.documentElement.style.setProperty('--test-x', '#abcdef')
    expect(canvasColor('var(--test-x)')).toBe('#abcdef')
  })

  it('空值回落到中性灰，不返回 undefined', () => {
    expect(canvasColor('')).toBe('#647279')
    expect(canvasColor(null)).toBe('#647279')
    expect(canvasColor(undefined)).toBe('#647279')
  })
})

describe('withAlpha 遇 var() 不再退化成中性灰', () => {
  it('先换算再解析，var() 输入能拿到正确 rgba', () => {
    // 回归用例：曾经直接把 var(--success) 交给 parseInt → NaN → 整条折线变中性灰
    expect(withAlpha('var(--x)', 0.1, '#115e59')).toBe('rgba(17, 94, 89, 0.1)')
  })

  it('十六进制输入行为不变', () => {
    expect(withAlpha('#115e59', 0.2)).toBe('rgba(17, 94, 89, 0.2)')
  })
})
