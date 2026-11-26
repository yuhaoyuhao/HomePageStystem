import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nuxtUIStubs } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({
  listTenants: vi.fn(),
  getTenant: vi.fn(),
  createTenant: vi.fn(),
  updateTenant: vi.fn(),
  deleteTenant: vi.fn(),
  setBlacklist: vi.fn(),
}))
const userMock = vi.hoisted(() => ({ isAdmin: true }))
const routeMock = vi.hoisted(() => ({ query: {} }))
const feedbackMocks = vi.hoisted(() => ({
  notify: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
  confirmAction: vi.fn(),
  promptAction: vi.fn(),
}))

vi.mock('../api', () => apiMocks)
vi.mock('../stores/user', () => ({ useUserStore: () => userMock }))
vi.mock('../services/feedback', () => feedbackMocks)
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }), useRoute: () => ({ path: '/tenants', params: {}, query: routeMock.query }) }))

const { default: TenantList } = await import('./TenantList.vue')

const tenant = (overrides = {}) => ({
  id: 1,
  name: '刘芳',
  gender: 2,
  phone: '139****7788',
  id_card_masked: '110***********3218',
  id_card_no: null,
  has_id_card: true,
  occupation: '教师',
  source: '老客介绍',
  emergency_contact: '刘先生 13800001122',
  remark: '',
  is_blacklist: false,
  created_at: '2024-03-15T00:00:00',
  current_lease: { id: 9, room_no: 'A103', courtyard_name: '槐树院', status: 'active', start_date: '2026-07-01', end_date: '2027-06-30' },
  ...overrides,
})

beforeEach(() => {
  vi.clearAllMocks()
  userMock.isAdmin = true
  routeMock.query = {}
  apiMocks.listTenants.mockResolvedValue({ items: [tenant()], total: 1 })
  apiMocks.getTenant.mockResolvedValue(tenant({ id_card_no: '110101199001010021' }))
  apiMocks.setBlacklist.mockResolvedValue({})
  apiMocks.deleteTenant.mockResolvedValue({})
  feedbackMocks.confirmAction.mockResolvedValue(true)
  feedbackMocks.promptAction.mockResolvedValue('存在欠租')
})

