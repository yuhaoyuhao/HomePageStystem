import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { deferred, nuxtUIStubs, slotStub } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({ getDashboardStats: vi.fn() }))
// 图表替身要能断言「没有把空数据画成空态」，所以句柄必须留在外面
const echartsMocks = vi.hoisted(() => ({
  init: vi.fn(() => ({ setOption: vi.fn(), resize: vi.fn(), dispose: vi.fn() })),
}))

vi.mock('../api', () => apiMocks)
const chartFont = vi.hoisted(() => ({ value: 13 }))
vi.mock('../utils/echarts', async () => ({
  ...await vi.importActual('../utils/echarts'),
  default: echartsMocks,
  // series 是图表的系列色板（主数据色 / 第二色相 / 中性灰），
  // 少了它工作台的堆叠图拿不到颜色，setOption 会静默失败
  chartTokens: () => ({ primary: '#111', primarySoft: '#222', success: '#333', warning: '#444', danger: '#555', info: '#222', muted: '#666', secondary: '#777', series: ['#111', '#222', '#666'], font: chartFont.value, axisLine: '#888', splitLine: '#999', tooltipBg: '#fff', tooltipBorder: '#ddd' }),
  baseTooltip: () => ({}),
  emptyChartOption: () => ({}),
  bindThemeChange: () => vi.fn(),
  withAlpha: () => 'rgba(0,0,0,0)',
}))

const userMock = vi.hoisted(() => ({ isAdmin: true }))
vi.mock('../stores/user', () => ({ useUserStore: () => userMock }))
const appMock = vi.hoisted(() => ({ simpleHome: false, setSimpleHome: vi.fn() }))
vi.mock('../stores/app', () => ({ useAppStore: () => appMock }))

const { default: Dashboard } = await import('./Dashboard.vue')

const statsPayload = (over = {}) => ({
  integrity: { ok: true, broken: [], issues: [], checked_at: '2026-10-01T00:00:00' },
  kpi: {
    month_due: 1200, month_received: 1200, recovery_rate: 100,
    occupancy_rate: 66.7, vacant_rooms: 3, total_rooms: 10, rentable_rooms: 9,
    expiring_30: 1, reminder_days: 30, expired_pending: 0,
    overdue_count: 0, overdue_amount: 0, repair_open: 0, repair_year_cost: 0,
    deposit_refund_pending: 2000, deposit_overpaid_pending: 300,
  },
  income_trend: { months: [], rent: [], utility: [], other: [] },
  room_status: { rented: 6, vacant: 3, disabled: 1 },
  due_vs_received: { months: [], due: [], received: [] },
  expiring_leases: [], overdue_bills: [], aging: {}, recent_payments: [], open_repairs: [],
  ...over,
})

const mountDashboard = () => mount(Dashboard, {
  global: {
    mocks: { $router: { push: vi.fn() } },
    stubs: { ...nuxtUIStubs(), RouterLink: slotStub('RouterLink'), IntegrityAlert: true, PaymentDrawer: true },
  },
})

const mountView = (payload = statsPayload()) => {
  apiMocks.getDashboardStats.mockResolvedValue(payload)
  return mountDashboard()
}

let wrapper
beforeEach(() => {
  vi.clearAllMocks()
  userMock.isAdmin = true
})
afterEach(() => wrapper?.unmount())

