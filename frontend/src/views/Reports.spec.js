import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { money } from '../utils/format'
import { nuxtUIStubs } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({
  getIncomeReport: vi.fn(),
  getOccupancyReport: vi.fn(),
  getVacancyReport: vi.fn(),
  getCostReport: vi.fn(),
  getDepositReport: vi.fn(),
  exportIncomeReport: vi.fn(),
}))
const chartMocks = vi.hoisted(() => ({
  init: vi.fn(() => ({ setOption: vi.fn(), resize: vi.fn(), dispose: vi.fn() })),
}))
const resizeObserverMocks = vi.hoisted(() => ({ instances: [] }))
// isAdmin 必须是响应式的：页面用 computed 派生 tab 可见性并 watch 它，
// 纯对象 mock 不会触发更新，测试就变成假通过。
const userStoreRef = vi.hoisted(() => ({ store: null }))

vi.mock('../api', () => apiMocks)
vi.mock('../stores/user', async () => {
  const { reactive } = await import('vue')
  const store = reactive({ isAdmin: true })
  userStoreRef.store = store
  return { useUserStore: () => store }
})
vi.mock('../utils/echarts', () => ({
  default: chartMocks,
  chartTokens: () => ({ primary: '#111', primarySoft: '#222', success: '#333', warning: '#444', danger: '#555', muted: '#666', secondary: '#777', font: 13, axisLine: '#888', splitLine: '#999', tooltipBg: '#fff', tooltipBorder: '#ddd' }),
  baseTooltip: () => ({}),
  axisX: () => ({}),
  axisY: () => ({}),
  legend: () => ({}),
  emptyChartOption: (tokens, message) => ({ graphic: [{ type: 'text', left: 'center', top: 'middle', style: { text: message, fill: tokens.muted, fontSize: tokens.font } }] }),
  bindThemeChange: () => vi.fn(),
  entryAnimation: () => ({ animation: false }),
  withAlpha: () => 'rgba(0,0,0,0)',
}))

const { default: Reports } = await import('./Reports.vue')

const mountOptions = {
  global: {
    stubs: { ...nuxtUIStubs() },
  },
}

const deferred = () => {
  let resolve
  let reject
  const promise = new Promise((res, rej) => { resolve = res; reject = rej })
  // 组件会异步消费请求；给测试 deferred 预先挂一个观察者，避免故意 reject 时被
  // Vitest 当成未处理的 Promise，同时仍保留原 promise 的 rejection 语义。
  promise.catch(() => {})
  return { promise, resolve, reject }
}

let wrapper
beforeEach(() => {
  vi.clearAllMocks()
  userStoreRef.store.isAdmin = true
  apiMocks.getVacancyReport.mockResolvedValue({ rows: [], window_days: 0 })
  apiMocks.getCostReport.mockResolvedValue({ by_category: [], by_month: [], months: [], total: 0, tenant_billed: 0, order_count: 0 })
  apiMocks.getDepositReport.mockResolvedValue({ summary: {}, rows: [], total_count: 0 })
})
afterEach(() => wrapper?.unmount())

