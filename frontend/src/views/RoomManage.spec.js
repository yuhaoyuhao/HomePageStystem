import { beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { nuxtUIStubs } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({
  createCourtyard: vi.fn(),
  updateCourtyard: vi.fn(),
  deleteCourtyard: vi.fn(),
  getRoomBoard: vi.fn(),
  createRoom: vi.fn(),
  updateRoom: vi.fn(),
  deleteRoom: vi.fn(),
  setRoomStatus: vi.fn(),
}))
const metaMock = vi.hoisted(() => ({
  courtyards: [{ id: 1, name: '东院', address: '幸福路', water_price: 5, electric_price: 1.5 }],
  limits: { moneyMax: 99999999.99, areaMax: 9999.99, readingMax: 9999999999.99, importMaxMb: 2 },
  ensure: vi.fn(),
  refreshCourtyards: vi.fn(),
}))
const userMock = vi.hoisted(() => ({ isAdmin: true }))
const messages = vi.hoisted(() => ({ success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() }))
const routeHolder = vi.hoisted(() => ({ value: null }))
const routeMock = reactive({ path: '/rooms', params: {}, query: {} })
routeHolder.value = routeMock

vi.mock('../api', () => apiMocks)
vi.mock('../stores/meta', () => ({ useMetaStore: () => metaMock }))
vi.mock('../stores/user', () => ({ useUserStore: () => userMock }))
vi.mock('../services/feedback', () => ({
  notify: messages,
  confirmAction: vi.fn().mockResolvedValue(true),
  promptAction: vi.fn(),
}))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }), useRoute: () => routeHolder.value }))

const { default: RoomManage } = await import('./RoomManage.vue')

const rooms = Array.from({ length: 205 }, (_, index) => ({
  id: index + 1,
  courtyard_id: 1,
  room_no: String(index + 1).padStart(3, '0'),
  rent_price: 1000,
  area: 20,
  facilities: [],
  status: index % 5 === 0 ? 'rented' : 'vacant',
  current_lease: null,
  lease_count: index % 5 === 0 ? 1 : 0,
  // 删除护栏由后端判（rooms._delete_blockers）：有合同、抄表、账单等就不能删
  deletable: index % 5 !== 0,
}))

beforeEach(() => {
  vi.clearAllMocks()
  routeMock.query = {}
  metaMock.ensure.mockResolvedValue()
  apiMocks.getRoomBoard.mockResolvedValue({
    courtyards: [{ ...metaMock.courtyards[0], rooms }],
    total: { vacant: 164, booked: 0, rented: 41, repairing: 0, disabled: 0 },
  })
  if (!HTMLElement.prototype.scrollIntoView) HTMLElement.prototype.scrollIntoView = vi.fn()
})

