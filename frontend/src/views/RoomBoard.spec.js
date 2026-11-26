import { beforeEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { defineComponent, h, reactive } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { nuxtUIStubs, deferred } from '../test/nuxtUIStubs'

const root = resolve(import.meta.dirname, '../..')

const apiMocks = vi.hoisted(() => ({ getRoomBoard: vi.fn() }))
const routerMock = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn(() => Promise.resolve()) }))
const routeMock = vi.hoisted(() => ({ path: '/board', params: {}, query: {} }))

vi.mock('../api', () => apiMocks)
vi.mock('vue-router', () => ({ useRouter: () => routerMock, useRoute: () => routeMock }))
vi.mock('../stores/meta', () => ({ useMetaStore: () => ({ config: { reminder_days: { value: 30 } } }) }))

const board = (suffix = '', layout = null) => ({
  courtyards: [{
    id: 1,
    name: '槐树院',
    address: '城南路 18 号',
    remark: '临街 · 独立卫浴',
    layout,
    status_count: { rented: 1, vacant: 1, booked: 0, repairing: 0, disabled: 0 },
    rooms: [
      { id: 1, courtyard_id: 1, room_no: `A101${suffix}`, rent_price: 1200, area: 28, status: 'rented', remark: '',
        current_lease: { id: 9, tenant_name: '陈小兰', tenant_phone: '13800001122', start_date: '2026-08-01', end_date: '2027-07-31', rent_price: 1200, deposit: 2400, expired: false },
        board: { arrears: 1200, arrears_overdue: 1, arrears_max_days: 18, arrears_bill_ids: [31, 32], vacant_days: null, open_repair: null } },
      { id: 2, courtyard_id: 1, room_no: `A102${suffix}`, rent_price: 980, area: 22, status: 'vacant', remark: '', current_lease: null,
        board: { arrears: 0, arrears_overdue: 0, arrears_max_days: 0, vacant_days: 46, open_repair: null } },
    ],
  }],
  total: { rented: 1, vacant: 1, booked: 0, repairing: 0, disabled: 0 },
})

// 真的收款弹窗要读 pinia 里的「是否简洁模式」，这里只看看板把哪张单交给它
const PaymentDrawerStub = defineComponent({
  name: 'PaymentDrawer',
  props: { billId: { type: Number, default: null }, nextBillId: { type: Number, default: null }, modelValue: Boolean },
  emits: ['update:modelValue', 'success', 'next'],
  setup: (props) => () => h('div', { 'data-test': 'payment-drawer', 'data-bill': props.billId, 'data-next': props.nextBillId, 'data-open': String(props.modelValue) }),
})
const mountBoard = async () => {
  const wrapper = mount((await import('./RoomBoard.vue')).default, { global: { stubs: { ...nuxtUIStubs(), PaymentDrawer: PaymentDrawerStub } } })
  await flushPromises()
  return wrapper
}
const mountGrid = async () => {
  const wrapper = await mountBoard()
  wrapper.vm.view = 'grid'
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  routeMock.query = reactive({})
  apiMocks.getRoomBoard.mockResolvedValue(board())
})