describe('Reports 独立缓存与异步状态', () => {
  it('收入报表失败不会串到随后切换的入住率页', async () => {
    const income = deferred()
    apiMocks.getIncomeReport.mockReturnValue(income.promise)
    apiMocks.getOccupancyReport.mockResolvedValue({ rows: [{ month: '2026-09', rate: 80, occupied_room_days: 1, total_room_days: 1 }] })
    wrapper = mount(Reports, mountOptions)
    await Promise.resolve()

    wrapper.vm.tab = 'occupancy'
    await flushPromises()
    expect(wrapper.vm.tab).toBe('occupancy')
    expect(wrapper.vm.loadError).toBeNull()

    income.reject(new Error('收入接口失败'))
    await flushPromises()
    expect(wrapper.vm.loadError).toBeNull()
    expect(wrapper.vm.occupancy.rows).toHaveLength(1)
    expect(chartMocks.init).toHaveBeenCalled()
  })

  it('月份快速切换时旧响应不会覆盖当前月份，且旧响应不初始化隐藏图表', async () => {
    const twelve = deferred()
    const six = deferred()
    apiMocks.getIncomeReport.mockImplementation(({ months }) => months === 12 ? twelve.promise : six.promise)
    wrapper = mount(Reports, mountOptions)
    await Promise.resolve()

    wrapper.vm.months = 6
    const loadingSix = wrapper.vm.loadAll()
    six.resolve({ rows: [{ month: '2026-04', due: 6, period_received: 6, received: 6, rent_received: 6, utility_received: 0, other_received: 0, cost: 0, net: 6 }], total: {} })
    await loadingSix
    await flushPromises()
    expect(wrapper.vm.income.rows[0].month).toBe('2026-04')

    twelve.resolve({ rows: [{ month: '2025-10', due: 12 }], total: {} })
    await flushPromises()
    expect(wrapper.vm.income.rows[0].month).toBe('2026-04')
    expect(chartMocks.init).toHaveBeenCalledTimes(1)
  })

  it('图表节点被错误态替换后释放旧实例，恢复后重新观察新节点', async () => {
    const originalResizeObserver = globalThis.ResizeObserver
    resizeObserverMocks.instances.length = 0
    class TestResizeObserver {
      constructor(callback) {
        this.callback = callback
        this.observed = new Set()
        this.disconnected = false
        resizeObserverMocks.instances.push(this)
      }
      observe(node) { this.observed.add(node) }
      unobserve(node) { this.observed.delete(node) }
      disconnect() { this.disconnected = true; this.observed.clear() }
    }
    globalThis.ResizeObserver = TestResizeObserver
    try {
      apiMocks.getIncomeReport.mockResolvedValue({ rows: [{ month: '2026-09', due: 10, received: 8 }], total: {} })
      wrapper = mount(Reports, mountOptions)
      await flushPromises()

      // 页面上不止图表在用 ResizeObserver（FilterTabs 的选中底块也量容器宽度），
      // 按「观察了三个图表节点」认出图表的那一个，不靠创建顺序
      const observer = resizeObserverMocks.instances.find((item) => item.observed.size === 3)
      expect(observer).toBeTruthy()
      expect(observer.observed.size).toBe(3)
      expect(chartMocks.init).toHaveBeenCalledTimes(1)
      const firstChart = chartMocks.init.mock.results[0].value

      apiMocks.getIncomeReport.mockRejectedValueOnce(new Error('报表接口失败'))
      await wrapper.vm.loadAll()
      await flushPromises()
      expect(observer.observed.size).toBe(0)
      expect(firstChart.dispose).toHaveBeenCalledTimes(1)

      apiMocks.getIncomeReport.mockResolvedValueOnce({ rows: [{ month: '2026-09', due: 12, received: 9 }], total: {} })
      await wrapper.vm.loadAll()
      await flushPromises()
      expect(observer.observed.size).toBe(3)
      expect(chartMocks.init).toHaveBeenCalledTimes(2)
    } finally {
      wrapper?.unmount()
      globalThis.ResizeObserver = originalResizeObserver
    }
  })
})

describe('Reports 维修成本 tab 的管理员可见性', () => {
  it('房管员看不到维修成本 tab，接口也不会被调用（否则 403 会把整页变成网络失败）', async () => {
    userStoreRef.store.isAdmin = false
    apiMocks.getIncomeReport.mockResolvedValue({ rows: [], total: {} })
    wrapper = mount(Reports, mountOptions)
    await flushPromises()

    const labels = wrapper.vm.reportTabs.map((item) => item.label)
    expect(labels).toHaveLength(4)
    expect(labels).not.toContain('维修成本')
    expect(apiMocks.getCostReport).not.toHaveBeenCalled()
  })

  it('管理员仍能看到维修成本 tab 并正常取数', async () => {
    apiMocks.getIncomeReport.mockResolvedValue({ rows: [], total: {} })
    wrapper = mount(Reports, mountOptions)
    await flushPromises()

    expect(wrapper.vm.reportTabs).toHaveLength(5)

    wrapper.vm.tab = 'cost'
    await flushPromises()
    expect(apiMocks.getCostReport).toHaveBeenCalledWith({ months: 12 })
  })

  it('权限在页面上被回收时，选中项从维修成本退回收入统计', async () => {
    apiMocks.getIncomeReport.mockResolvedValue({ rows: [], total: {} })
    wrapper = mount(Reports, mountOptions)
    await flushPromises()

    wrapper.vm.tab = 'cost'
    await flushPromises()
    expect(wrapper.vm.tab).toBe('cost')

    userStoreRef.store.isAdmin = false
    await nextTick()
    await flushPromises()
    expect(wrapper.vm.tab).toBe('income')
  })
})

