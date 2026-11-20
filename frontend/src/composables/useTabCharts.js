import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import echarts, { bindThemeChange, chartTokens, emptyChartOption, entryAnimation } from '../utils/echarts'

/**
 * 分页签页面里的一组 ECharts 图表：只有当前页签的图会被创建和重绘。
 *
 * 页面只说「这张图画什么」，生命周期全在这里：
 *
 * - 实例跟着 DOM 节点走：错误态、首次加载、权限变化会用 v-if 换掉节点，旧实例必须释放，
 *   否则它继续监听一个已经不在文档里的 canvas
 * - 隐藏页签不初始化：对 display:none 的容器 init 得到的是 0×0 的图
 * - 容器变宽变窄、主题切换时重绘当前这张
 * - 入场动画只在第一次画出数据时放（`entryAnimation`），空态不占用这一次
 *
 * @param {object} options
 * @param {import('vue').Ref<string>} options.active 当前页签
 * @param {(name: string) => boolean} options.ready 这个页签的数据到了没有
 * @returns {{ register, renderActive, resizeActive }}
 *   `register(name, build, { tab, onClick })` 返回要绑到图表容器上的模板 ref。
 *   `build(tokens)` 返回 ECharts option；返回字符串表示没有数据，字符串就是空态文案。
 *   一个页签有多张图时给 `tab`（默认就是 `name`）；`onClick` 收 ECharts 的 click 事件参数。
 */
export function useTabCharts({ active, ready }) {
  const entries = new Map()
  let mounted = false
  let resizeObserver = null
  let unbindTheme = null

  const dispose = (entry) => {
    entry.chart?.dispose()
    entry.chart = null
  }

  const render = (entry) => {
    const node = entry.ref.value
    if (!mounted || active.value !== entry.tab || !node || !ready(entry.tab)) return
    if (entry.chart && entry.node !== node) dispose(entry)
    if (!entry.chart) {
      entry.chart = echarts.init(node)
      // 点图形下钻：实例换了要重新绑，所以绑在创建这一步
      if (entry.onClick) entry.chart.on?.('click', entry.onClick)
    }
    const tokens = chartTokens()
    const built = entry.build(tokens)
    const option = typeof built === 'string'
      ? emptyChartOption(tokens, built)
      : { ...entryAnimation(entry.chart), ...built }
    entry.chart.setOption(option, { notMerge: true })
  }

  const activeEntries = () => [...entries.values()].filter((entry) => entry.tab === active.value)
  const renderActive = () => activeEntries().forEach(render)
  const resizeActive = () => {
    if (mounted) activeEntries().forEach((entry) => entry.chart?.resize())
  }

  const syncNode = (entry, node) => {
    const previous = entry.node
    if (previous === node) {
      if (node) resizeObserver?.observe(node)
      return
    }
    if (previous) resizeObserver?.unobserve(previous)
    dispose(entry)
    entry.node = node || null
    if (!node) return
    resizeObserver?.observe(node)
    nextTick(() => {
      if (entry.node !== node || entry.chart) return
      render(entry)
      resizeActive()
    })
  }

  const register = (name, build, { tab = name, onClick = null } = {}) => {
    const entry = { name, tab, build, onClick, ref: ref(), node: null, chart: null }
    entries.set(name, entry)
    watch(entry.ref, (node) => syncNode(entry, node), { flush: 'post' })
    return entry.ref
  }

  onMounted(() => {
    mounted = true
    if (typeof ResizeObserver !== 'undefined') resizeObserver = new ResizeObserver(() => resizeActive())
    for (const entry of entries.values()) syncNode(entry, entry.ref.value)
    unbindTheme = bindThemeChange(() => nextTick(renderActive))
  })
  onBeforeUnmount(() => {
    mounted = false
    resizeObserver?.disconnect()
    unbindTheme?.()
    for (const entry of entries.values()) dispose(entry)
  })

  return { register, renderActive, resizeActive }
}
