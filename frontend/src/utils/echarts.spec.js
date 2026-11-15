import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { SVGRenderer } from 'echarts/renderers'
import echarts, { emptyChartOption, entryAnimation, withAlpha, canvasColor } from './echarts'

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

describe('entryAnimation 图表只在第一次画出数据时生长', () => {
  afterEach(() => document.documentElement.classList.remove('simple-mode'))

  it('同一张图第一次给生长动画，之后的更新（换账期、换主题、切换显示方式）一律静态', () => {
    const chartA = {}
    expect(entryAnimation(chartA)).toEqual({ animation: true, animationDuration: 800, animationEasing: 'cubicOut' })
    expect(entryAnimation(chartA)).toEqual({ animation: false })
    expect(entryAnimation(chartA)).toEqual({ animation: false })
    // 另一张图（或释放后重建的实例）各算各的
    expect(entryAnimation({}).animation).toBe(true)
  })

  it('时长取 --dur-draw：和进度条的生长同一档，不另写一个数', () => {
    document.documentElement.style.setProperty('--dur-draw', '640ms')
    try { expect(entryAnimation({}).animationDuration).toBe(640) }
    finally { document.documentElement.style.removeProperty('--dur-draw') }
  })

  it('简洁模式不生长，而且这张图之后也不会补放一次', () => {
    const chartB = {}
    document.documentElement.classList.add('simple-mode')
    expect(entryAnimation(chartB)).toEqual({ animation: false })
    document.documentElement.classList.remove('simple-mode')
    expect(entryAnimation(chartB)).toEqual({ animation: false })
  })

  it('没有图表实例时不动：拿不到实例就记不住它画过没有', () => {
    expect(entryAnimation(null)).toEqual({ animation: false })
  })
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
    expect(canvasColor('')).toBe('#7d7059')
    expect(canvasColor(null)).toBe('#7d7059')
    expect(canvasColor(undefined)).toBe('#7d7059')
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