describe('Reports 收入表合计与金额格式', () => {
  it.each(['income', 'occupancy', 'cost'])('%s 图表从有数据到空态再返回时不保留旧图形', async tab => {
    const { init } = await import('echarts')
    const charts = []
    const createChart = chartMocks.init.getMockImplementation()
    chartMocks.init.mockImplementation(() => {
      const chart = init(null, null, { renderer: 'svg', ssr: true, width: 640, height: 300 })
      charts.push(chart)
      return chart
    })
    const responses = {
      income: { api: apiMocks.getIncomeReport, full: { rows: [{ month: '2026-09', due: 80, rent_received: 60, utility_received: 10, received: 70 }], total: {} }, empty: { rows: [], total: {} } },
      occupancy: { api: apiMocks.getOccupancyReport, full: { rows: [{ month: '2026-09', rate: 80 }] }, empty: { rows: [] } },
      cost: { api: apiMocks.getCostReport, full: { months: ['2026-09'], by_month: [80], by_category: [], total: 80 }, empty: { months: [], by_month: [], by_category: [], total: 0 } },
    }
    const response = responses[tab]
    apiMocks.getIncomeReport.mockResolvedValue({ rows: [], total: {} })
    response.api.mockResolvedValue(response.full)
    try {
      wrapper = mount(Reports, mountOptions)
      await flushPromises()
      if (tab !== 'income') {
        wrapper.vm.tab = tab
        await flushPromises()
      }
      const chart = charts.at(-1)
      expect(chart.getOption().series.some(series => series.data.includes(80))).toBe(true)
      response.api.mockResolvedValue(response.empty)
      await wrapper.vm.loadAll()
      await flushPromises()
      expect(chart.getOption().series || []).toEqual([])
      expect(chart.renderToSVGString()).toContain(tab === 'cost' ? '没有维修支出' : '暂无数据')
      response.api.mockResolvedValue(response.full)
      await wrapper.vm.loadAll()
      await flushPromises()
      expect(chart.getOption().series.some(series => series.data.includes(80))).toBe(true)
      expect(chart.renderToSVGString()).not.toContain(tab === 'cost' ? '没有维修支出' : '暂无数据')
    } finally {
      wrapper?.unmount()
      charts.forEach(chart => { if (!chart.isDisposed()) chart.dispose() })
      chartMocks.init.mockImplementation(createChart)
    }
  })
  const incomeRow = (over = {}) => ({
    month: '2026-09', due: 1000, period_received: 1000, received: 1000,
    rent_received: 800, utility_received: 120, other_received: 80, cost: 320, net: 680,
    ...over,
  })

  const mountIncome = async (rows) => {
    apiMocks.getIncomeReport.mockResolvedValue({ rows, total: {} })
    wrapper = mount(Reports, {
      global: {
        stubs: { ...mountOptions.global.stubs },
      },
    })
    await flushPromises()
  }

  it('维修成本列带货币符号，与同表其它金额列一致', async () => {
    await mountIncome([incomeRow()])
    const text = wrapper.text()
    expect(text).toContain('−¥320.00') // 规则变化（U-32）：负数统一 −¥
    expect(text).toContain('¥800.00')
  })

  it('合计行取后端 total（与 KPI 同一来源，C-12），不在前端逐行浮点相加', async () => {
    apiMocks.getIncomeReport.mockResolvedValue({
      rows: [incomeRow(), incomeRow({ month: '2026-08', rent_received: '200.50', cost: '79.50' })],
      total: { due: 2000, period_received: 0, received: 2000, rent: 1000.5, utility: 0, other: 0, overpaid_returned: 0, cost: 399.5, net: 1600.5 },
    })
    wrapper = mount(Reports, { global: { stubs: { ...mountOptions.global.stubs } } })
    await flushPromises()
    const summary = wrapper.find('tfoot').findAll('th').map(cell => cell.text())
    expect(wrapper.find('tfoot').exists()).toBe(true)
    expect(summary[1]).toBe('¥2,000.00')
    expect(summary[3]).toBe('¥2,000.00')
    expect(summary[4]).toBe('¥1,000.50')
    // 第 8 列是新增的「退回多缴」，没有多缴时显示 —；维修成本顺延到第 9 列
    expect(summary[7]).toBe('—')
    // 规则变化（U-32）：维修成本合计与行一致显示为负（冲减）
    expect(summary[8]).toBe('−¥399.50')
    expect(summary.every((cell) => !String(cell).includes('NaN'))).toBe(true)
  })

  it('没有收入记录时不渲染合计页脚', async () => {
    await mountIncome([])
    expect(wrapper.find('tfoot').exists()).toBe(false)
  })

  it('净收入为负时使用亏损语义，非负时使用正常语义', async () => {
    await mountIncome([incomeRow({ net: -120 }), incomeRow({ month: '2026-08', net: 80 })])
    expect(wrapper.vm.netTone(-120)).toBe('bad')
    expect(wrapper.vm.netTone(0)).toBe('ok')
    expect(wrapper.vm.netTone(80)).toBe('ok')
  })
})

