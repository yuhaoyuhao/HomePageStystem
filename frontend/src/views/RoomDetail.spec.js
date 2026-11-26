import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, reactive } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { nuxtUIStubs } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({ getRoomDetail: vi.fn() }))
const routeHolder = vi.hoisted(() => ({ value: null }))
const routerHolder = vi.hoisted(() => ({ value: null }))

vi.mock('../api', () => apiMocks)
vi.mock('vue-router', () => ({
  useRoute: () => routeHolder.value,
  useRouter: () => routerHolder.value,
}))

const routeMock = reactive({ params: { id: 'A' } })
const routerMock = { push: vi.fn() }
routeHolder.value = routeMock
routerHolder.value = routerMock

const { default: RoomDetail } = await import('./RoomDetail.vue')

const roomDetail = (id, roomOverrides = {}, dataOverrides = {}) => ({
  room: {
    id,
    room_no: `房-${id}`,
    courtyard_id: 1,
    courtyard_name: '东院',
    status: 'vacant',
    rent_price: 1200,
    area: 20,
    water_price: 5,
    electric_price: 1.5,
    facilities: [],
    ...roomOverrides,
  },
  leases: [],
  bills: [],
  readings: [],
  repairs: [],
  repairs_total: 0,
  ...dataOverrides,
})

const PaymentDrawerStub = defineComponent({
  name: 'PaymentDrawer',
  props: { modelValue: Boolean, billId: { type: Number, default: null } },
  setup(props) { return () => h('div', { 'data-payment-open': props.modelValue, 'data-bill-id': props.billId ?? '' }) },
})

const mountDetail = () => mount(RoomDetail, { global: { mocks: { $router: routerMock }, stubs: { ...nuxtUIStubs(), PaymentDrawer: PaymentDrawerStub } } })

beforeEach(() => {
  vi.clearAllMocks()
  routeMock.params.id = 'A'
  apiMocks.getRoomDetail.mockResolvedValue(roomDetail('A'))
})

describe('RoomDetail 路由与异步响应', () => {
  it('房间 ID 从 A 切到 B 时重新获取，迟到的 A 响应不会覆盖 B', async () => {
    const lateA = new Promise((resolve) => { apiMocks.resolveA = resolve })
    apiMocks.getRoomDetail.mockReset()
    apiMocks.getRoomDetail.mockReturnValueOnce(lateA).mockResolvedValueOnce(roomDetail('B'))
    const wrapper = mount(RoomDetail, {
      global: {
        mocks: { $router: routerMock },
        stubs: { ...nuxtUIStubs(), PaymentDrawer: PaymentDrawerStub },
      },
    })
    await flushPromises()

    routeMock.params.id = 'B'
    await flushPromises()
    expect(apiMocks.getRoomDetail).toHaveBeenNthCalledWith(2, 'B')
    expect(wrapper.vm.detail.room.id).toBe('B')
    expect(wrapper.text()).toContain('房-B')

    apiMocks.resolveA(roomDetail('A'))
    await flushPromises()
    expect(wrapper.vm.detail.room.id).toBe('B')
  })
})

