import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'
import { nuxtUIStubs } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({
  listRepairs: vi.fn(),
  createRepair: vi.fn(),
  updateRepair: vi.fn(),
  deleteRepair: vi.fn(),
  listRooms: vi.fn(),
}))
const metaMock = vi.hoisted(() => ({
  courtyards: [{ id: 1, name: '东院' }],
  limits: { moneyMax: 99999999.99, areaMax: 9999.99, readingMax: 9999999999.99, importMaxMb: 2 },
  ensure: vi.fn(),
}))
const userMock = vi.hoisted(() => ({ isAdmin: true }))
const messages = vi.hoisted(() => ({ success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() }))
const confirmAction = vi.hoisted(() => vi.fn())

const routeHolder = vi.hoisted(() => ({ value: null }))
vi.mock('../api', () => apiMocks)
vi.mock('vue-router', () => ({ useRoute: () => routeHolder.value }))
vi.mock('../stores/meta', () => ({ useMetaStore: () => metaMock }))
vi.mock('../stores/user', () => ({ useUserStore: () => userMock }))
vi.mock('../services/feedback', () => ({ notify: messages, confirmAction }))

const { default: RepairList } = await import('./RepairList.vue')

const room = (id) => ({
  id,
  courtyard_id: 1,
  courtyard_name: '东院',
  room_no: String(id).padStart(3, '0'),
  current_lease: null,
})

beforeEach(() => {
  vi.clearAllMocks()
  routeHolder.value = reactive({ query: {} })
  metaMock.ensure.mockResolvedValue()
  apiMocks.listRepairs.mockResolvedValue({ items: [], total: 0, summary: { status_counts: {} } })
  apiMocks.listRooms.mockImplementation(({ page = 1, keyword = '' } = {}) => {
    if (keyword) return Promise.resolve({ items: [room(205)], total: 1 })
    const start = (page - 1) * 50 + 1
    const count = page === 5 ? 5 : 50
    return Promise.resolve({ items: Array.from({ length: count }, (_, index) => room(start + index)), total: 205 })
  })
})

afterEach(() => {
  vi.useRealTimers()
})

const order = (overrides = {}) => ({
  id: 1,
  order_no: 'BX-0001',
  courtyard_name: '东院',
  room_no: '001',
  title: '水龙头漏水',
  category_label: '水暖',
  reporter: '',
  status: 'pending',
  cost: 0,
  cost_bearer: 'landlord',
  lease_id: 7,
  bill_id: null,
  ...overrides,
})

const mountList = async () => {
  const wrapper = mount(RepairList, { global: { stubs: nuxtUIStubs() } })
  await flushPromises()
  return wrapper
}