describe('Reports 押金台账副行语义', () => {
  it('副行说明多缴是独立部分，与主数字（不含多缴）对齐', async () => {
    apiMocks.getIncomeReport.mockResolvedValue({ rows: [], total: {} })
    apiMocks.getDepositReport.mockResolvedValue({
      summary: {
        collected: 2000, refunded: 1000, refunded_overpaid: 300,
        holding: 1000, pending_refund: 2000, pending_overpaid: 300,
      },
      rows: [], total_count: 0,
    })
    wrapper = mount(Reports, {
      global: {
        stubs: { ...mountOptions.global.stubs },
      },
    })
    await flushPromises()
    wrapper.vm.tab = 'deposit'
    await flushPromises()

    const text = wrapper.text()
    // 数据条是「数字在上、标签在下、副行最后」：副行里的「上数」指的就是这一格顶上的主数字
    expect(text).toContain('¥1,000.00累计退还押金另有多缴退还 ¥300.00（未含在上数）')
    expect(text).toContain('¥2,000.00待退给租客另有多缴待退 ¥300.00（未含在上数）')
    expect(text).toContain('另有多缴退还 ¥300.00（未含在上数）')
    expect(text).toContain('另有多缴待退 ¥300.00（未含在上数）')
    // 旧文案说「含多缴」，按「累计收 − 累计退」人工核对必然对不上
    expect(text).not.toContain('含多缴退还')
    expect(text).not.toContain('含待退多缴')
  })
})

describe('Reports 收入报表导出', () => {
  it('导出进行中再次点击不会重复请求，结束后按钮复位', async () => {
    apiMocks.getIncomeReport.mockResolvedValue({ rows: [], total: {} })
    const pending = deferred()
    apiMocks.exportIncomeReport.mockReturnValueOnce(pending.promise)
    const createObjectURL = vi.fn(() => 'blob:report')
    const revokeObjectURL = vi.fn()
    const originalURL = { create: URL.createObjectURL, revoke: URL.revokeObjectURL }
    URL.createObjectURL = createObjectURL
    URL.revokeObjectURL = revokeObjectURL
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    try {
      wrapper = mount(Reports, mountOptions)
      await flushPromises()
      const button = () => wrapper.findAll('button').find((item) => item.text() === '导出报表')
      await button().trigger('click')
      expect(button().element.disabled).toBe(true)
      await wrapper.vm.exportIncome()
      expect(apiMocks.exportIncomeReport).toHaveBeenCalledTimes(1)

      pending.resolve(new Blob(['x']))
      await flushPromises()
      expect(click).toHaveBeenCalledTimes(1)
      expect(button().element.disabled).toBe(false)
    } finally {
      URL.createObjectURL = originalURL.create
      URL.revokeObjectURL = originalURL.revoke
      click.mockRestore()
    }
  })

  it('导出失败时按钮复位，不抛未处理异常', async () => {
    apiMocks.getIncomeReport.mockResolvedValue({ rows: [], total: {} })
    apiMocks.exportIncomeReport.mockRejectedValueOnce(Object.assign(new Error('Request failed'), { isAxiosError: true }))
    wrapper = mount(Reports, mountOptions)
    await flushPromises()
    await expect(wrapper.vm.exportIncome()).resolves.toBeUndefined()
    expect(wrapper.vm.exporting).toBe(false)
  })
})