describe('RoomBoard 平面视图', () => {
  it('按后端布局拼 grid-template-areas：房间落在自己的格子里，中间是天井', async () => {
    apiMocks.getRoomBoard.mockResolvedValue(board('', [[1, 2], ['yard', 'yard']]))
    const wrapper = await mountBoard()

    const floor = wrapper.get('[data-test="floor"]')
    expect(floor.attributes('style')).toContain('grid-template-areas: "r1 r2" "yard yard"')
    const rooms = wrapper.findAll('.floor-room')
    expect(rooms).toHaveLength(2)
    expect(rooms[0].attributes('style')).toContain('grid-area: r1')
    expect(wrapper.find('.floor-yard').text()).toContain('天井')
    expect(wrapper.find('[data-test="floor-hint"]').exists()).toBe(false)

    // 方块上：在租房写租客、到期日、月租和欠费；空置房写空了几天和「立即出租」
    const rented = wrapper.get('.floor-room.is-rented')
    expect(rented.text()).toContain('陈小兰')
    expect(rented.text()).toContain('2027-07-31 到期')
    expect(rented.text()).toContain('¥1,200')
    expect(rented.get('.floor-room-owed').text()).toBe('欠 1,200')
    const vacant = wrapper.get('.floor-room.is-vacant')
    expect(vacant.text()).toContain('空置 46 天')
    expect(vacant.text()).toContain('立即出租')
  })

  it('布局里找不到的房间当空地，没摆进去的房间列在平面图下面', async () => {
    apiMocks.getRoomBoard.mockResolvedValue(board('', [[1, 99], ['yard', 'yard']]))
    const wrapper = await mountBoard()
    expect(wrapper.get('[data-test="floor"]').attributes('style')).toContain('"r1 ." "yard yard"')
    expect(wrapper.vm.floor.loose.map((room) => room.id)).toEqual([2])
    expect(wrapper.text()).toContain('还没摆进平面的房间')
  })

  it('院落没摆布局时按房号排，并给出去摆布局的入口', async () => {
    const wrapper = await mountBoard()
    expect(wrapper.find('.floor-yard').exists()).toBe(false)
    expect(wrapper.findAll('.floor-room')).toHaveLength(2)
    expect(wrapper.get('[data-test="floor-hint"]').text()).toContain('还没摆平面布局')
    await wrapper.get('[data-test="floor-hint"] button').trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/rooms', query: { courtyard_id: '1', layout: '1' } })
  })

  it('数据条与本月概览：可租、在租、空置、入住率、本月未收', async () => {
    const wrapper = await mountBoard()
    const values = wrapper.findAll('.stat-value').map((node) => node.text())
    expect(values).toEqual(['2', '1', '1', '0', '50%', '¥1,200'])
    expect(wrapper.text()).toContain('本月未收 · 1 户')

    const inspector = wrapper.get('[data-test="floor-inspector"]')
    expect(inspector.text()).toContain('1 间在租')
    expect(inspector.text()).toContain('¥1,200 还没收齐')
    expect(inspector.text()).toContain('1 户 · 1 笔已逾期，最长 18 天')
    expect(inspector.text()).toContain('A102 空置 46 天')
  })

  it('点房间，检视器换成这间房的详情和下一步操作', async () => {
    const wrapper = await mountBoard()
    await wrapper.get('.floor-room.is-rented').trigger('click')
    const inspector = wrapper.get('[data-test="floor-inspector"]')
    expect(inspector.text()).toContain('A101')
    expect(inspector.text()).toContain('13800001122')
    expect(inspector.text()).toContain('¥2,400')
    expect(inspector.text()).toContain('欠 ¥1,200')
    expect(wrapper.vm.detailActions.map((a) => a.label)).toEqual(['收款（2 笔）', '抄表', '报修', '房间详情', '退租结算'])
    // 抄表直接定位到这间房；报修带房号直接开登记；退租结算进去直接打开结算
    expect(wrapper.vm.detailActions[1].to).toEqual({ path: '/meters', query: { courtyard_id: 1, room_id: 1 } })
    expect(wrapper.vm.detailActions[2].to).toEqual({ path: '/repairs', query: { room_id: 1, room_no: 'A101', create: '1' } })
    expect(wrapper.vm.detailActions[4].to).toEqual({ path: '/leases/9', query: { action: 'checkout' } })
    // 再点一次同一间，回到本月概览
    await wrapper.get('.floor-room.is-rented').trigger('click')
    expect(wrapper.vm.selectedRoomId).toBe(null)

    // 空房方块写着「立即出租 →」：点了直接进新签合同，不只是选中
    await wrapper.get('.floor-room.is-vacant').trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/leases/create', query: { room_id: 2 } })
  })

  it('欠费热力只给在租房上色，深浅按欠费占最多那间的比例', async () => {
    const wrapper = await mountBoard()
    await wrapper.get('.floor-heat').trigger('click')
    expect(wrapper.get('.floor-wrap').classes()).toContain('is-heat')
    expect(wrapper.get('.floor-room.is-rented').attributes('style')).toContain('--heat: 45%')
    expect(wrapper.get('.floor-room.is-vacant').attributes('style')).toContain('--heat: 0%')
  })

  it('看空置房：切到网格并只看空置', async () => {
    const wrapper = await mountBoard()
    wrapper.findAll('button').find((b) => b.text() === '看空置房').trigger('click')
    await flushPromises()
    expect(wrapper.vm.view).toBe('grid')
    expect(wrapper.vm.filterStatus).toBe('vacant')
    expect(wrapper.findAll('.plan-room')).toHaveLength(1)
  })

  it('当天空出的房写「今天起空置」，不写「空置 0 天」', async () => {
    const payload = board()
    payload.courtyards[0].rooms[1].board.vacant_days = 0
    apiMocks.getRoomBoard.mockResolvedValue(payload)
    const wrapper = await mountBoard()
    expect(wrapper.get('.floor-room.is-vacant').text()).toContain('今天起空置')
    expect(wrapper.text()).not.toContain('空置 0 天')
  })

  it('院落与视图切换都是胶囊形态，和工具条按钮排在一行', async () => {
    const wrapper = await mountBoard()
    const pills = wrapper.findAll('.section-tabs.is-pill')
    expect(pills).toHaveLength(2)
    expect(pills[1].text()).toContain('平面')
    await pills[1].findAll('button')[1].trigger('click')
    expect(wrapper.vm.view).toBe('grid')
  })

  it('窄屏点房间：详情走抽屉，右侧面板留着本月概览', async () => {
    const wrapper = await mountBoard()
    wrapper.vm.isNarrow = true
    await wrapper.get('.floor-room.is-rented').trigger('click')
    expect(wrapper.vm.drawerOpen).toBe(true)
    expect(wrapper.get('[data-test="floor-inspector"]').text()).toContain('本月概览')
    wrapper.vm.drawerOpen = false
    expect(wrapper.vm.selectedRoomId).toBe(null)
  })

  it('手机宽度默认给网格视图', async () => {
    const original = window.matchMedia
    window.matchMedia = (query) => ({ matches: query.includes('767'), addEventListener() {}, removeEventListener() {} })
    try {
      const wrapper = await mountBoard()
      expect(wrapper.vm.view).toBe('grid')
    } finally {
      window.matchMedia = original
    }
  })

  it('纹理用 SVG 图案，不用渐变（全站不用渐变）', () => {
    const source = readFileSync(resolve(root, 'src/views/RoomBoard.vue'), 'utf8')
    expect(source).not.toMatch(/linear-gradient|radial-gradient/)
    expect(source).toMatch(/<pattern id="floor-hatch"/)
  })
})