describe('RoomManage 房态数据完整性', () => {
  it('从侧栏带 courtyard_id 进入时选中对应院落，query 变化后同步切换', async () => {
    metaMock.courtyards = [
      { id: 1, name: '东院', address: '幸福路', water_price: 5, electric_price: 1.5 },
      { id: 2, name: '西院', address: '平安路', water_price: 4, electric_price: 1.2 },
    ]
    routeMock.query = { courtyard_id: '2' }
    const wrapper = mount(RoomManage, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    expect(wrapper.vm.currentCourtyard).toBe(2)
    routeMock.query = { courtyard_id: '1' }
    await flushPromises()
    expect(wrapper.vm.currentCourtyard).toBe(1)
  })

  it('使用完整房态看板计算院落统计，并可分页访问第 200 间之后的房间', async () => {
    const wrapper = mount(RoomManage, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()

    expect(apiMocks.getRoomBoard).toHaveBeenCalledTimes(1)
    expect(wrapper.vm.roomsAll).toHaveLength(205)
    expect(wrapper.vm.roomTotal).toBe(205)
    expect(wrapper.vm.cyStats(1).total).toBe(205)
    expect(wrapper.vm.rooms).toHaveLength(20)

    wrapper.vm.roomPage = 11
    await flushPromises()
    expect(wrapper.vm.rooms).toHaveLength(5)
    expect(wrapper.vm.rooms.at(-1).id).toBe(205)
    expect(wrapper.vm.roomsSummary).toContain('共 205 间')
  })

  it('点行出抽屉：档案与定价来自行数据，房间没单独设电价时写明沿用院落默认', async () => {
    const wrapper = mount(RoomManage, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    expect(wrapper.find('[data-test="room-drawer"]').exists()).toBe(false)

    wrapper.vm.openRoomDrawer(wrapper.vm.rooms[0])
    await flushPromises()
    const drawer = wrapper.find('[role="dialog"]')
    expect(drawer.attributes('aria-label')).toBe('东院 · 001')
    expect(drawer.text()).toContain('20 m²')
    expect(drawer.text()).toContain('¥1.50 / 度')
    expect(drawer.text()).toContain('沿用院落默认')
    expect(drawer.text()).toContain('这间房当前没有合同')
  })

  it('从抽屉里点编辑：抽屉先收起再开编辑弹窗，两个浮层不叠在一起', async () => {
    const wrapper = mount(RoomManage, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    wrapper.vm.openRoomDrawer(wrapper.vm.rooms[0])
    await flushPromises()

    await wrapper.find('[role="dialog"]').findAll('button').find((button) => button.text() === '编辑档案').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="room-drawer"]').exists()).toBe(false)
    expect(wrapper.vm.roomVisible).toBe(true)
    expect(wrapper.vm.roomForm.id).toBe(1)
  })

  it('后端说删不掉的房间不给删除入口（不在前端重推护栏）', async () => {
    const wrapper = mount(RoomManage, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()

    const rented = rooms[0]
    const vacant = rooms[1]
    expect(rented.status).toBe('rented')
    expect(vacant.status).toBe('vacant')
    expect(wrapper.vm.canDelete(rented)).toBe(false)
    expect(wrapper.vm.canDelete(vacant)).toBe(true)
    // 没有合同但有抄表/账单的空置房：后端照样拒删，deletable=false 时入口一起收掉
    expect(wrapper.vm.canDelete({ status: 'vacant', lease_count: 0, deletable: false })).toBe(false)
  })

  it('房间更多操作通过下拉菜单保留状态权限与删除护栏', async () => {
    const wrapper = mount(RoomManage, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()

    const items = wrapper.vm.roomMenuItems(rooms[1])[0]
    expect(items.map((item) => item.label)).toEqual(['标记维修中', '停用', '删除'])
    await items[0].onSelect(new Event('select'))
    expect(apiMocks.setRoomStatus).toHaveBeenCalledWith(rooms[1].id, 'repairing')
    // 改房态不先问「确定吗」，提示上给撤销，撤销改回原来的状态
    const [, options] = messages.success.mock.calls.at(-1)
    await options.undo()
    expect(apiMocks.setRoomStatus).toHaveBeenLastCalledWith(rooms[1].id, 'vacant')
  })

  it('建一排新房：存完接着建下一间，房号顺延、月租沿用', async () => {
    const wrapper = mount(RoomManage, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    wrapper.vm.openRoomDialog()
    wrapper.vm.roomForm.room_no = 'A109'
    wrapper.vm.roomForm.rent_price = 1350
    await wrapper.vm.saveRoom({ next: true })
    expect(apiMocks.createRoom).toHaveBeenCalledWith(expect.objectContaining({ room_no: 'A109', rent_price: 1350 }))
    expect(wrapper.vm.roomForm.room_no).toBe('A110')
    expect(wrapper.vm.roomForm.rent_price).toBe(1350)
    expect(wrapper.vm.roomVisible).toBe(true)
  })

  it('setRoomStatus 被拒时不产生未捕获的 rejection', async () => {
    apiMocks.setRoomStatus.mockRejectedValue(new Error('房间已有在租合同'))
    const wrapper = mount(RoomManage, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()

    await expect(wrapper.vm.onRoomMore('repairing', rooms[1])).resolves.toBeUndefined()
    expect(messages.success).not.toHaveBeenCalled()
  })

  it('金额/面积/读数输入带上后端上限', async () => {
    const wrapper = mount(RoomManage, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()

    wrapper.vm.openRoomDialog()
    await flushPromises()
    wrapper.vm.openCourtyardDialog()
    await flushPromises()

    // 新版 UInputNumber 把 max 作为组件 prop，而不是把它直接渲染成原生 input 属性。
    const maxes = wrapper.findAllComponents({ name: 'InputNumber' }).map((node) => String(node.props('max')))
    expect(maxes).toContain(String(metaMock.limits.moneyMax))
    expect(maxes).toContain(String(metaMock.limits.areaMax))
  })
})

describe('RoomManage 水价退役', () => {
  it('院落与房间不再展示/编辑水价，保存时原样带回旧值避免整表更新把它重置', async () => {
    apiMocks.updateCourtyard.mockResolvedValue({})
    const wrapper = mount(RoomManage, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('/吨')
    expect(wrapper.text()).not.toContain('水价')

    wrapper.vm.openCourtyardDialog(metaMock.courtyards[0])
    await flushPromises()
    expect(wrapper.text()).not.toContain('水价')
    await wrapper.vm.saveCourtyard()
    expect(apiMocks.updateCourtyard).toHaveBeenCalledWith(1, expect.objectContaining({ water_price: 5, electric_price: 1.5 }))
  })
})