describe('Reports 第二轮口径展示', () => {
  it('收入报表单列退回多缴（冲减，显示为负）并给出说明', async () => {
    apiMocks.getIncomeReport.mockResolvedValue({
      rows: [{ month: '2026-09', due: 1000, period_received: 1000, received: 700, rent_received: 700, utility_received: 0, other_received: 0, overpaid_returned: 300, cost: 0, net: 700 }],
      total: { overpaid_returned: 300 },
    })
    wrapper = mount(Reports, mountOptions)
    await flushPromises()
    expect(wrapper.text()).toContain('退回给租客的多缴不是收入')
    const footer = wrapper.find('tfoot').findAll('th').map((cell) => cell.text())
    expect(footer[7]).toBe(money(-300))
  })

  it('押金台账显示抵扣欠缴，空置报表显示每房统计天数', async () => {
    apiMocks.getIncomeReport.mockResolvedValue({ rows: [], total: {} })
    apiMocks.getDepositReport.mockResolvedValue({ summary: { collected: 3000, refunded: 1000, applied: 800, holding: 1200 }, rows: [], total_count: 0 })
    apiMocks.getVacancyReport.mockResolvedValue({ window_days: 365, rows: [{ room_id: 1, room_no: 'A1', courtyard_name: '东院', status: 'vacant', rent_price: 900, occupied_days: 10, vacant_days: 50, window_days: 60, vacancy_rate: 83.3, estimated_loss: 1500 }] })
    wrapper = mount(Reports, mountOptions)
    await flushPromises()
    wrapper.vm.tab = 'deposit'
    await flushPromises()
    expect(wrapper.text()).toContain('抵扣欠缴')
    expect(wrapper.text()).toContain('累计退还押金 − 抵扣欠缴')
    wrapper.vm.tab = 'vacancy'
    await flushPromises()
    expect(wrapper.text()).toContain('统计天数')
    const vacancyRow = wrapper.findAll('table').map((table) => table.find('tbody tr')).find((row) => row.exists() && row.text().includes('A1'))
    expect(vacancyRow.text()).toContain('60')
  })
})