describe('RoomBoard 网格视图', () => {
  it('每个院落一张卡，房间按房态上色，空房方块直接摆着月租', async () => {
    const wrapper = await mountGrid()

    expect(wrapper.findAll('.plan-card')).toHaveLength(1)
    expect(wrapper.findAll('.plan-room')).toHaveLength(2)
    expect(wrapper.find('.plan-room.is-rented').text()).toContain('A101')
    expect(wrapper.find('.plan-room.is-vacant').text()).toContain('A102')

    const vacantRoom = wrapper.find('.plan-room.is-vacant')
    expect(vacantRoom.find('.plan-room-rent').text()).toBe('¥980.00')
    expect(wrapper.find('.plan-room.is-rented').find('.plan-room-rent').exists()).toBe(false)

    await vacantRoom.trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/leases/create', query: { room_id: 2 } })
  })

  it('空院落是成功空态，文案不是接口失败提示', async () => {
    apiMocks.getRoomBoard.mockResolvedValue({ courtyards: [], total: {} })
    const wrapper = await mountBoard()
    expect(wrapper.text()).toContain('暂无院落，请先新增院落')
    expect(wrapper.text()).not.toContain('房态数据加载失败')
  })

  it('加载院落房间与状态统计，并保留快捷路由', async () => {
    const wrapper = await mountGrid()

    expect(apiMocks.getRoomBoard).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('槐树院')
    expect(wrapper.text()).toContain('陈小兰')

    wrapper.vm.rentThis(wrapper.vm.courtyards[0].rooms[1])
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/leases/create', query: { room_id: 2 } })
    await wrapper.findAll('.plan-room')[1].trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/leases/create', query: { room_id: 2 } })
    // 在租房不跳页：和平面视图一样从右侧出抽屉
    await wrapper.findAll('.plan-room')[0].trigger('click')
    expect(routerMock.push).not.toHaveBeenCalledWith('/rooms/1')
    expect(wrapper.vm.drawerOpen).toBe(true)
    expect(wrapper.vm.selectedRoomId).toBe(1)
  })

  it('带 ?status=vacant 进来时直接给网格，只看空房', async () => {
    routeMock.query = { status: 'vacant' }
    const wrapper = await mountBoard()
    expect(wrapper.vm.view).toBe('grid')
    expect(wrapper.vm.filterStatus).toBe('vacant')
    expect(wrapper.findAll('.plan-room')).toHaveLength(1)
    expect(wrapper.find('.board-plans').text()).not.toContain('陈小兰')
  })

  it('选择院落后管理房间保留 courtyard_id 上下文', async () => {
    const wrapper = await mountGrid()
    wrapper.vm.selectedCourtyard = '1'
    wrapper.vm.goManageRooms()
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/rooms', query: { courtyard_id: '1' } })
  })

  it('状态与关键词筛选在客户端收敛到对应房间', async () => {
    const wrapper = await mountGrid()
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
    apiMocks.getRoomBoard.mockResolvedValue(payload)
    const wrapper = await mountGrid()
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
    const wrapper = await mountGrid()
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
    const wrapper = await mountBoard()
    const second = wrapper.vm.load()
    await flushPromises()
    expect(wrapper.vm.courtyards[0].rooms[0].room_no).toBe('A101-new')
    first.resolve(board('-old'))
    await second
    await flushPromises()
    expect(wrapper.vm.courtyards[0].rooms[0].room_no).toBe('A101-new')
  })

  it('非在租房间的方块副标题取枚举标签（停用而不是自写的暂停出租）', async () => {
    const { ROOM_STATUS } = await import('../utils/format')
    apiMocks.getRoomBoard.mockResolvedValue({
      courtyards: [{ id: 1, name: '槐树院', status_count: {}, rooms: [
        { id: 3, room_no: 'B1', rent_price: 900, status: 'disabled', remark: '', current_lease: null },
        { id: 4, room_no: 'B2', rent_price: 900, status: 'repairing', remark: '', current_lease: null },
      ] }],
      total: {},
    })
    const wrapper = await mountGrid()
    const copies = wrapper.findAll('.plan-room-sub').map((node) => node.text())
    expect(copies).toEqual([ROOM_STATUS.disabled.label, ROOM_STATUS.repairing.label])
    expect(wrapper.text()).not.toContain('暂停出租')
    await wrapper.findAll('.plan-room')[1].trigger('click')
    expect(wrapper.vm.selectedRoomId).toBe(4)
    expect(wrapper.vm.detailActions.map((a) => a.label)).toEqual(['查看工单', '房间详情'])
  })
})

