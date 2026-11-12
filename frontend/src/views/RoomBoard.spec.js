import { beforeEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { nuxtUIStubs, deferred } from '../test/nuxtUIStubs'

const root = resolve(import.meta.dirname, '../..')

const apiMocks = vi.hoisted(() => ({ getRoomBoard: vi.fn() }))
const routerMock = vi.hoisted(() => ({ push: vi.fn() }))
const routeMock = vi.hoisted(() => ({ path: '/board', params: {}, query: {} }))

vi.mock('../api', () => apiMocks)
vi.mock('vue-router', () => ({ useRouter: () => routerMock, useRoute: () => routeMock }))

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
  // 平面图是这一页的全部：跑绿不代表它渲染出来了，这里直接断言 DOM 里真有
  it('每个院落一张平面图，房间按房态上色，空房方块直接摆着月租', async () => {
    const wrapper = mount((await import('./RoomBoard.vue')).default, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()

    const plans = wrapper.findAll('.plan-card')
    // 只有院落平面图：可出租清单已并进方块里的租金，不再单独占一张卡
    expect(plans).toHaveLength(1)
    expect(wrapper.find('.plan-vacant').exists()).toBe(false)

    expect(wrapper.findAll('.plan-room')).toHaveLength(2)
    // 颜色编码的是状态本身，不只是文案
    expect(wrapper.find('.plan-room.is-rented').text()).toContain('A101')
    expect(wrapper.find('.plan-room.is-vacant').text()).toContain('A102')

    // 概览条把结论数字算出来了：2 间、1 在租、1 空置
    const values = wrapper.findAll('.kpi-value').map((node) => node.text())
    expect(values[0]).toContain('2')
    expect(values[1]).toContain('1')
    expect(values[2]).toContain('1')
    expect(wrapper.text()).toContain('50%')

    // 空置方块上写着这间房的月租——「哪间空」和「空房值多少」在同一个方块里回答
    const vacantRoom = wrapper.find('.plan-room.is-vacant')
    expect(vacantRoom.find('.plan-room-rent').text()).toBe('¥980.00')
    // 在租房不显示月租：那不是它现在要回答的问题
    expect(wrapper.find('.plan-room.is-rented').find('.plan-room-rent').exists()).toBe(false)

    // 点空置方块直接去签约
    await vacantRoom.trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/leases/create', query: { room_id: 2 } })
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
    // 空置方块点开直接进新签合同：空房的下一步就是把它租出去
    await wrapper.findAll('.plan-room')[1].trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/leases/create', query: { room_id: 2 } })
    // 在租方块点开进房间详情：收款在详情页完成（那里有「登记收款」）
    await wrapper.findAll('.plan-room')[0].trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith('/rooms/1')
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
    expect(wrapper.findAll('.plan-room')).toHaveLength(2)
    await wrapper.get('.board-status-tabs').findAll('button')[4].trigger('click')
    expect(wrapper.findAll('.plan-room')).toHaveLength(1)
    expect(wrapper.get('.plan-room').text()).toContain('B102')
    expect(wrapper.findAll('.board-status-tabs .filter-count').map(node => node.text())).toEqual(['2', '0', '0', '1', '1', '0'])
    wrapper.unmount()
  })

  it('关键词匹配范围同时决定卡片和状态数量，清空搜索后恢复数量', async () => {
    const wrapper = mount((await import('./RoomBoard.vue')).default, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    wrapper.vm.keyword = '13800001122'
    await flushPromises()
    expect(wrapper.findAll('.plan-room')).toHaveLength(1)
    expect(wrapper.findAll('.board-status-tabs .filter-count').map(node => node.text())).toEqual(['1', '0', '0', '1', '0', '0'])
    await wrapper.get('.board-status-tabs').findAll('button')[1].trigger('click')
    expect(wrapper.findAll('.plan-room')).toHaveLength(0)
    wrapper.vm.keyword = ''
    await flushPromises()
    expect(wrapper.findAll('.plan-room')).toHaveLength(1)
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
  it('非在租房间的方块副标题取枚举标签（停用而不是自写的暂停出租）', async () => {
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
    const copies = wrapper.findAll('.plan-room-sub').map((node) => node.text())
    expect(copies).toEqual([ROOM_STATUS.disabled.label, ROOM_STATUS.repairing.label])
    expect(wrapper.text()).not.toContain('暂停出租')
    // 方块点开进房间详情，报修单从详情页或报修页进
    await wrapper.findAll('.plan-room')[1].trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith('/rooms/4')
  })
})

describe('RoomBoard 房态色条', () => {
  // 左边那条 3px 的色条就是房态本身。原来它写死 --success，所有房态都是同一条绿条，
  // 空置/预订/维修读起来跟���租一样。这条锁住「每档房态各有自己的色条」。
  it('每档房态的方块都有一条自己的状态色条', async () => {
    const source = readFileSync(resolve(root, 'src/views/RoomBoard.vue'), 'utf8')
    for (const [status, token] of [
      ['rented', '--success'],
      ['vacant', '--text-muted'],
      ['booked', '--info'],
      ['repairing', '--danger'],
    ]) {
      expect(source, `${status} 缺自己的色条`).toMatch(
        new RegExp(`\\.plan-room\\.is-${status}::before\\s*\\{[^}]*background:\\s*var\\(${token}\\)`),
      )
    }
  })

  it('色条不再写死绿色：默认色条与在租色条不同', async () => {
    const source = readFileSync(resolve(root, 'src/views/RoomBoard.vue'), 'utf8')
    const base = source.match(/\.plan-room::before\s*\{[^}]*\}/)[0]
    expect(base).not.toMatch(/background:\s*var\(--success\)/)
  })
})