describe('工作台图表文字布局', () => {
  it.each([12.5, 14, 15, 17])('图表字号 %s 时月份标签与底部图例保留间隔', async font => {
    const { default: realCharts } = await vi.importActual('../utils/echarts')
    const { SVGRenderer } = await import('echarts/renderers')
    realCharts.use([SVGRenderer])
    const measure = vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ measureText: text => ({ width: String(text).length * font * .6 }) })
    const previousInit = echartsMocks.init.getMockImplementation()
    const charts = []
    echartsMocks.init.mockImplementation(() => {
      const chart = realCharts.init(null, null, { renderer: 'svg', ssr: true, width: 360, height: 230 })
      charts.push(chart)
      return chart
    })
    chartFont.value = font
    try {
      const months = Array.from({ length: 12 }, (_, i) => `2026-${String(i + 1).padStart(2, '0')}`)
      wrapper = mountView(statsPayload({ income_trend: { months, rent: months.map(() => 1000), utility: months.map(() => 100), other: months.map(() => 50) }, due_vs_received: { months, due: months.map(() => 1200), received: months.map(() => 1150) } }))
      await flushPromises()
      const bounds = (chart, type) => {
        const model = chart.getModel().getComponent(type)
        const group = chart.getViewOfComponentModel(model).group
        const rect = group.getBoundingRect().clone()
        rect.applyTransform(group.getComputedTransform())
        return rect
      }
      for (const chart of [charts[0]]) {
        expect(chart.getOption().tooltip[0].valueFormatter(11362.900000000001, 9)).toBe('¥11,362.90')
        expect(chart.getOption().yAxis[0].axisLabel.formatter(12000, 6)).toBe('¥12,000.00')
        const axis = bounds(chart, 'xAxis'), legend = bounds(chart, 'legend')
        expect(axis.y + axis.height + 6).toBeLessThanOrEqual(legend.y)
        expect(legend.y + legend.height).toBeLessThanOrEqual(chart.getHeight())
      }
    } finally {
      wrapper?.unmount()
      charts.forEach(chart => { if (!chart.isDisposed()) chart.dispose() })
      echartsMocks.init.mockImplementation(previousInit)
      chartFont.value = 13
      measure.mockRestore()
    }
  })
})