describe('RoomBoard 就地收租', () => {
  it('有欠款才给收租，点了在看板上打开最早那张单，收据上接着收下一张', async () => {
    const wrapper = await mountBoard()
    await wrapper.get('.floor-room.is-rented').trigger('click')
    const collect = wrapper.vm.detailActions[0]
    expect(collect.to).toBeUndefined()
    collect.run()
    await flushPromises()
    const drawer = wrapper.get('[data-test="payment-drawer"]')
    expect(drawer.attributes('data-bill')).toBe('31')
    expect(drawer.attributes('data-next')).toBe('32')
    expect(drawer.attributes('data-open')).toBe('true')
    expect(routerMock.push).not.toHaveBeenCalled()

    // 收完款弹窗自己关掉（收据弹窗接着出来）：「下一笔」不能跟着没了
    wrapper.getComponent(PaymentDrawerStub).vm.$emit('update:modelValue', false)
    await flushPromises()
    expect(wrapper.get('[data-test="payment-drawer"]').attributes('data-open')).toBe('false')
    expect(wrapper.get('[data-test="payment-drawer"]').attributes('data-next')).toBe('32')

    wrapper.getComponent(PaymentDrawerStub).vm.$emit('next', 32)
    await flushPromises()
    expect(wrapper.get('[data-test="payment-drawer"]').attributes('data-bill')).toBe('32')
    expect(wrapper.get('[data-test="payment-drawer"]').attributes('data-next')).toBe(undefined)

    // 收完刷新看板
    wrapper.getComponent(PaymentDrawerStub).vm.$emit('success')
    await flushPromises()
    expect(apiMocks.getRoomBoard).toHaveBeenCalledTimes(2)
  })

  it('钱收齐了不出现收租按钮', async () => {
    const data = board()
    data.courtyards[0].rooms[0].board = { arrears: 0, arrears_overdue: 0, arrears_max_days: 0, arrears_bill_ids: [], vacant_days: null, open_repair: null }
    apiMocks.getRoomBoard.mockResolvedValue(data)
    const wrapper = await mountBoard()
    await wrapper.get('.floor-room.is-rented').trigger('click')
    expect(wrapper.vm.detailActions.map((a) => a.label)).toEqual(['抄表', '报修', '房间详情', '退租结算'])
  })
})