describe('TenantList 租客档案', () => {
  it('命令面板的租客深链直接打开对应档案', async () => {
    routeMock.query = { tenant_id: '1' }
    const wrapper = mount(TenantList, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    expect(apiMocks.getTenant).toHaveBeenCalledWith(1)
    expect(wrapper.vm.drawerVisible).toBe(true)
    expect(wrapper.vm.selectedTenant.name).toBe('刘芳')
    wrapper.unmount()
  })

  it('列表默认显示脱敏证件号，管理员查看原文走单独接口', async () => {
    const wrapper = mount(TenantList, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()

    expect(apiMocks.listTenants).toHaveBeenCalledWith(expect.objectContaining({ page: 1, page_size: 20 }), { silent: true })
    expect(wrapper.text()).toContain('110***********3218')
    expect(wrapper.text()).not.toContain('110101199001010021')

    // 眼睛：第一次显示才向后端取原文（取的时候记日志）
    await wrapper.vm.toggleIdCard(tenant())
    await flushPromises()
    expect(apiMocks.getTenant).toHaveBeenCalledTimes(1)
    expect(apiMocks.getTenant).toHaveBeenCalledWith(1, true)
    expect(wrapper.vm.revealed[1]).toBe('110101199001010021')
    expect(wrapper.text()).toContain('110101199001010021')

    // 再点是隐藏，回到脱敏值；再点是显示，不再重复取
    await wrapper.vm.toggleIdCard(tenant())
    await flushPromises()
    expect(wrapper.text()).not.toContain('110101199001010021')
    expect(wrapper.text()).toContain('110***********3218')
    await wrapper.vm.toggleIdCard(tenant())
    await flushPromises()
    expect(wrapper.text()).toContain('110101199001010021')
    expect(apiMocks.getTenant).toHaveBeenCalledTimes(1)
  })

  it('眼睛按钮随显示状态换图标和无障碍文字；房管员没有这个按钮', async () => {
    const wrapper = mount(TenantList, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    const eye = () => wrapper.findAll('button').find((b) => b.attributes('aria-label') === '显示身份证号' || b.attributes('aria-label') === '隐藏身份证号')
    expect(eye()?.attributes('aria-label')).toBe('显示身份证号')
    expect(wrapper.text()).not.toContain('查看原文')
    await wrapper.vm.toggleIdCard(tenant())
    await flushPromises()
    expect(eye()?.attributes('aria-label')).toBe('隐藏身份证号')
    expect(eye()?.attributes('aria-pressed')).toBe('true')
    wrapper.unmount()

    userMock.isAdmin = false
    const staff = mount(TenantList, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    expect(staff.findAll('button').some((b) => /身份证号/.test(b.attributes('aria-label') || ''))).toBe(false)
    expect(staff.text()).toContain('110***********3218')
    staff.unmount()
    userMock.isAdmin = true
  })

  it('没有占用合同时，真退租过显示「已退租」，从没入住过显示「未入住」（D-04）', async () => {
    apiMocks.listTenants.mockResolvedValue({ items: [
      tenant({ id: 2, name: '已搬走', current_lease: null, moved_out: true }),
      tenant({ id: 3, name: '新建档', current_lease: null, moved_out: false }),
    ], total: 2 })
    const wrapper = mount(TenantList, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    const rowText = (name) => wrapper.findAll('tr').find((row) => row.text().includes(name))?.text() || ''
    expect(rowText('已搬走')).toContain('已退租')
    expect(rowText('新建档')).toContain('未入住')
    expect(rowText('新建档')).not.toContain('已退租')
  })

  it('状态筛选回到第一页，并只把后端支持的过滤参数发出', async () => {
    const wrapper = mount(TenantList, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    wrapper.vm.query.page = 3
    await wrapper.vm.applyFilter('in_rent')
    expect(wrapper.vm.query.page).toBe(1)
    expect(apiMocks.listTenants).toHaveBeenLastCalledWith(expect.objectContaining({ in_rent: 1, page: 1 }), { silent: true })

    await wrapper.vm.applyFilter('blacklist')
    expect(apiMocks.listTenants).toHaveBeenLastCalledWith(expect.objectContaining({ is_blacklist: 1, page: 1 }), { silent: true })
  })

  it('拉黑需要可取消的原因输入，解除则走确认并不额外写备注', async () => {
    const wrapper = mount(TenantList, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    const row = tenant()

    await wrapper.vm.toggleBlack(row)
    expect(feedbackMocks.promptAction).toHaveBeenCalled()
    expect(apiMocks.setBlacklist).toHaveBeenCalledWith(1, { is_blacklist: true, remark: '存在欠租' })

    // 解除能随时加回去：不先问「确定吗」，提示上给撤销
    await wrapper.vm.toggleBlack(tenant({ is_blacklist: true }))
    expect(feedbackMocks.confirmAction).not.toHaveBeenCalled()
    expect(apiMocks.setBlacklist).toHaveBeenLastCalledWith(1, { is_blacklist: false })
    const [, options] = feedbackMocks.notify.success.mock.calls.at(-1)
    await options.undo()
    expect(apiMocks.setBlacklist).toHaveBeenLastCalledWith(1, { is_blacklist: true })
  })
})

describe('TenantList 卡片视图', () => {
  it('切到卡片后每个人一张卡，点卡直接打开抽屉', async () => {
    const wrapper = mount(TenantList, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()

    await wrapper.findComponent({ name: 'SectionTabs' }).vm.$emit('update:modelValue', 'card')
    await flushPromises()

    const cards = wrapper.findAll('.person')
    expect(cards).toHaveLength(1)
    expect(cards[0].text()).toContain(tenant().name)
    // 卡片和表格走同一个抽屉入口，不另开一套详情
    await cards[0].trigger('click')
    await flushPromises()
    expect(apiMocks.getTenant).toHaveBeenCalled()
    wrapper.unmount()
  })

  it('卡片不在 .desktop-only 里：窄屏表格读不了，卡片才是窄屏该看的样子', async () => {
    const wrapper = mount(TenantList, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    await wrapper.findComponent({ name: 'SectionTabs' }).vm.$emit('update:modelValue', 'card')
    await flushPromises()

    // .desktop-only 在 767px 以下是 display:none，卡片被包进去就等于窄屏一屏空白
    const cards = wrapper.findAll('.person')
    expect(cards).toHaveLength(1)
    expect(cards[0].element.closest('.desktop-only')).toBeNull()
    // 表格仍然受 desktop-only 约束（窄屏表格读不了）
    expect(wrapper.find('.desktop-only').exists()).toBe(true)
    wrapper.unmount()
  })
})