describe('Reports 本轮修复（E3 / U-30 / U-31）', () => {
  beforeEach(() => {
    apiMocks.getOccupancyReport.mockResolvedValue({ rows: [] })
  })

  it('E3：顶部 KPI 增加「其他收入」，并说明净收入公式与「其他」的范围', async () => {
    apiMocks.getIncomeReport.mockResolvedValue({
      rows: [],
      total: { due: 2000, period_received: 1900, received: 1900, rent: 1200, utility: 300, other: 450.5, cost: 100, net: 1850.5 },
    })
    wrapper = mount(Reports, mountOptions)
    await flushPromises()
    const labels = wrapper.findAll('.stat-label').map((node) => node.text())
    expect(labels).toContain('其他收入')
    expect(labels.indexOf('其他收入')).toBe(labels.indexOf('水电收入') + 1)
    const other = wrapper.findAll('.stat').find((node) => node.text().includes('其他收入'))
    expect(other.text()).toContain('¥450.50')
    const formula = wrapper.find('[data-test="income-formula"]').text()
    expect(formula).toContain('净收入 = 租金 + 水电 + 其他 − 维修成本')
    expect(formula).toContain('赔偿、报修收费、手工开单、退租追加扣款')
  })

  it('U-31：入住率 null（总房日 0）显示「—」，不是 0%', async () => {
    apiMocks.getIncomeReport.mockResolvedValue({ rows: [], total: {} })
    apiMocks.getOccupancyReport.mockResolvedValue({ rows: [
      { month: '2025-10', rate: null, occupied_room_days: 0, total_room_days: 0 },
      { month: '2025-11', rate: 0, occupied_room_days: 0, total_room_days: 300 },
      { month: '2025-12', rate: 60, occupied_room_days: 186, total_room_days: 310 },
    ] })
    wrapper = mount(Reports, mountOptions)
    await flushPromises()
    wrapper.vm.tab = 'occupancy'
    await flushPromises()
    const rows = wrapper.findAll('tbody tr').filter((row) => /2025-1[012]/.test(row.text()))
    expect(rows[0].text()).toContain('—')
    expect(rows[0].text()).not.toContain('0%')
    expect(rows[1].text()).toContain('0.0%')
    // 统一 1 位小数：JSON 里的 60.0 到前端是 60，不能显示成 60%（同列有 3.5% 时混排）
    expect(rows[2].text()).toContain('60.0%')
  })

  it('U-30：押金台账「标记」列非多缴行不显示 0', async () => {
    apiMocks.getIncomeReport.mockResolvedValue({ rows: [], total: {} })
    apiMocks.getDepositReport.mockResolvedValue({ summary: {}, total_count: 2, rows: [
      { bill_no: 'YJ1', kind: '收取', room_no: 'A1', tenant_name: '张三', courtyard_name: '东院', overpaid: 0, amount_received: 1000, due_date: '2026-09-01' },
      { bill_no: 'TK1', kind: '退还', room_no: 'A1', tenant_name: '张三', courtyard_name: '东院', overpaid: 642.86, amount_received: 1642.86, due_date: '2026-09-10' },
    ] })
    wrapper = mount(Reports, mountOptions)
    await flushPromises()
    wrapper.vm.tab = 'deposit'
    await flushPromises()
    const rows = wrapper.findAll('tbody tr').filter((row) => /YJ1|TK1/.test(row.text()))
    const markCell = (row) => row.findAll('td')[3].text()
    expect(markCell(rows[0])).toBe('—')
    expect(markCell(rows[1])).toContain('多缴')
  })

  it('C-21：押金台账显示完整日期（跨年可辨），结清的取结清日，未结清的标「应缴」；押金页不显示时间范围', async () => {
    apiMocks.getIncomeReport.mockResolvedValue({ rows: [], total: {} })
    apiMocks.getDepositReport.mockResolvedValue({ summary: {}, total_count: 2, rows: [
      { bill_no: 'YJ1', kind: '收取', room_no: 'A1', overpaid: 0, amount_received: 1000, due_date: '2025-09-01', paid_at: '2025-09-03' },
      { bill_no: 'YJ2', kind: '收取', room_no: 'A2', overpaid: 0, amount_received: 0, due_date: '2026-09-01', paid_at: null },
    ] })
    wrapper = mount(Reports, mountOptions)
    await flushPromises()
    expect(wrapper.find('[aria-label="统计时间范围"]').exists()).toBe(true)
    wrapper.vm.tab = 'deposit'
    await flushPromises()
    const text = wrapper.findAll('tbody tr').map((row) => row.text()).join('|')
    expect(text).toContain('2025-09-03')
    expect(text).toContain('2026-09-01 应缴')
    expect(wrapper.find('[aria-label="统计时间范围"]').exists()).toBe(false)
  })

  it('维修成本合计与行一致显示为负', async () => {
    apiMocks.getIncomeReport.mockResolvedValue({ rows: [
      { month: '2026-08', due: 0, period_received: 0, received: 0, rent_received: 0, utility_received: 0, other_received: 0, cost: 100.1, net: -100.1 },
      { month: '2026-09', due: 0, period_received: 0, received: 0, rent_received: 0, utility_received: 0, other_received: 0, cost: 200.2, net: -200.2 },
    ], total: { cost: 300.3, net: -300.3 } })
    wrapper = mount(Reports, mountOptions)
    await flushPromises()
    const footer = wrapper.find('tfoot').findAll('th').map((cell) => cell.text())
    expect(footer[8]).toBe('−¥300.30')
  })
})