describe('RoomBoard 房态色条', () => {
  // 左边那条 3px 的色条就是房态本身，两种视图各一套类名，颜色同一套（与 ROOM_STATUS 一致）
  it('每档房态的方块都有一条自己的状态色条', async () => {
    const source = readFileSync(resolve(root, 'src/views/RoomBoard.vue'), 'utf8')
    for (const [status, token] of [
      ['rented', '--success'],
      ['booked', '--info'],
      ['repairing', '--warning'],
    ]) {
      expect(source, `${status} 缺自己的色条`).toMatch(
        new RegExp(`\\.plan-room\\.is-${status}::before\\s*\\{[^}]*background:\\s*var\\(${token}\\)`),
      )
      expect(source, `平面视图 ${status} 缺自己的色条`).toMatch(
        new RegExp(`\\.floor-room\\.is-${status}::before\\s*\\{[^}]*background:\\s*var\\(${token}\\)`),
      )
    }
    expect(source).toMatch(/\.plan-room\.is-vacant::before\s*\{[^}]*background:\s*var\(--text-muted\)/)
  })

  it('色条不再写死绿色：默认色条与在租色条不同', async () => {
    const source = readFileSync(resolve(root, 'src/views/RoomBoard.vue'), 'utf8')
    const base = source.match(/\.plan-room::before\s*\{[^}]*\}/)[0]
    expect(base).not.toMatch(/background:\s*var\(--success\)/)
  })
})

