import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nuxtUIStubs, deferred } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({ getRoomBoard: vi.fn() }))
const routerMock = vi.hoisted(() => ({ push: vi.fn() }))
const routeMock = vi.hoisted(() => ({ path: '/board', params: {}, query: {} }))

vi.mock('../api', () => apiMocks)
vi.mock('vue-router', () => ({ useRouter: () => routerMock, useRoute: () => routeMock }))
vi.mock('../components/RoomCollectDialog.vue', () => ({ default: { name: 'RoomCollectDialog', props: ['room', 'modelValue'], template: '<div />' } }))

const board = (suffix = '') => ({
  courtyards: [{
    id: 1,
    name: '槐树院',
    address: '城南路 18 号',
    status_count: { rented: 1, vacant: 1, booked: 0, repairing: 0, disabled: 0 },
    rooms: [
      { id: 1, room_no: `A101${suffix}`, rent_price: 1200, area: 28, status: 'rented', remark: '', current_lease: { id: 9, tenant_name: '陈小兰', tenant_phone: '13800001122', end_date: '2027-07-31', expired: false } },
      { id: 2, room_no: `A102${suffix}`, rent_price: 980, area: 22, status: 'vacant', remark: '', current_lease: null },
    ],
  }],
  total: { rented: 1, vacant: 1, booked: 0, repairing: 0, disabled: 0 },
})

beforeEach(() => {
  vi.clearAllMocks()
  apiMocks.getRoomBoard.mockResolvedValue(board())
})

