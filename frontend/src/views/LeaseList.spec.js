import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { nuxtUIStubs } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({ listLeases: vi.fn(), cancelLease: vi.fn() }))
const feedback = vi.hoisted(() => ({ confirmAction: vi.fn(), notify: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() } }))
const routeHolder = vi.hoisted(() => ({ value: null }))
const routerHolder = vi.hoisted(() => ({ value: null }))
const metaMock = vi.hoisted(() => ({ courtyards: [{ id: 7, name: '南门院' }], ensure: vi.fn() }))

vi.mock('../api', () => apiMocks)
vi.mock('vue-router', () => ({ useRoute: () => routeHolder.value, useRouter: () => routerHolder.value }))
vi.mock('../stores/meta', () => ({ useMetaStore: () => metaMock }))
vi.mock('../services/feedback', () => feedback)

const routeMock = reactive({ query: {} })
const routerMock = { push: vi.fn() }
routeHolder.value = routeMock
routerHolder.value = routerMock

const { default: LeaseList } = await import('./LeaseList.vue')

const lease = (overrides = {}) => ({
  id: 1,
  lease_no: 'HT-1',
  room_no: 'A101',
  courtyard_name: '南门院',
  tenant_name: '张三',
  tenant_phone: '13800000000',
  start_date: '2026-10-01',
  end_date: '2027-09-30',
  rent_price: 1200,
  payment_cycle: 'monthly',
  status: 'active',
  unpaid_amount: 0,
  ...overrides,
})

const mountView = () => mount(LeaseList, {
  global: {
    stubs: { ...nuxtUIStubs(), CheckoutDialog: true, RenewDialog: true },
  },
})

beforeEach(() => {
  vi.clearAllMocks()
  metaMock.ensure.mockResolvedValue()
  apiMocks.listLeases.mockResolvedValue({
    items: [lease()],
    total: 9,
    summary: { reminder_days: 45, status_counts: { '': 9, active: 5, expiring: 2, expired: 1, pending: 1, terminated: 0 } },
  })
  routeMock.query = {}
})

describe('LeaseList 深链筛选与服务端摘要', () => {
  it('请求失败不会冒充成功空列表，重试后才显示空合同文案', async () => {
    apiMocks.listLeases.mockRejectedValueOnce(new Error('offline'))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('合同加载失败，请重试')
    expect(wrapper.text()).not.toContain('暂无合同，先签一份新合同吧')
    apiMocks.listLeases.mockResolvedValue({ items: [], total: 0, summary: {} })
    const retry = wrapper.findAll('button').find(button => button.text() === '重新加载')
    await retry.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('暂无合同，先签一份新合同吧')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })
  it('从工作台进入时把 status、keyword、courtyard_id 带给服务端', async () => {
    routeMock.query = { status: 'expired', keyword: '张三', courtyard_id: '7' }
    mountView()
    await flushPromises()

    expect(apiMocks.listLeases).toHaveBeenCalledWith({
      page: 1,
      page_size: 20,
      status: 'expired',
      keyword: '张三',
      courtyard_id: 7,
    })
  })

  it('路由筛选变化会重新加载且不把当前页数量当作总体摘要', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('5')
    expect(wrapper.text()).toContain('45天内到期')

    routeMock.query = { status: 'expiring', keyword: 'A101' }
    await flushPromises()
    expect(apiMocks.listLeases).toHaveBeenLastCalledWith({ page: 1, page_size: 20, status: 'expiring', keyword: 'A101' })
    expect(wrapper.vm.query.status).toBe('expiring')
  })

  it('显式开启 DataTable 行选择', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('table').attributes('selectable')).toBeDefined()
  })

  it('点行出抽屉而不是跳页：要点留在当前列表上下文里，进合同页由抽屉里的按钮决定', async () => {
    apiMocks.listLeases.mockResolvedValue({ items: [lease({ unpaid_amount: 300 })], total: 1, summary: {} })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.find('[data-test="lease-drawer"]').exists()).toBe(false)

    wrapper.vm.openLeaseDrawer(wrapper.vm.items[0])
    await flushPromises()
    const drawer = wrapper.find('[role="dialog"]')
    expect(drawer.attributes('aria-label')).toBe('合同 HT-1')
    expect(drawer.text()).toContain('张三')
    expect(drawer.text()).toContain('2027-09-30')
    expect(drawer.text()).toContain('¥300.00')
    expect(routerMock.push).not.toHaveBeenCalled()

    await drawer.findAll('button').find((button) => button.text() === '打开合同').trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith('/leases/1')
  })

  it('抽屉内容取自当前列表：列表刷新后这份合同不在了，抽屉跟着关掉，不留旧副本', async () => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.openLeaseDrawer(wrapper.vm.items[0])
    await flushPromises()
    expect(wrapper.find('[data-test="lease-drawer"]').exists()).toBe(true)

    apiMocks.listLeases.mockResolvedValue({ items: [], total: 0, summary: {} })
    await wrapper.vm.load()
    await flushPromises()
    expect(wrapper.find('[data-test="lease-drawer"]').exists()).toBe(false)
  })

  it('待生效合同显示「取消合同」而不是「退租」，确认后调用取消接口并刷新', async () => {
    apiMocks.listLeases.mockResolvedValue({ items: [lease({ id: 3, lease_no: 'HT-3', status: 'pending' })], total: 1, summary: {} })
    apiMocks.cancelLease.mockResolvedValue({ room_status: 'booked', refund: 800, overpaid: 300 })
    const wrapper = mountView()
    await flushPromises()
    const texts = wrapper.findAll('button').map((button) => button.text())
    expect(texts).toContain('取消合同')
    expect(texts).not.toContain('退租')

    feedback.confirmAction.mockResolvedValueOnce(false)
    await wrapper.findAll('button').find((button) => button.text() === '取消合同').trigger('click')
    await flushPromises()
    expect(apiMocks.cancelLease).not.toHaveBeenCalled()

    feedback.confirmAction.mockResolvedValueOnce(true)
    await wrapper.findAll('button').find((button) => button.text() === '取消合同').trigger('click')
    await flushPromises()
    expect(feedback.confirmAction).toHaveBeenLastCalledWith(expect.stringContaining('预收租金'), expect.objectContaining({ title: '取消合同' }))
    expect(apiMocks.cancelLease).toHaveBeenCalledWith(3)
    expect(feedback.notify.success).toHaveBeenCalledWith('合同已取消，房间仍有预订，应退 ¥800.00，其中预收款 ¥300.00，请在退还单登记退款')
    // 时间轴会额外请求一次（带 expiring_within），这里只数分页刷新
    const pageCalls = apiMocks.listLeases.mock.calls.filter(([params]) => !params?.expiring_within)
    expect(pageCalls).toHaveLength(2)
  })

  it('全部 Tab 读 status_counts[\'\']，键缺失时不显示计数', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.findComponent({ name: 'FilterTabs' }).props('items')[0].count).toBe(9)
    apiMocks.listLeases.mockResolvedValue({ items: [], total: 0, summary: { status_counts: { active: 1 } } })
    await wrapper.vm.reload()
    await flushPromises()
    const tabs = wrapper.findComponent({ name: 'FilterTabs' }).props('items')
    expect(tabs[0].count).toBeUndefined()
    expect(wrapper.find('.filter-tabs').text()).not.toMatch(/undefined|NaN/)
  })
})