describe('RoomDetail 水电价与截断提示', () => {
  it('电价继承院落单价时展示后端有效单价，免费覆盖不回退；水价不再展示', async () => {
    apiMocks.getRoomDetail.mockResolvedValue(roomDetail('A', { water_price: null, electric_price: 0, effective_water_price: 4.5, effective_electric_price: 0 }))
    const wrapper = mountDetail()
    await flushPromises()
    // 水价（元/吨）已是历史字段，不再展示；水费按人每月计
    expect(wrapper.text()).not.toContain('吨')
    // 数据条是「数字在上、标签在下」，所以读出来是值在前
    expect(wrapper.text()).toMatch(/按人计\s*水费 · 每月/)
    expect(wrapper.text()).toMatch(/¥0\.00\s*电价 · 每度/)
  })
  it('未覆盖电价（后端返回 null）时显示 —，不出现 NaN', async () => {
    apiMocks.getRoomDetail.mockResolvedValue(roomDetail('A', { water_price: null, electric_price: null }))
    const wrapper = mountDetail()
    await flushPromises()

    expect(wrapper.text()).not.toContain('NaN')
    expect(wrapper.text()).toMatch(/—\s*电价 · 每度/)
  })

  it('账单/抄表明细标注后端截断上限', async () => {
    const wrapper = mountDetail()
    await flushPromises()

    const billsTab = wrapper.findAll('button').find((button) => button.text().includes('账单记录'))
    await billsTab.trigger('click')
    expect(wrapper.text()).toContain('仅显示最近 30 条账单')
    const readingsTab = wrapper.findAll('button').find((button) => button.text().includes('抄表记录'))
    await readingsTab.trigger('click')
    expect(wrapper.text()).toContain('仅显示最近 24 条抄表记录')
  })

  it('显示报修记录 tab，并使用后端提供的状态与类别元数据', async () => {
    apiMocks.getRoomDetail.mockResolvedValue(roomDetail('A', {}, {
      repairs_total: 21,
      repairs: [{ id: 7, order_no: 'BX20261002001', title: '水龙头漏水', category: 'water_electric', status: 'processing', cost: 120, cost_bearer: 'landlord', handler_name: '王师傅', created_at: '2026-10-02 09:10:00' }],
    }))
    const wrapper = mountDetail()
    await flushPromises()
    const tab = wrapper.findAll('button').find((button) => button.text().includes('报修记录'))
    await tab.trigger('click')
    expect(wrapper.text()).toContain('BX20261002001')
    expect(wrapper.text()).toContain('处理中')
    expect(wrapper.text()).toContain('水电')
    expect(wrapper.text()).toContain('最近 20 条报修记录')
    expect(wrapper.text()).toContain('共 21 条')
  })

  it('收款成功后静默刷新：收款弹窗不被卸载（否则电子收据弹不出来），也不闪回骨架屏（C-04）', async () => {
    apiMocks.getRoomDetail.mockResolvedValue(roomDetail('A', {}, {
      bills: [{ id: 11, bill_no: 'ZD11', type: 'rent', period: '2026-10', status: 'unpaid', amount_due: 1200, amount_received: 0, is_refund: false }],
    }))
    const wrapper = mountDetail()
    await flushPromises()
    const drawer = wrapper.findComponent(PaymentDrawerStub)
    let resolveReload
    apiMocks.getRoomDetail.mockReturnValueOnce(new Promise((resolve) => { resolveReload = resolve }))
    drawer.vm.$emit('success')
    await flushPromises()
    // 刷新请求还在途中：页面与收款弹窗都还在
    expect(wrapper.findComponent(PaymentDrawerStub).exists()).toBe(true)
    expect(wrapper.vm.loading).toBe(false)
    resolveReload(roomDetail('A', {}, { bills: [] }))
    await flushPromises()
    expect(apiMocks.getRoomDetail).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('单笔待收账单直接打开对应 PaymentDrawer，多笔则先选择', async () => {
    apiMocks.getRoomDetail.mockResolvedValue(roomDetail('A', {}, {
      bills: [
        { id: 11, bill_no: 'ZD11', type: 'rent', period: '2026-10', status: 'unpaid', amount_due: 1200, amount_received: 0, is_refund: false },
        { id: 12, bill_no: 'ZD12', type: 'water', period: '2026-10', status: 'unpaid', amount_due: 220, amount_received: 0, is_refund: false },
        { id: 13, bill_no: 'TK13', type: 'deposit_refund', period: '2026-10', status: 'unpaid', amount_due: 500, amount_received: 0, is_refund: true },
      ],
    }))
    const wrapper = mountDetail()
    await flushPromises()
    expect(wrapper.text()).toContain('收款（2 笔）')
    const chooseButton = wrapper.findAll('button').find((button) => button.text() === '收款（2 笔）')
    await chooseButton.trigger('click')
    await flushPromises()
    const choices = wrapper.findAll('.payment-choice')
    expect(choices).toHaveLength(2)
    await choices[1].trigger('click')
    await flushPromises()
    expect(wrapper.findComponent(PaymentDrawerStub).attributes('data-bill-id')).toBe('12')
    wrapper.unmount()

    apiMocks.getRoomDetail.mockResolvedValue(roomDetail('A', {}, {
      bills: [{ id: 21, bill_no: 'ZD21', type: 'rent', period: '2026-10', status: 'partial', amount_due: 1200, amount_received: 300, is_refund: false }],
    }))
    const single = mountDetail()
    await flushPromises()
    const collect = single.findAll('button').find((button) => button.text() === '收款')
    await collect.trigger('click')
    expect(single.findComponent(PaymentDrawerStub).attributes('data-bill-id')).toBe('21')
  })

  it('C-24：有当月单时更早的逾期单也在候选里，且最早应缴的排第一', async () => {
    apiMocks.getRoomDetail.mockResolvedValue(roomDetail('A', {}, {
      bills: [
        { id: 31, bill_no: 'ZD31', type: 'rent', period: '2026-10', due_date: '2026-10-01', status: 'unpaid', amount_due: 1200, amount_received: 0, is_refund: false },
        { id: 30, bill_no: 'ZD30', type: 'rent', period: '2026-08', due_date: '2026-08-01', status: 'unpaid', amount_due: 1200, amount_received: 0, is_refund: false },
      ],
    }))
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.findAll('button').find((button) => button.text() === '收款（2 笔）').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.payment-choice').map((choice) => choice.text().slice(0, 4))).toEqual(['ZD30', 'ZD31'])
  })
})

describe('RoomDetail 签约入口与账单状态', () => {
  it('空置房间显示「新签合同」并带 room_id 跳到签约页', async () => {
    const wrapper = mountDetail()
    await flushPromises()
    const sign = wrapper.findAll('button').find((button) => button.text() === '新签合同')
    expect(sign).toBeTruthy()
    await sign.trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/leases/create', query: { room_id: 'A' } })
  })

  it.each(['rented', 'booked', 'repairing', 'disabled'])('旧版后端没有 rentable 时只认空置：%s 不显示新签合同', async (status) => {
    apiMocks.getRoomDetail.mockResolvedValue(roomDetail('A', { status }))
    const wrapper = mountDetail()
    await flushPromises()
    expect(wrapper.findAll('button').some((button) => button.text() === '新签合同')).toBe(false)
  })

  it('顶层 rentable 优先：已预订可签，空置但后端说不可签时不显示', async () => {
    apiMocks.getRoomDetail.mockResolvedValue({ ...roomDetail('A', { status: 'booked' }), rentable: true })
    let wrapper = mountDetail()
    await flushPromises()
    expect(wrapper.findAll('button').some((button) => button.text() === '新签合同')).toBe(true)
    wrapper.unmount()

    apiMocks.getRoomDetail.mockResolvedValue({ ...roomDetail('A', { status: 'vacant', rentable: false }), rentable: false })
    wrapper = mountDetail()
    await flushPromises()
    expect(wrapper.findAll('button').some((button) => button.text() === '新签合同')).toBe(false)
  })

  it('后端给了 rentable 字段时以它为准', async () => {
    apiMocks.getRoomDetail.mockResolvedValue(roomDetail('A', { status: 'booked', rentable: true }))
    const wrapper = mountDetail()
    await flushPromises()
    expect(wrapper.findAll('button').some((button) => button.text() === '新签合同')).toBe(true)
  })

  it('账单记录显示逾期口径与后端类型标签', async () => {
    apiMocks.getRoomDetail.mockResolvedValue(roomDetail('A', {}, {
      bills: [{ id: 1, bill_no: 'ZD1', type: 'rent', type_label: '租金+水电', detail: { rent: 3000, water: 600 }, period: '2026-09', amount_due: 3600, amount_received: 0, status: 'unpaid', status_label: '待收', effective_status: 'overdue', effective_status_label: '逾期', due_date: '2026-09-01' }],
    }))
    const wrapper = mountDetail()
    await flushPromises()
    wrapper.vm.tab = 'bills'
    await flushPromises()
    const row = wrapper.find('tbody tr')
    expect(row.text()).toContain('逾期')
    expect(row.text()).not.toContain('待收')
    expect(row.text()).toContain('租金+水电')
  })

  it('去抄表录入时同时带上院落，抄表页据此缩小查询范围', async () => {
    const wrapper = mountDetail()
    await flushPromises()
    wrapper.vm.tab = 'readings'
    await flushPromises()
    await wrapper.findAll('button').find((button) => button.text() === '去抄表录入').trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/meters', query: { room_id: 'A', courtyard_id: 1 } })
  })
})

describe('RoomDetail 租约押金', () => {
  it('租约历史押金列同时显示电费押金，未设定（null）时不显示 ¥0', async () => {
    const detail = roomDetail('A')
    detail.leases = [
      { id: 1, lease_no: 'HT1', tenant_name: '张三', start_date: '2026-01-01', end_date: '2026-12-31', rent_price: 1200, deposit: 1200, electric_deposit: 300, status: 'active' },
      { id: 2, lease_no: 'HT0', tenant_name: '李四', start_date: '2025-01-01', end_date: '2025-12-31', rent_price: 1100, deposit: 1100, electric_deposit: null, status: 'terminated' },
    ]
    apiMocks.getRoomDetail.mockResolvedValue(detail)
    const wrapper = mountDetail()
    await flushPromises()
    const cells = wrapper.findAll('.deposit-cell')
    expect(cells).toHaveLength(2)
    expect(cells[0].text()).toContain('电费 ¥300.00')
    expect(cells[1].text()).not.toContain('电费')
  })
})

describe('RoomDetail 本户明白账', () => {
  it('待生效合同显示预订租客和未入住提示，不误称当前租客', async () => {
    apiMocks.getRoomDetail.mockResolvedValue(roomDetail('A', {
      status: 'booked',
      current_lease: {
        id: 8,
        tenant_name: '预订租客',
        status: 'pending',
        start_date: '2026-12-01',
        end_date: '2027-11-30',
        account_summary: {
          period: '2026-11', period_has_bill: false, period_due: 0, period_received: 0,
          period_remaining: 0, remaining_total: 0, outstanding_bill_count: 0,
          deposit_received: 0, house_deposit_received: 0, electric_deposit_received: 0,
        },
      },
    }))
    const wrapper = mountDetail()
    await flushPromises()
    expect(wrapper.find('.room-side-column .panel-header h2').text()).toBe('预订租客')
    expect(wrapper.find('[data-test="lease-not-yet-live"]').text()).toContain('尚未入住')
    expect(wrapper.find('[data-test="account-summary"]').text()).toContain('预订租客，尚未入住')
    expect(wrapper.find('[data-test="account-summary"]').text()).not.toContain('2026-11 · 当前租客')
    wrapper.unmount()
  })

  it('显示当前合同全量汇总的本月应交、已交、还差和押金，并提供费用与收款入口', async () => {
    apiMocks.getRoomDetail.mockResolvedValue(roomDetail('A', {
      status: 'rented',
      current_lease: {
        id: 7,
        tenant_name: '张三',
        tenant_phone: '13800000000',
        start_date: '2026-01-01',
        end_date: '2026-12-31',
        status: 'active',
        account_summary: {
          period: '2026-11',
          period_has_bill: true,
          period_due: 1200,
          period_received: 800,
          period_remaining: 400,
          remaining_total: 900,
          outstanding_bill_count: 2,
          deposit_received: 1500,
          house_deposit_received: 1200,
          electric_deposit_received: 300,
        },
      },
    }, {
      // 房间最近账单列表故意只放一张，明白账应显示后端按当前合同全量汇总的 900 元欠款。
      bills: [{ id: 1, lease_id: 7, type: 'rent', amount_due: 100, amount_received: 0, status: 'unpaid' }],
    }))
    const wrapper = mountDetail()
    await flushPromises()
    const card = wrapper.find('[data-test="account-summary"]')
    expect(card.exists()).toBe(true)
    expect(card.text()).toContain('本月应交')
    expect(card.text()).toContain('¥1,200.00')
    expect(card.text()).toContain('本月已交')
    expect(card.text()).toContain('¥800.00')
    expect(card.text()).toContain('本月还差')
    expect(card.text()).toContain('¥400.00')
    expect(card.text()).toContain('各账期合计未交')
    expect(card.text()).toContain('¥900.00')
    expect(card.text()).toContain('实收押金')
    expect(card.text()).toContain('¥1,500.00')
    await card.findAll('button').find((button) => button.text() === '查看费用明细').trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/bills', query: { lease_id: '7', status: '' } })
    // 能就地收就就地收：最近账单里有这张没收齐的单，直接打开收款
    await card.findAll('button').find((button) => button.text() === '收款').trigger('click')
    await flushPromises()
    expect(wrapper.findComponent(PaymentDrawerStub).attributes('data-bill-id')).toBe('1')
    wrapper.unmount()
  })

  it('本月尚未出账时明确提示，不把空值误读成已收齐', async () => {
    apiMocks.getRoomDetail.mockResolvedValue(roomDetail('A', {
      status: 'rented',
      current_lease: {
        id: 7,
        tenant_name: '张三',
        status: 'active',
        account_summary: {
          period: '2026-11',
          period_has_bill: false,
          period_due: 0,
          period_received: 0,
          period_remaining: 0,
          remaining_total: 0,
          outstanding_bill_count: 0,
          deposit_received: 1000,
          house_deposit_received: 1000,
          electric_deposit_received: 0,
        },
      },
    }))
    const wrapper = mountDetail()
    await flushPromises()
    const card = wrapper.find('[data-test="account-summary"]')
    expect(card.text()).toContain('本月未出账')
    expect(card.text()).toContain('本月账单还没生成')
    expect(card.find('button').text()).toBe('查看费用明细')
  })

  it('续约前合同仍有欠款时单独列出，并按前驱合同登记收款', async () => {
    apiMocks.getRoomDetail.mockResolvedValue(roomDetail('A', {
      status: 'rented',
      current_lease: {
        id: 7,
        tenant_name: '张三',
        status: 'active',
        account_summary: {
          period: '2026-11',
          period_has_bill: true,
          period_due: 1000,
          period_received: 1000,
          period_remaining: 0,
          current_remaining_total: 0,
          remaining_total: 600,
          outstanding_bill_count: 0,
          deposit_received: 1000,
          house_deposit_received: 1000,
          electric_deposit_received: 0,
          predecessor_arrears: [{ lease_id: 4, lease_no: 'HT-004', tenant_name: '张三', remaining: 600 }],
        },
      },
    }))
    const wrapper = mountDetail()
    await flushPromises()
    const card = wrapper.find('[data-test="account-summary"]')
    const predecessors = card.find('[data-test="predecessor-arrears"]')
    expect(predecessors.text()).toContain('续约前还有未交')
    expect(predecessors.text()).toContain('HT-004')
    expect(predecessors.text()).toContain('¥600.00')
    expect(card.findAll('button').some((button) => button.text() === '去登记收款')).toBe(false)
    await predecessors.find('button').trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/bills', query: { lease_id: '4', status: 'unpaid' } })
  })
})