describe('RepairList 处理抽屉', () => {
  it('报修时无在租合同的工单不说会生成账单', async () => {
    const wrapper = await mountList()
    wrapper.vm.openHandle(order({ lease_id: null }))
    await flushPromises()

    Object.assign(wrapper.vm.handleForm, { status: 'done', cost_bearer: 'tenant', cost: 200 })
    await nextTick()
    expect(wrapper.vm.willBill).toBe(false)
    expect(wrapper.vm.billBlocked).toBe(true)
    expect(wrapper.text()).toContain('无在租合同，无法向租客收费')
    expect(wrapper.text()).not.toContain('维修费账单')
  })

  it('有在租合同时承诺账单金额', async () => {
    const wrapper = await mountList()
    wrapper.vm.openHandle(order({ lease_id: 7 }))
    await flushPromises()

    Object.assign(wrapper.vm.handleForm, { status: 'done', cost_bearer: 'tenant', cost: 200 })
    await nextTick()
    expect(wrapper.vm.willBill).toBe(true)
    expect(wrapper.vm.billBlocked).toBe(false)
  })

  it('已开票的工单锁定费用与承担方', async () => {
    const wrapper = await mountList()
    wrapper.vm.openHandle(order({ status: 'done', cost: 200, cost_bearer: 'tenant', bill_id: 9 }))
    await flushPromises()

    const cost = wrapper.findAllComponents({ name: 'InputNumber' }).find((node) => String(node.props('max')) === '99999999.99')
    expect(cost).toBeTruthy()
    expect(cost.props('disabled')).toBe(true)
    const bearer = wrapper.find('input[type="radio"][value="tenant"]')
    expect(bearer.exists()).toBe(true)
    expect(bearer.element.disabled).toBe(true)
    expect(wrapper.text()).toContain('账单已生成，金额不可改')
  })

  it('已结束工单保留原状态（不默认改成处理中），并禁用不可达的状态', async () => {
    const wrapper = await mountList()
    wrapper.vm.openHandle(order({ status: 'done' }))
    await flushPromises()

    expect(wrapper.vm.handleForm.status).toBe('done')
    expect(wrapper.vm.reopening).toBe(false)
    // 状态单选在整个抽屉里 value 唯一（分类单选用的是 water_electric 之类的 key）
    const byValue = (value) => wrapper.find(`input[type="radio"][value="${value}"]`)
    expect(byValue('done').element.disabled).toBe(true)
    expect(byValue('cancelled').element.disabled).toBe(true)
    expect(byValue('processing').element.disabled).toBe(false)
  })

  it('已结束工单不选重开就保存：不发请求，也不会悄悄重开', async () => {
    const wrapper = await mountList()
    wrapper.vm.openHandle(order({ status: 'cancelled' }))
    await flushPromises()
    const save = wrapper.findAll('button').find((button) => button.text() === '保存')
    expect(save.element.disabled).toBe(true)
    await wrapper.vm.submitHandle()
    expect(apiMocks.updateRepair).not.toHaveBeenCalled()
    expect(confirmAction).not.toHaveBeenCalled()
  })

  it('明确选择重开时二次确认，确认后才提交 status', async () => {
    apiMocks.updateRepair.mockResolvedValue({})
    const wrapper = await mountList()
    wrapper.vm.openHandle(order({ status: 'done', result: '已修好' }))
    await flushPromises()
    wrapper.vm.handleForm.status = 'processing'
    await nextTick()
    expect(wrapper.vm.reopening).toBe(true)
    expect(wrapper.text()).toContain('重新打开为「处理中」')

    confirmAction.mockResolvedValueOnce(false)
    await wrapper.vm.submitHandle()
    expect(apiMocks.updateRepair).not.toHaveBeenCalled()

    confirmAction.mockResolvedValueOnce(true)
    await wrapper.vm.submitHandle()
    await flushPromises()
    expect(confirmAction).toHaveBeenLastCalledWith(expect.stringContaining('BX-0001'), expect.objectContaining({ title: '重新打开工单' }))
    expect(apiMocks.updateRepair).toHaveBeenCalledWith(1, expect.objectContaining({ status: 'processing' }))
  })

  it('处理中的工单只改处理人时不提交 status', async () => {
    apiMocks.updateRepair.mockResolvedValue({})
    const wrapper = await mountList()
    wrapper.vm.openHandle(order({ status: 'processing' }))
    await flushPromises()
    wrapper.vm.handleForm.handler_name = '王师傅'
    await wrapper.vm.submitHandle()
    await flushPromises()
    const payload = apiMocks.updateRepair.mock.calls[0][1]
    expect(payload.status).toBeUndefined()
    expect(payload.handler_name).toBe('王师傅')
  })

  it('清空维修费按 0 提交', async () => {
    apiMocks.updateRepair.mockResolvedValue({})
    const wrapper = await mountList()
    wrapper.vm.openHandle(order({ status: 'processing', cost: 200 }))
    await flushPromises()
    wrapper.vm.handleForm.cost = null

    await wrapper.vm.submitHandle()
    await flushPromises()
    expect(apiMocks.updateRepair).toHaveBeenCalledWith(1, expect.objectContaining({ cost: 0 }))
  })

  it('移动端工单保留管理员删除入口且不会触发处理抽屉', async () => {
    apiMocks.listRepairs.mockResolvedValue({ items: [order()], total: 1, summary: { status_counts: { pending: 1 } } })
    confirmAction.mockResolvedValue(true)
    apiMocks.deleteRepair.mockResolvedValue({})
    const wrapper = await mountList()

    const deleteButton = wrapper.find('.mobile-only.stack-cards button[aria-label="删除报修工单"]')
    expect(deleteButton.exists()).toBe(true)
    await deleteButton.trigger('click')
    await flushPromises()

    expect(apiMocks.deleteRepair).toHaveBeenCalledWith(1)
    expect(wrapper.vm.handleVisible).toBe(false)
  })
})