describe('Dashboard KPI 口径', () => {
  // 原型复刻：待办按紧急度分三层。跑绿不代表分组渲染出来了，这里直接断言 DOM。
  it('复刻：今日待办按「今天 / 本周内 / 不急」分三层，空组不渲染标题', async () => {
    wrapper = mountView(statsPayload({
      kpi: {
        ...statsPayload().kpi,
        overdue_count: 2, expired_pending: 1, expiring_30: 3,
        repair_open: 4, deposit_refund_pending: 0,
      },
    }))
    await flushPromises()

    const groups = wrapper.findAll('.todo-group')
    expect(groups).toHaveLength(3)
    expect(groups.map((g) => g.find('.todo-group-label').text()))
      .toEqual(['需要今天处理', '本周内', '不急，但别忘'])
    // error 组只有逾期账单一条
    expect(groups[0].findAll('.task-row')).toHaveLength(1)
    expect(groups[0].text()).toContain('逾期账单')
    // info 组：到期 + 报修 + 待退押金（「没有待退押金」也算一条待办，仍在组内）
    expect(groups[2].findAll('.task-row').length).toBeGreaterThanOrEqual(3)
  })

  // 空组不留标题。没有待退租时不该挂一个空的「本周内」。
  // 注意 info 组常驻：待退押金即使为 0 也显示「没有待退押金」，那是对「已检查、无异常」的确认，不是死值。
  it('复刻：没有待退租时不渲染空的「本周内」分组', async () => {
    wrapper = mountView(statsPayload({
      kpi: { ...statsPayload().kpi, expired_pending: 0 },
    }))
    await flushPromises()

    const labels = wrapper.findAll('.todo-group-label').map((n) => n.text())
    expect(labels).not.toContain('本周内')
    expect(wrapper.findAll('.todo-group-label').length).toBe(labels.filter(Boolean).length)
  })

  it('入住率副行用可租房间数做分母，主数字与副行能互相推导', async () => {
    wrapper = mountView()
    await flushPromises()

    const card = wrapper.findAll('.stat-link, .task-row').find((c) => c.text().includes('入住率'))
    expect(card.text()).toContain('66.7%')
    // 分母必须是 9（10 间停用 1 间），写 10 会算出 60%，与主数字矛盾
    expect(card.text()).toContain('在租 6 / 在用 9 间')
    expect(card.text()).not.toContain('6 / 10 间')
    // 房态面板与入住率同一分母：停用房算进总数，不算进「在用」
    const panel = wrapper.findAll('.panel-header').find((p) => p.text().includes('房态分布'))
    expect(panel.text()).toContain('共 10 间，在用 9 间（停用的不算）')
  })

  it('已收与回收率跳到该账期的全部账单，不只跳已结清（C-13）', async () => {
    wrapper = mountView()
    await flushPromises()
    const links = wrapper.findAll('.stat-link, .task-row').map((c) => [c.text(), c.attributes('to') || c.attributes('href') || ''])
    const received = links.find(([text]) => text.includes('已收') && !text.includes('/'))
    const rate = links.find(([text]) => text.includes('回收率'))
    expect(received[1]).toMatch(/^\/bills\?period=\d{4}-\d{2}$/)
    expect(rate[1]).toMatch(/^\/bills\?period=\d{4}-\d{2}$/)
  })

  it('有在租房间但账期应收为 0：提示还没出账（L-1）', async () => {
    const base = statsPayload()
    wrapper = mountView({ ...base, kpi: { ...base.kpi, month_due: 0, month_received: 0, recovery_rate: null } })
    await flushPromises()
    expect(wrapper.find('[data-test="period-not-billed"]').text()).toContain('还没有出账')
  })

  it('已出账时不显示「还没出账」提示', async () => {
    wrapper = mountView()
    await flushPromises()
    expect(wrapper.find('[data-test="period-not-billed"]').exists()).toBe(false)
  })

  it('待退押金主数字只含押金，多缴单独说明，与押金台账同源同值', async () => {
    wrapper = mountView()
    await flushPromises()

    const card = wrapper.findAll('.stat-link, .task-row').find((c) => c.text().includes('待退押金'))
    // 后端 ledger 的 pending_refund = 2000（押金），多缴 300 独立一栏
    expect(card.text()).toContain('¥2,000')
    expect(card.text()).toContain('¥300')
    expect(card.text()).toContain('另有多交的房租 ¥300.00 要一起退')
    // 点进去只看还没退完的押金退还单，与卡片数字同一批单（C-13）
    expect(card.attributes('to') || card.attributes('href')).toBe('/bills?status=refund_pending')
  })

  it('没有要退的押金就不列这一项，也不算进「N 项待处理」', async () => {
    const payload = statsPayload()
    payload.kpi.deposit_refund_pending = 0
    payload.kpi.deposit_overpaid_pending = 0
    wrapper = mountView(payload)
    await flushPromises()

    const card = wrapper.findAll('.stat-link, .task-row').find((c) => c.text().includes('待退押金'))
    expect(card).toBeUndefined()
    const count = Number(wrapper.find('.tasks-count b').text())
    expect(count).toBe(wrapper.findAll('.task-row').length)
  })

  it('什么都处理完了，待办写一句「今天没有要处理的事」', async () => {
    const payload = statsPayload()
    Object.assign(payload.kpi, { overdue_count: 0, expired_pending: 0, expiring_30: 0, repair_open: 0, deposit_refund_pending: 0, deposit_overpaid_pending: 0 })
    wrapper = mountView(payload)
    await flushPromises()
    expect(wrapper.find('[data-test="todo-empty"]').exists()).toBe(true)
    expect(wrapper.find('.tasks-count b').text()).toBe('0')
  })
})