describe('RoomBoard 跟进续约与地址栏', () => {
  it('黄框只看后端的 needs_renewal（已续约的不框），网格有图例', async () => {
    const data = board()
    data.courtyards[0].rooms[0].board.needs_renewal = true
    apiMocks.getRoomBoard.mockResolvedValue(data)
    const wrapper = await mountGrid()
    expect(wrapper.findAll('.plan-room')[0].classes()).toContain('is-soon')
    expect(wrapper.get('[data-test="grid-legend"]').text()).toContain('提前 30 天提醒')

    data.courtyards[0].rooms[0].board.needs_renewal = false
    apiMocks.getRoomBoard.mockResolvedValue(data)
    await wrapper.vm.load()
    await flushPromises()
    expect(wrapper.findAll('.plan-room')[0].classes()).not.toContain('is-soon')
  })

  it('视图、筛选、搜索写进地址栏，返回或刷新还是这一屏', async () => {
    const wrapper = await mountGrid()
    wrapper.vm.filterStatus = 'vacant'
    wrapper.vm.keyword = 'A10'
    await flushPromises()
    expect(routerMock.replace).toHaveBeenLastCalledWith({ query: { view: 'grid', status: 'vacant', keyword: 'A10' } })
  })

  it('浏览器前进后退改了地址栏时恢复整组视图筛选', async () => {
    const wrapper = await mountBoard()
    Object.assign(routeMock.query, { view: 'grid', status: 'vacant', courtyard: '1', keyword: 'A10' })
    await flushPromises()
    expect(wrapper.vm.view).toBe('grid')
    expect(wrapper.vm.filterStatus).toBe('vacant')
    expect(wrapper.vm.selectedCourtyard).toBe('1')
    expect(wrapper.vm.keyword).toBe('A10')
    expect(wrapper.findAll('.plan-room')).toHaveLength(1)
  })

  it('视图切换清理查询参数时保留平面图选中的院落', async () => {
    routeMock.query = reactive({ view: 'plan', court: '1' })
    const wrapper = await mountBoard()
    expect(wrapper.vm.activeCourtyardId).toBe(1)
    wrapper.vm.view = 'grid'
    await flushPromises()
    wrapper.vm.view = 'plan'
    await flushPromises()
    expect(wrapper.vm.activeCourtyardId).toBe(1)
  })

  it('平面路由去掉 court 后仍选中首个院落页签', async () => {
    const payload = board()
    payload.courtyards.push({ id: 2, name: '榆树院', status_count: {}, rooms: [] })
    routeMock.query = reactive({ view: 'plan', court: '2' })
    apiMocks.getRoomBoard.mockResolvedValue(payload)
    const wrapper = await mountBoard()
    expect(wrapper.vm.activeCourtyardId).toBe(2)
    delete routeMock.query.court
    await flushPromises()
    expect(wrapper.vm.activeCourtyardId).toBe(1)
  })
})

describe('RoomBoard 快到期的房', () => {
  it('该跟进续约时给「续约」，直接打开续约弹窗', async () => {
    const data = board()
    Object.assign(data.courtyards[0].rooms[0].board, { arrears: 0, arrears_bill_ids: [], needs_renewal: true })
    apiMocks.getRoomBoard.mockResolvedValue(data)
    const wrapper = await mountBoard()
    await wrapper.get('.floor-room.is-rented').trigger('click')
    expect(wrapper.vm.detailActions[0]).toEqual({ label: '续约', to: { path: '/leases/9', query: { action: 'renew' } } })
  })
})

describe('RoomBoard 旧合同欠款', () => {
  it('收款只收现任的单；旧合同还欠的单另给入口，引到账单里', async () => {
    const data = board()
    Object.assign(data.courtyards[0].rooms[0].board, { arrears_bill_ids: [31], arrears_other_count: 2 })
    apiMocks.getRoomBoard.mockResolvedValue(data)
    const wrapper = await mountBoard()
    await wrapper.get('.floor-room.is-rented').trigger('click')
    const labels = wrapper.vm.detailActions.map((a) => a.label)
    expect(labels.slice(0, 2)).toEqual(['收款', '旧合同欠款（2 笔）'])
    expect(wrapper.vm.detailActions[1].to).toEqual({ path: '/bills', query: { room_id: 1, status: 'unpaid' } })
  })
})