describe('RepairList 房间选择器', () => {
  it('支持加载更多直到第 200 间之后，并支持远程搜索', async () => {
    const wrapper = mount(RepairList, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()

    await wrapper.vm.openCreate()
    expect(wrapper.vm.rooms).toHaveLength(50)
    for (let i = 0; i < 4; i += 1) {
      await wrapper.vm.loadMoreRooms()
      await flushPromises()
    }
    expect(wrapper.vm.rooms).toHaveLength(205)
    expect(wrapper.vm.rooms.at(-1).id).toBe(205)
    expect(apiMocks.listRooms).toHaveBeenCalledWith({ page: 5, page_size: 50, keyword: '' })

    vi.useFakeTimers()
    wrapper.vm.searchRooms('205')
    vi.advanceTimersByTime(250)
    await flushPromises()
    expect(apiMocks.listRooms).toHaveBeenLastCalledWith({ page: 1, page_size: 50, keyword: '205' })
    expect(wrapper.vm.rooms).toEqual([room(205)])
  })
})

describe('RepairList 跳转筛选', () => {
  it('从 route.query 初始化 status/keyword/room_id，并显示可清除的房间筛选', async () => {
    routeHolder.value = reactive({ query: { status: 'open', keyword: 'BX-9', room_id: '12' } })
    apiMocks.listRepairs.mockResolvedValue({ items: [order({ room_id: 12, room_no: 'A12' })], total: 1, summary: { status_counts: { pending: 1 }, open_count: 1 } })
    const wrapper = await mountList()
    expect(apiMocks.listRepairs).toHaveBeenCalledWith({ page: 1, page_size: 20, status: 'open', keyword: 'BX-9', room_id: 12 })
    expect(wrapper.find('.active-filter').text()).toContain('A12')
    expect(wrapper.vm.query.status).toBe('open')

    await wrapper.findAll('button').find((button) => button.text() === '清除房间筛选').trigger('click')
    await flushPromises()
    expect(apiMocks.listRepairs).toHaveBeenLastCalledWith({ page: 1, page_size: 20, status: 'open', keyword: 'BX-9' })
    expect(wrapper.find('.active-filter').exists()).toBe(false)
  })

  it('同页内 query 变化（如从命令面板再跳一次）会重新查询', async () => {
    const wrapper = await mountList()
    routeHolder.value.query = { room_id: '5' }
    await flushPromises()
    expect(wrapper.vm.query.room_id).toBe(5)
    expect(apiMocks.listRepairs).toHaveBeenLastCalledWith(expect.objectContaining({ room_id: 5 }))
  })
})

describe('RepairList 看板视图', () => {
  it('切到看板时三列各请求一次，计数取接口 total 而不是当前页条数', async () => {
    apiMocks.listRepairs.mockResolvedValue({ items: [], total: 7, summary: { status_counts: {} } })
    const wrapper = await mountList()
    apiMocks.listRepairs.mockClear()

    const switches = wrapper.findAll('.view-switch button')
    expect(switches).toHaveLength(2)
    await switches[1].trigger('click')
    await flushPromises()

    // 三列分开取数：后端只给合并后的 open_count，看板要的是每列自己的计数
    expect(apiMocks.listRepairs).toHaveBeenCalledTimes(3)
    expect(apiMocks.listRepairs.mock.calls.map((call) => call[0].status).sort()).toEqual(['done', 'pending', 'processing'])
    expect(wrapper.vm.viewMode).toBe('board')
    expect(wrapper.findAll('.kanban-col')).toHaveLength(3)
    expect(wrapper.findAll('.kcount')[0].text()).toBe('7')
    wrapper.unmount()
  })

  it('看板不在 .desktop-only 里：窄屏点「看板」不能一屏空白', async () => {
    apiMocks.listRepairs.mockResolvedValue({ items: [], total: 0, summary: { status_counts: {} } })
    const wrapper = await mountList()
    const switches = wrapper.findAll('.view-switch button')
    await switches[1].trigger('click')
    await flushPromises()

    // .desktop-only 在 767px 以下是 display:none，看板被包进去等于窄屏点「看板」什么都没有。
    // 看板自己有 1023px 单列规则（.kanban），本来就该在窄屏折成一列。
    const board = wrapper.find('.kanban')
    expect(board.exists()).toBe(true)
    expect(board.element.closest('.desktop-only')).toBeNull()
    wrapper.unmount()
  })
})
