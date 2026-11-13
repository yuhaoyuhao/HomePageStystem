import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { nuxtUIStubs, slotStub } from '../test/nuxtUIStubs'
import SimpleHome from './SimpleHome.vue'

const api = vi.hoisted(() => ({ getDashboardStats: vi.fn(), getMonthlyTasks: vi.fn() }))
vi.mock('../api', () => api)
vi.mock('../stores/app', () => ({ useAppStore: () => ({ setSimpleHome: vi.fn() }) }))
vi.mock('../stores/meta', () => ({ useMetaStore: () => ({ config: {} }) }))
const row = (overrides = {}) => ({ lease_id: 9, room_id: 2, room_no: '102', courtyard_name: '东院', tenant_name: '李阿姨', missing: ['electric'], locked: false, bill: null, ...overrides })
let wrapper
beforeEach(() => {
  vi.clearAllMocks()
  api.getDashboardStats.mockResolvedValue({ kpi: { expiring_30: 2, repair_open: 1, reminder_days: 15 } })
  api.getMonthlyTasks.mockResolvedValue({ period: '2026-11', rows: [row()] })
})
afterEach(() => wrapper?.unmount())
async function render() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:pathMatch(.*)*', component: { template: '<div />' } }] })
  await router.push('/dashboard')
  wrapper = mount(SimpleHome, { global: { plugins: [router], stubs: { ...nuxtUIStubs(), PageHeader: slotStub('PageHeader'), IntegrityAlert: true } } })
  await flushPromises()
  return router
}

describe('简洁首页待办', () => {
  it('显示抄表、出账、到期和报修，房间入口能定位到具体合同', async () => {
    const router = await render()
    expect(wrapper.find('[data-test="task-meter"]').text()).toContain('1 户还没录完水电')
    expect(wrapper.find('[data-test="task-bill"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="task-expiring"]').text()).toContain('15 天内到期')
    expect(wrapper.find('[data-test="task-repair"]').text()).toContain('1 项报修')
    await wrapper.find('[data-test="task-meter"] .task-rooms a').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/meters')
    expect(router.currentRoute.value.query).toEqual({ period: '2026-11', lease_id: '9' })
  })

  it('刷新后已处理的待办消失，已收齐但缺水电的锁定户不再提示去录', async () => {
    await render()
    api.getDashboardStats.mockResolvedValue({ kpi: {} })
    api.getMonthlyTasks.mockResolvedValue({ period: '2026-11', rows: [row({ locked: true, bill: { remaining: 0 } })] })
    await wrapper.find('[data-test="refresh-tasks"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="task-meter"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="tasks-empty"]').exists()).toBe(true)
  })

  it('未逾期但没收齐的房租也列待办，押金退款与多缴分开显示', async () => {
    api.getDashboardStats.mockResolvedValue({ kpi: { overdue_count: 0, deposit_refund_pending: 800, deposit_overpaid_pending: 20 } })
    api.getMonthlyTasks.mockResolvedValue({ period: '2026-11', rows: [row({ missing: [], bill: { remaining: 100 } })] })
    await render()
    expect(wrapper.find('[data-test="task-rent"]').text()).toContain('还差 ¥100.00')
    expect(wrapper.find('[data-test="task-overdue"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="task-refund"]').text()).toContain('押金 ¥800.00，多缴 ¥20.00')
  })

  it('初次加载失败可重试，不显示虚假的零待办', async () => {
    api.getMonthlyTasks.mockRejectedValueOnce(new Error('网络断开'))
    await render()
    expect(wrapper.find('[data-test="tasks-empty"]').exists()).toBe(false)
    const retry = wrapper.findAll('button').find((button) => button.text() === '重新加载')
    await retry.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="task-meter"]').exists()).toBe(true)
  })

  it('刷新失败标记旧数据，重试成功后清除提示', async () => {
    await render()
    api.getDashboardStats.mockRejectedValueOnce(new Error('网络断开'))
    await wrapper.find('[data-test="refresh-tasks"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').text()).toContain('保留上次数据')
    expect(wrapper.find('[data-test="task-meter"]').exists()).toBe(true)
    await wrapper.find('[data-test="refresh-tasks"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })
})