describe('Dashboard 环比', () => {
  const withMonths = (months, due, received) => statsPayload({
    due_vs_received: { months, due, received },
  })

  it('末月是未过完的本月时不展示环比（半个月比整月必然偏负）', async () => {
    const now = new Date()
    const current = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`
    const prev = new Date(now.getFullYear(), now.getMonth() - 1, 1)
    const prevStr = `${prev.getFullYear()}-${String(prev.getMonth() + 1).padStart(2, '0')}`

    // 本月才收了 100，上月整月 1000 → 朴素算法会给 -90%
    wrapper = mountView(withMonths([prevStr, current], [1000, 1000], [1000, 100]))
    await flushPromises()

    const card = wrapper.findAll('.stat-link, .task-row').find((c) => c.text().includes('本月已收'))
    expect(card.text()).not.toContain('%')
    expect(wrapper.find('.stat-delta').exists()).toBe(false)
  })

  it('末月是完整月份时环比照常展示', async () => {
    const now = new Date()
    const mk = (offset) => {
      const d = new Date(now.getFullYear(), now.getMonth() - offset, 1)
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
    }
    // 用倒数第二、倒数第三个月，确保末月不是本月
    wrapper = mountView(withMonths([mk(3), mk(2), mk(1)], [1000, 1000, 1200], [1000, 1000, 1200]))
    await flushPromises()

    expect(wrapper.find('.stat-delta').exists()).toBe(true)
  })

  it('上月为 0 时不展示环比（除零守卫保留）', async () => {
    const now = new Date()
    const mk = (offset) => {
      const d = new Date(now.getFullYear(), now.getMonth() - offset, 1)
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
    }
    wrapper = mountView(withMonths([mk(3), mk(2), mk(1)], [1000, 0, 1200], [0, 0, 1200]))
    await flushPromises()

    expect(wrapper.find('.stat-delta').exists()).toBe(false)
  })
})

describe('Dashboard 失败态与卸载', () => {
  it('接口失败时不把空数据画成「暂无房间，先去录入房源」', async () => {
    apiMocks.getDashboardStats.mockRejectedValue(new Error('网络断了'))
    wrapper = mount(Dashboard, {
      global: {
        mocks: { $router: { push: vi.fn() } },
        stubs: { ...nuxtUIStubs(), RouterLink: slotStub('RouterLink'), IntegrityAlert: true, PaymentDrawer: true },
      },
    })
    await flushPromises()

    expect(wrapper.vm.loadError).toBeTruthy()
    expect(wrapper.text()).toContain('工作台数据加载失败')
    expect(wrapper.text()).not.toContain('暂无房间')
    // 图表一次都不该初始化
    expect(echartsMocks.init).not.toHaveBeenCalled()
  })

  it('加载中离开工作台：请求返回后不初始化已销毁的容器，也不留监听', async () => {
    const pending = deferred()
    const addSpy = vi.spyOn(window, 'addEventListener')
    const removeSpy = vi.spyOn(window, 'removeEventListener')
    apiMocks.getDashboardStats.mockReturnValue(pending.promise)

    wrapper = mount(Dashboard, {
      global: {
        mocks: { $router: { push: vi.fn() } },
        stubs: { ...nuxtUIStubs(), RouterLink: slotStub('RouterLink'), IntegrityAlert: true, PaymentDrawer: true },
      },
    })
    const resizeAdds = () => addSpy.mock.calls.filter(([type]) => type === 'resize').length

    // 监听必须在 onMounted 同步注册，而不是 await 之后
    expect(resizeAdds()).toBe(1)
    wrapper.unmount()
    const resizeRemoves = removeSpy.mock.calls.filter(([type]) => type === 'resize').length
    expect(resizeRemoves).toBe(1)

    // 请求这时才回来
    pending.resolve(statsPayload())
    await flushPromises()
    // 容器已随组件销毁，再 init 就是 echarts.init(null) 的未处理 rejection
    expect(echartsMocks.init).not.toHaveBeenCalled()

    addSpy.mockRestore()
    removeSpy.mockRestore()
  })

  it('已加载离开工作台时销毁图表并移除 resize 监听', async () => {
    const removeSpy = vi.spyOn(window, 'removeEventListener')
    apiMocks.getDashboardStats.mockResolvedValue(statsPayload())
    wrapper = mountDashboard()
    await flushPromises()
    const chartHandles = echartsMocks.init.mock.results.map(result => result.value)
    expect(chartHandles).toHaveLength(1)

    wrapper.unmount()
    expect(chartHandles.every(chart => chart.dispose.mock.calls.length === 1)).toBe(true)
    expect(removeSpy.mock.calls.filter(([type]) => type === 'resize')).toHaveLength(1)
    removeSpy.mockRestore()
    wrapper = null
  })
})

describe('Dashboard 局部刷新与结构顺序', () => {
  it('移动端 DOM 先读待办，再读列表和图表；刷新期间保留旧账期数据与图表容器', async () => {
    const initial = deferred()
    const refresh = deferred()
    apiMocks.getDashboardStats.mockReset().mockReturnValueOnce(initial.promise).mockReturnValueOnce(refresh.promise)
    wrapper = mountDashboard()

    initial.resolve(statsPayload({ period: '2026-10' }))
    await flushPromises()

    const headings = wrapper.findAll('h2').map(node => node.text())
    // 复刻原型的阅读顺序：先待办，再右栏的收款进度与最近收付，图表整条沉到最后
    expect(headings.indexOf('今日待办')).toBeLessThan(headings.indexOf('最近收付'))
    expect(headings.indexOf('最近收付')).toBeLessThan(headings.indexOf('近12个月收入'))
    const trendElement = wrapper.find('.dashboard-trend').element
    const oldKpi = wrapper.findAll('[data-test="kpi-value"]')[0].text()
    const oldLink = wrapper.find('.stat-strip .stat-link').attributes('to') || wrapper.find('.stat-strip .stat-link').attributes('href')

    wrapper.vm.selectedPeriod = '2026-09'
    await flushPromises()

    expect(wrapper.find('[data-test="dashboard-refreshing"]').text()).toContain('2026-09')
    expect(wrapper.find('[data-test="dashboard-refreshing"]').text()).toContain('2026-10')
    expect(wrapper.find('.dashboard-trend').element).toBe(trendElement)
    expect(wrapper.findAll('[data-test="kpi-value"]')[0].text()).toBe(oldKpi)
    expect(wrapper.find('.stat-strip .stat-link').attributes('to') || wrapper.find('.stat-strip .stat-link').attributes('href')).toBe(oldLink)
    expect(echartsMocks.init).toHaveBeenCalledTimes(1)

    refresh.resolve(statsPayload({ period: '2026-09', kpi: { ...statsPayload().kpi, month_due: 900 } }))
    await flushPromises()

    expect(wrapper.find('[data-test="dashboard-refresh-status"]').exists()).toBe(false)
    expect(wrapper.find('.stat-strip .stat-link').attributes('to') || wrapper.find('.stat-strip .stat-link').attributes('href')).toBe('/bills?period=2026-09')
    expect(wrapper.findAll('[data-test="kpi-value"]')[0].text()).toBe('¥900.00')
    expect(wrapper.find('.dashboard-trend').element).toBe(trendElement)
    expect(echartsMocks.init).toHaveBeenCalledTimes(1)
    const chart = echartsMocks.init.mock.results[0].value
    expect(chart.setOption.mock.calls.at(-1)[1]).toEqual({ notMerge: true })
  })

  it('刷新失败时保留旧账期数据并提供重试入口', async () => {
    apiMocks.getDashboardStats.mockResolvedValueOnce(statsPayload({ period: '2026-10' }))
    wrapper = mountDashboard()
    await flushPromises()
    const oldKpi = wrapper.findAll('[data-test="kpi-value"]')[0].text()

    const refresh = deferred()
    apiMocks.getDashboardStats.mockReturnValueOnce(refresh.promise)
    const request = wrapper.vm.retryLoad('2026-09')
    await flushPromises()
    refresh.reject(new Error('账期网络失败'))
    await request
    await flushPromises()

    expect(wrapper.vm.loadError).toBeTruthy()
    expect(wrapper.find('[data-test="dashboard-refresh-error"]').text()).toContain('账期 2026-09 更新失败')
    expect(wrapper.find('[data-test="dashboard-refresh-error"]').text()).toContain('已保留 2026-10 数据')
    expect(wrapper.findAll('[data-test="kpi-value"]')[0].text()).toBe(oldKpi)
    expect(wrapper.find('.stat-strip .stat-link').attributes('to') || wrapper.find('.stat-strip .stat-link').attributes('href')).toBe('/bills?period=2026-10')

    apiMocks.getDashboardStats.mockResolvedValueOnce(statsPayload({ period: '2026-09', kpi: { ...statsPayload().kpi, month_due: 900 } }))
    await wrapper.find('[data-test="dashboard-refresh-status"] button').trigger('click')
    await flushPromises()
    expect(apiMocks.getDashboardStats).toHaveBeenLastCalledWith({ period: '2026-09' })
    expect(wrapper.vm.loadError).toBe(null)
    expect(wrapper.find('.stat-strip .stat-link').attributes('to') || wrapper.find('.stat-strip .stat-link').attributes('href')).toBe('/bills?period=2026-09')
  })

  it('较早请求迟到时不会覆盖较新的账期结果', async () => {
    apiMocks.getDashboardStats.mockResolvedValueOnce(statsPayload({ period: '2026-10' }))
    wrapper = mountDashboard()
    await flushPromises()

    const older = deferred()
    const newer = deferred()
    apiMocks.getDashboardStats.mockReset().mockReturnValueOnce(older.promise).mockReturnValueOnce(newer.promise)
    const olderRequest = wrapper.vm.retryLoad('2026-09')
    const newerRequest = wrapper.vm.retryLoad('2026-08')
    await flushPromises()

    newer.resolve(statsPayload({ period: '2026-08', kpi: { ...statsPayload().kpi, month_due: 800 } }))
    await newerRequest
    await flushPromises()
    older.resolve(statsPayload({ period: '2026-09', kpi: { ...statsPayload().kpi, month_due: 900 } }))
    await olderRequest
    await flushPromises()

    expect(wrapper.find('.stat-strip .stat-link').attributes('to') || wrapper.find('.stat-strip .stat-link').attributes('href')).toBe('/bills?period=2026-08')
    expect(wrapper.findAll('[data-test="kpi-value"]')[0].text()).toBe('¥800.00')
  })
})

describe('工作台待办跳转与收付备注', () => {
  it('未处理报修在待办里按状态跳转，最近收付有备注才显示', async () => {
    const base = statsPayload()
    wrapper = mountView(statsPayload({
      kpi: { ...base.kpi, repair_open: 2, repair_year_cost: 3840 },
      open_repairs: [{ id: 3, order_no: 'BX20261001001', room_no: 'A101', title: '漏水', status: 'pending' }],
      recent_payments: [
        { id: 1, amount: 500, direction: 'in', pay_method: 'cash', paid_at: '2026-10-01T09:00:00', room_no: 'A101', remark: '押一付一首期' },
        { id: 2, amount: 300, direction: 'in', pay_method: 'wechat', paid_at: '2026-10-02T09:00:00', room_no: 'A102', remark: null },
      ],
    }))
    await flushPromises()
    // 复刻后工作台不再放报修表格，明细由待办这一行直达筛选后的工单列表
    const repairRow = wrapper.findAll('.task-row').find((row) => row.text().includes('未处理报修'))
    expect(repairRow.attributes('to') || repairRow.attributes('href')).toBe('/repairs?status=open')
    expect(repairRow.text()).toContain('¥3,840.00')
    const remarks = wrapper.findAll('.payment-remark')
    expect(remarks).toHaveLength(1)
    expect(remarks[0].text()).toBe('备注：押一付一首期')
  })
})

describe('工作台回收率与长金额（U-29 / U-34）', () => {
  it('回收率 99.98 显示 99.98%，不进位成 100%；院落进度同样', async () => {
    wrapper = mountView(statsPayload({
      kpi: { ...statsPayload().kpi, recovery_rate: 99.98 },
      courtyard_collection: [{ id: 1, name: '东院', amount_due: 10000, amount_received: 9998, recovery_rate: 99.98 }],
    }))
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('99.98%')
    expect(text).not.toContain('100%')
    expect(text).not.toContain('100.00%')
  })

  it('回收率缺失显示 —', async () => {
    wrapper = mountView(statsPayload({ kpi: { ...statsPayload().kpi, recovery_rate: null } }))
    await flushPromises()
    const values = wrapper.findAll('[data-test="kpi-value"]').map((node) => node.text())
    expect(values[2]).toBe('—')
  })

  it('9 位数金额的 KPI 加长数字样式，短金额不加', async () => {
    wrapper = mountView(statsPayload({ kpi: { ...statsPayload().kpi, month_due: 100041059.94, month_received: 1200 } }))
    await flushPromises()
    const values = wrapper.findAll('[data-test="kpi-value"]')
    expect(values[0].text()).toBe('¥100,041,059.94')
    expect(values[0].classes()).toContain('is-long')
    expect(values[1].classes()).not.toContain('is-long')
  })
})

describe('简洁首页开关', () => {
  it('点「简洁首页」打开适老首页', async () => {
    wrapper = mountView()
    await flushPromises()
    await wrapper.find('[data-test="enter-simple"]').trigger('click')
    expect(appMock.setSimpleHome).toHaveBeenCalledWith(true)
  })
})