describe('RoomBoard 房态看板', () => {
  // 原型复刻的 bento 五卡：跑绿不代表它渲染出来了，这里直接断言 DOM 里真有
  it('复刻：顶部五卡 bento 全部渲染，宽度用 2.15fr/1.7fr/1fr… 编码重要性', async () => {
    const wrapper = mount((await import('./RoomBoard.vue')).default, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()

    const bento = wrapper.find('.board-bento')
    expect(bento.exists()).toBe(true)
    expect(bento.find('.b-hero').exists()).toBe(true)   // 可立即签约
    expect(bento.find('.b-mid').exists()).toBe(true)    // 房态分布
    expect(bento.findAll('.b-mini')).toHaveLength(3)     // 可出租 / 入住率 / 本月租金
    // 可出租那张是深色 centerpiece
    expect(bento.find('.b-mini.panel-key').exists()).toBe(true)
    // 数字真的算出来了：1 间空置、入住率 50%（1 在租 / 2 间可租）、月租 2180
    expect(bento.find('.b-mini.panel-key .b-mini-big').text()).toContain('1')
    expect(bento.findAll('.b-mini')[1].text()).toContain('50%')
    expect(bento.findAll('.b-mini')[2].text()).toContain('0.22')
    // 空置房进了大卡，可点去签约
    expect(bento.findAll('.b-hero-row')).toHaveLength(1)
  })

  it('空院落是成功空态，文案不是接口失败提示', async () => {
    apiMocks.getRoomBoard.mockResolvedValue({ courtyards: [], total: {} })
    const wrapper = mount((await import('./RoomBoard.vue')).default, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()

    expect(wrapper.text()).toContain('暂无院落，请先新增院落')
    expect(wrapper.text()).not.toContain('房态数据加载失败')
  })

  it('加载院落房间与状态统计，并保留快捷路由', async () => {
    const wrapper = mount((await import('./RoomBoard.vue')).default, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()

    expect(apiMocks.getRoomBoard).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('槐树院')
    expect(wrapper.text()).toContain('A101')
    expect(wrapper.text()).toContain('陈小兰')

    wrapper.vm.rentThis(wrapper.vm.courtyards[0].rooms[1])
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/leases/create', query: { room_id: 2 } })
    // 收租在看板上直接弹窗，弹窗拿到的是这间房（按房间 id 取单），不再跳去账单列表
    const room = wrapper.vm.courtyards[0].rooms[0]
    const collect = wrapper.findAll('button').find((button) => button.text().includes('收租'))
    await collect.trigger('click')
    expect(wrapper.vm.collectOpen).toBe(true)
    expect(wrapper.vm.collectRoom).toEqual(room)
    expect(routerMock.push).not.toHaveBeenCalledWith(expect.objectContaining({ path: '/bills' }))
  })

  it('带 ?status=vacant 进来时只看空房', async () => {
    routeMock.query = { status: 'vacant' }
    const wrapper = mount((await import('./RoomBoard.vue')).default, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    expect(wrapper.vm.filterStatus).toBe('vacant')
    expect(wrapper.text()).toContain('A102')
    expect(wrapper.text()).not.toContain('陈小兰')
    routeMock.query = {}
  })

  it('选择院落后管理房间保留 courtyard_id 上下文', async () => {
    const wrapper = mount((await import('./RoomBoard.vue')).default, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    wrapper.vm.selectedCourtyard = '1'
    wrapper.vm.goManageRooms()
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/rooms', query: { courtyard_id: '1' } })
  })

  it('状态与关键词筛选在客户端收敛到对应房间', async () => {
    const wrapper = mount((await import('./RoomBoard.vue')).default, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    wrapper.vm.filterStatus = 'vacant'
    expect(wrapper.vm.filteredRooms(wrapper.vm.courtyards[0]).map((room) => room.room_no)).toEqual(['A102'])
    wrapper.vm.filterStatus = ''
    wrapper.vm.keyword = '陈小兰'
    expect(wrapper.vm.filteredRooms(wrapper.vm.courtyards[0]).map((room) => room.room_no)).toEqual(['A101'])
  })

  it('状态数量随所选院落变化，切换状态不会清空其他状态的数量', async () => {
    const payload = board()
    payload.courtyards.push({ id: 2, name: '榆树院', status_count: { rented: 1, repairing: 1 }, rooms: [
      { id: 3, room_no: 'B101', rent_price: 1000, status: 'rented', current_lease: { id: 10, tenant_name: '李小梅', end_date: '2027-07-31' } },
      { id: 4, room_no: 'B102', rent_price: 1000, status: 'repairing', current_lease: null },
    ] })
    payload.total = { rented: 2, vacant: 1, booked: 0, repairing: 1, disabled: 0 }
    apiMocks.getRoomBoard.mockResolvedValue(payload)
    const wrapper = mount((await import('./RoomBoard.vue')).default, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    wrapper.vm.selectedCourtyard = '2'
    await flushPromises()
    expect(wrapper.findAll('.board-status-tabs .filter-count').map(node => node.text())).toEqual(['2', '0', '0', '1', '1', '0'])
    expect(wrapper.findAll('.room-card')).toHaveLength(2)
    await wrapper.get('.board-status-tabs').findAll('button')[4].trigger('click')
    expect(wrapper.findAll('.room-card')).toHaveLength(1)
    expect(wrapper.get('.room-card').text()).toContain('B102')
    expect(wrapper.findAll('.board-status-tabs .filter-count').map(node => node.text())).toEqual(['2', '0', '0', '1', '1', '0'])
    wrapper.unmount()
  })

  it('关键词匹配范围同时决定卡片和状态数量，清空搜索后恢复数量', async () => {
    const wrapper = mount((await import('./RoomBoard.vue')).default, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    wrapper.vm.keyword = '13800001122'
    await flushPromises()
    expect(wrapper.findAll('.room-card')).toHaveLength(1)
    expect(wrapper.findAll('.board-status-tabs .filter-count').map(node => node.text())).toEqual(['1', '0', '0', '1', '0', '0'])
    await wrapper.get('.board-status-tabs').findAll('button')[1].trigger('click')
    expect(wrapper.findAll('.room-card')).toHaveLength(0)
    expect(wrapper.text()).toContain('当前显示 0 间')
    wrapper.vm.keyword = ''
    await flushPromises()
    expect(wrapper.findAll('.room-card')).toHaveLength(1)
    expect(wrapper.findAll('.board-status-tabs .filter-count').map(node => node.text())).toEqual(['2', '1', '0', '1', '0', '0'])
    wrapper.unmount()
  })

  it('重试请求的迟到响应不会覆盖更新后的看板', async () => {
    const first = deferred()
    apiMocks.getRoomBoard.mockReset().mockReturnValueOnce(first.promise).mockResolvedValueOnce(board('-new'))
    const wrapper = mount((await import('./RoomBoard.vue')).default, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    const second = wrapper.vm.load()
    await flushPromises()
    expect(wrapper.vm.courtyards[0].rooms[0].room_no).toBe('A101-new')
    first.resolve(board('-old'))
    await second
    await flushPromises()
    expect(wrapper.vm.courtyards[0].rooms[0].room_no).toBe('A101-new')
  })
})

describe('RoomBoard 状态文案', () => {
  it('非在租房间的状态文案取枚举标签（停用而不是自写的暂停出租），维修中可跳到该房间工单', async () => {
    const { ROOM_STATUS } = await import('../utils/format')
    apiMocks.getRoomBoard.mockResolvedValue({
      courtyards: [{ id: 1, name: '槐树院', status_count: {}, rooms: [
        { id: 3, room_no: 'B1', rent_price: 900, status: 'disabled', remark: '', current_lease: null },
        { id: 4, room_no: 'B2', rent_price: 900, status: 'repairing', remark: '', current_lease: null },
      ] }],
      total: {},
    })
    const wrapper = mount((await import('./RoomBoard.vue')).default, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    const copies = wrapper.findAll('.vacant-copy').map((node) => node.text())
    expect(copies).toEqual([ROOM_STATUS.disabled.label, ROOM_STATUS.repairing.label])
    expect(wrapper.text()).not.toContain('暂停出租')
    await wrapper.findAll('button').find((button) => button.text() === '查看工单').trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/repairs', query: { room_id: 4 } })
  })
})
