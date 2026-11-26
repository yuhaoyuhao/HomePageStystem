import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { deferred, noopStub, nuxtUIStubs, slotStub } from '../test/nuxtUIStubs'
import UDropdownMenu from '@nuxt/ui/components/DropdownMenu.vue'
import { confirmAction } from '../services/feedback'

const apiMocks = vi.hoisted(() => ({
  listBills: vi.fn(),
  generateBills: vi.fn(),
  updateBill: vi.fn(),
  voidBill: vi.fn(),
  exportBills: vi.fn(),
  getBill: vi.fn(),
  refundBill: vi.fn(),
  refundPayment: vi.fn(),
  createReceipt: vi.fn(),
  listReceiptStatus: vi.fn(),
  revokeReceipt: vi.fn(),
  reissueReceipt: vi.fn(),
  // 月柱要靠它渲染。少了这个导出，Vitest 的 mock 会抛「No export defined」，
  // 那个抛错又被组件里的 catch 吞掉 → 月柱永远不出现，测试却全绿（假绿）。
  getPeriodSummary: vi.fn(),
}))
const routeHolder = vi.hoisted(() => ({ value: null }))
const routerMock = vi.hoisted(() => ({ replace: vi.fn(() => Promise.resolve()) }))
const userMock = vi.hoisted(() => ({ isAdmin: false }))
const metaMock = vi.hoisted(() => ({ courtyards: [], ensure: vi.fn() }))
const messages = vi.hoisted(() => ({ success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() }))

vi.mock('../api', () => apiMocks)
vi.mock('vue-router', () => ({ useRoute: () => routeHolder.value, useRouter: () => routerMock }))
vi.mock('../stores/user', () => ({ useUserStore: () => userMock }))
vi.mock('../stores/meta', () => ({ useMetaStore: () => metaMock }))
// 没有桩掉 PaymentDrawer 的用例会挂上真的收款弹窗，它要读「是否简洁模式」
vi.mock('../stores/app', () => ({ useAppStore: () => ({ simpleHome: false }) }))
vi.mock('../services/feedback', () => ({ notify: messages, confirmAction: vi.fn().mockResolvedValue(true) }))

const uiStubs = () => ({
  ...nuxtUIStubs(),
  PageHeader: slotStub('PageHeader'),
  FilterTabs: slotStub('FilterTabs'),
  ListPagination: slotStub('ListPagination'),
  LoadState: slotStub('LoadState'),
})

const routeMock = reactive({ query: {} })
// 每个用例结束都卸掉挂过的列表：漏卸的旧实例还在听地址栏，会把别的用例的计数搅乱
enableAutoUnmount(afterEach)
routeHolder.value = routeMock

const { default: BillList } = await import('./BillList.vue')

const refund = {
  id: 41,
  bill_no: 'ZD20260907001',
  courtyard_name: '南门院',
  room_no: '101',
  tenant_name: '张三',
  type: 'deposit_refund',
  type_label: '押金退还',
  is_refund: true,
  period: '2026-09',
  amount_due: 500,
  amount_received: 0,
  due_date: '2026-09-30',
  status: 'unpaid',
  effective_status: 'unpaid',
  // 改金额入口放给谁，由后端按 refund_adjustment.amount_edit_policy 给：all / admin / none
  amount_edit: 'admin',
  can_void: false,
  can_refund: false,
}
const rent = {
  id: 42,
  bill_no: 'ZD20260907002',
  courtyard_name: '南门院',
  room_no: '102',
  tenant_name: '李四',
  type: 'rent',
  type_label: '租金',
  is_refund: false,
  detail: { rent: 1200 },
  period: '2026-09',
  amount_due: 1200,
  amount_received: 0,
  due_date: '2026-09-30',
  status: 'unpaid',
  effective_status: 'unpaid',
  amount_edit: 'all',
  // 作废 / 普通退款摆不摆由后端给（bill_service._void_refusal、payment_service.refundable_receipts）
  can_void: true,
  can_refund: false,
}

beforeEach(() => {
  vi.clearAllMocks()
  userMock.isAdmin = false
  routeMock.query = {}
  metaMock.ensure.mockResolvedValue()
  apiMocks.getPeriodSummary.mockResolvedValue([])
  apiMocks.getBill.mockResolvedValue({ ...rent, payments: [] })
  apiMocks.listReceiptStatus.mockResolvedValue([])
  apiMocks.listBills.mockResolvedValue({
    items: [refund, rent],
    total: 2,
    summary: {
      total_due: 1700, total_received: 0, count: 2, status_counts: {},
      income_due: 1200, income_received: 0, income_remaining: 1200,
      deposit_due: 0, deposit_received: 0,
      refund_due: 500, refund_received: 0, refund_remaining: 500,
    },
  })
})

describe('BillList 更多菜单中的作废', () => {
  it('「更多」里的作废、退款只按后端给的 can_void / can_refund 摆，房管员两样都没有', async () => {
    apiMocks.listBills.mockResolvedValue({
      items: [
        rent,
        refund,
        { ...rent, id: 43, status: 'partial', amount_received: 100, can_void: false, can_refund: true },
        { ...rent, id: 44, status: 'paid', amount_received: 1200, can_void: false, can_refund: false },
        // 收错后撤销、回到待收的单：有过收款记录，后端说不能作废，就不摆
        { ...rent, id: 46, status: 'unpaid', can_void: false, can_refund: false },
        { ...rent, id: 45, status: 'voided', can_void: false },
      ],
      total: 6, summary: {},
    })
    const staff = mount(BillList, { global: { stubs: uiStubs() } })
    await flushPromises()
    expect(staff.findAllComponents(UDropdownMenu)).toHaveLength(0)
    staff.unmount()
    userMock.isAdmin = true
    const admin = mount(BillList, { global: { stubs: uiStubs() } })
    await flushPromises()
    const menus = admin.findAllComponents(UDropdownMenu)
    // 桌面表格与手机卡片各一份
    expect(menus.map(menu => menu.props('items')[0].map(item => item.label))).toEqual([['作废'], ['退款'], ['作废'], ['退款']])
    admin.unmount()
  })

  it('选择作废仍先确认，取消不提交，确认后只作废对应账单', async () => {
    userMock.isAdmin = true
    const wrapper = mount(BillList, { global: { stubs: uiStubs() } })
    await flushPromises()
    const action = wrapper.findAllComponents(UDropdownMenu)[0].props('items')[0][0]
    confirmAction.mockResolvedValueOnce(false)
    await action.onSelect()
    expect(confirmAction).toHaveBeenCalledWith(expect.stringContaining('不能恢复'), expect.objectContaining({ title: '作废账单', confirmLabel: '作废', tone: 'danger' }))
    expect(apiMocks.voidBill).not.toHaveBeenCalled()
    apiMocks.voidBill.mockResolvedValueOnce({ id: 42, status: 'voided' })
    await action.onSelect()
    expect(apiMocks.voidBill).toHaveBeenCalledExactlyOnceWith(42)
    expect(messages.success).toHaveBeenCalledWith('已作废 ZD20260907002')
    wrapper.unmount()
  })
})

describe('BillList 退款入口权限', () => {
  it('房管员看不到退款入口，退款单不会进入普通收款分支', async () => {
    const wrapper = mount(BillList, {
      global: {
        stubs: {
          ...uiStubs(),
          PaymentDrawer: noopStub('PaymentDrawer'),
          ReceiptShareDialog: noopStub('ReceiptShareDialog'),
        },
      },
    })
    await flushPromises()

    const buttons = wrapper.findAll('button')
    expect(buttons.some((button) => button.text() === '登记退款')).toBe(false)
    expect(buttons.some((button) => button.text() === '退款')).toBe(false)

    // 桌面表格和移动卡片各有一个收款按钮，但两者都只能对应 rent 行。
    const payButtons = buttons.filter((button) => button.text() === '收款')
    expect(payButtons).toHaveLength(2)
    await payButtons[0].trigger('click')
    expect(wrapper.vm.payTarget).toBe(rent.id)
    expect(wrapper.vm.payVisible).toBe(true)
  })
})

describe('BillList 移动卡片操作', () => {
  it('未结清普通账单在移动卡片也保留调整入口，并复用同一编辑流程', async () => {
    const wrapper = mountList()
    await flushPromises()

    // 未作废的单都有调整入口（改应缴日 / 备注）：退还单与租金单，桌面 + 移动各一个
    const adjustButtons = wrapper.findAll('button').filter((button) => button.text() === '调整')
    expect(adjustButtons).toHaveLength(4)
    await adjustButtons[3].trigger('click')

    expect(wrapper.vm.editVisible).toBe(true)
    expect(wrapper.vm.editForm.id).toBe(rent.id)
    expect(wrapper.vm.editAmountLocked).toBe(false)
    wrapper.unmount()
  })
})

const mountList = () =>
  mount(BillList, {
    global: {
      stubs: {
        ...uiStubs(),
        PaymentDrawer: noopStub('PaymentDrawer'),
        ReceiptShareDialog: noopStub('ReceiptShareDialog'),
      },
    },
  })

describe('BillList 退款弹窗（纯 HTTP 部署）', () => {
  it('没有 crypto.randomUUID 时仍能打开退款弹窗并带上幂等键', async () => {
    const original = globalThis.crypto.randomUUID
    globalThis.crypto.randomUUID = undefined
    try {
      userMock.isAdmin = true
      const wrapper = mountList()
      await flushPromises()

      const button = wrapper.findAll('button').find((b) => b.text() === '登记退款')
      expect(button).toBeTruthy()
      await button.trigger('click')
      await flushPromises()

      // 幂等键生成一旦抛错，refundVisible 就置不上，弹窗永远打不开
      expect(wrapper.vm.refundVisible).toBe(true)
      const key = wrapper.vm.refundForm.idempotency_key
      expect(key).toMatch(new RegExp(`^refund-${refund.id}-`))
      expect(key.length).toBeGreaterThan(`refund-${refund.id}-`.length)
      wrapper.unmount()
    } finally {
      globalThis.crypto.randomUUID = original
    }
  })
})

describe('BillList 汇总口径', () => {
  it('汇总卡片使用排除作废的金额，分页仍显示后端返回的全量条数', async () => {
    apiMocks.listBills.mockResolvedValue({
      items: [rent],
      total: 2,
      summary: {
        total_due: 9999, total_received: 8888, count: 1, status_counts: {},
        income_due: 1200, income_received: 0, income_remaining: 1200,
        deposit_due: 500, deposit_received: 300,
        refund_due: 0, refund_received: 0, refund_remaining: 0,
      },
    })
    const wrapper = mountList()
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('¥1,200.00')
    expect(text).not.toContain('¥9,999.00')
    expect(text).toContain('押金收取 ¥300.00')
    expect(wrapper.vm.total).toBe(2)
    wrapper.unmount()
  })

  it('深链筛选同步账期、房间、院落、状态和关键词', async () => {
    routeMock.query = {
      period: '2026-08', courtyard_id: '7', room_id: '42', status: 'partial', keyword: 'A103',
    }
    const wrapper = mountList()
    await flushPromises()

    expect(apiMocks.listBills).toHaveBeenCalledWith(expect.objectContaining({
      period: '2026-08', courtyard_id: 7, room_id: 42, status: 'partial', keyword: 'A103', page: 1,
    }), { silent: true })
    wrapper.unmount()
  })

  it('退款 tab 使用应退/已退/待退字段，经营 KPI 不混入退款金额', async () => {
    apiMocks.listBills.mockResolvedValue({
      items: [refund],
      total: 1,
      summary: {
        total_due: 500, total_received: 0, count: 1, status_counts: {},
        income_due: 0, income_received: 0, income_remaining: 0,
        deposit_due: 1200, deposit_received: 1200,
        refund_due: 500, refund_received: 125, refund_remaining: 375,
      },
    })
    const wrapper = mountList()
    await flushPromises()
    wrapper.vm.query.status = 'refund'
    await wrapper.vm.$nextTick()

    // 只改了尚未提交的选择时，旧汇总仍描述旧查询；成功查询后才切换汇总口径。
    // 第一格写明统计范围：没选账期就是全部账期，别当成「本月」读
    expect(wrapper.vm.billKpis.map((card) => card.label)).toEqual(['经营应收 · 全部账期', '经营已收', '经营待收'])
    await wrapper.vm.reload()
    expect(wrapper.vm.billKpis.map((card) => [card.label, card.value])).toEqual([
      ['应退金额 · 全部账期', 500], ['已退金额', 125], ['待退金额', 375],
    ])
    // 押金不进数据条：前端不自己减出一个「押金结余」（在手押金口径归 deposit_settlement），收取 / 退还只写在说明行
    expect(wrapper.text()).not.toContain('押金结余')
    expect(wrapper.text()).toContain('押金收取 ¥1,200.00')
    // 「待退押金」Tab（只看没退完的退还单）用同一套退款口径的汇总
    wrapper.vm.query.status = 'refund_pending'
    await wrapper.vm.$nextTick()
    expect(wrapper.vm.billKpis.map((card) => card.label)).toEqual(['应退金额 · 全部账期', '已退金额', '待退金额'])
    wrapper.unmount()
  })
})

describe('BillList 导出截断提示', () => {
  it('导出被截断时提示只导出了一部分', async () => {
    const wrapper = mountList()
    await flushPromises()
    apiMocks.exportBills.mockResolvedValue({ blob: new Blob(), totalCount: 6000, exportedCount: 5000 })

    const exportBtn = wrapper.findAll('button').find((b) => b.text().includes('导出'))
    expect(exportBtn).toBeTruthy()
    await exportBtn.trigger('click')
    await flushPromises()

    expect(messages.warning).toHaveBeenCalledWith(expect.stringContaining('5000'))
    expect(messages.warning).toHaveBeenCalledWith(expect.stringContaining('6000'))
    wrapper.unmount()
  })

  it('全量导出时不提示', async () => {
    const wrapper = mountList()
    await flushPromises()
    apiMocks.exportBills.mockResolvedValue({ blob: new Blob(), totalCount: 120, exportedCount: 120 })

    await wrapper.findAll('button').find((b) => b.text().includes('导出')).trigger('click')
    await flushPromises()

    expect(messages.warning).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  // 后端没回计数头时（0/0）不能误报，用户看不出「少了」是正常的
  it('后端未回计数头时不提示', async () => {
    const wrapper = mountList()
    await flushPromises()
    apiMocks.exportBills.mockResolvedValue({ blob: new Blob(), totalCount: 0, exportedCount: 0 })

    await wrapper.findAll('button').find((b) => b.text().includes('导出')).trigger('click')
    await flushPromises()

    expect(messages.warning).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('未应用的搜索输入不改变导出范围，导出沿用最近一次成功查询', async () => {
    const wrapper = mountList()
    await flushPromises()
    wrapper.vm.query.keyword = '尚未查询'
    apiMocks.exportBills.mockResolvedValue({ blob: new Blob(), totalCount: 2, exportedCount: 2 })

    await wrapper.vm.exportExcel()
    expect(apiMocks.exportBills).toHaveBeenCalledWith(expect.not.objectContaining({ keyword: '尚未查询' }))
    expect(apiMocks.exportBills).toHaveBeenCalledWith(expect.not.objectContaining({ page: expect.anything(), page_size: expect.anything() }))
    wrapper.unmount()
  })
})

describe('BillList 筛选回归', () => {
  it('本户明白账按合同查询和导出，跳到其他住户后更新范围，筛选可清除', async () => {
    routeMock.query = { lease_id: '7', status: 'unpaid' }
    apiMocks.listBills.mockResolvedValue({ items: [{ ...rent, lease_id: 7, lease_no: 'HT-当前户' }], total: 1, summary: { status_counts: {} } })
    const wrapper = mountList()
    await flushPromises()
    expect(apiMocks.listBills).toHaveBeenCalledWith(expect.objectContaining({ lease_id: 7, status: 'unpaid' }), { silent: true })
    expect(wrapper.find('[data-test="lease-filter"]').text()).toContain('HT-当前户')
    apiMocks.exportBills.mockResolvedValue({ blob: new Blob(), totalCount: 1, exportedCount: 1 })
    await wrapper.findAll('button').find((button) => button.text().includes('导出')).trigger('click')
    await flushPromises()
    expect(apiMocks.exportBills).toHaveBeenCalledWith(expect.objectContaining({ lease_id: 7 }))
    routeMock.query = { lease_id: '8' }
    await flushPromises()
    expect(apiMocks.listBills).toHaveBeenLastCalledWith(expect.objectContaining({ lease_id: 8 }), { silent: true })
    await wrapper.find('[data-test="lease-filter"] button').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="lease-filter"]').exists()).toBe(false)
    expect(apiMocks.listBills).toHaveBeenLastCalledWith(expect.not.objectContaining({ lease_id: expect.anything() }), { silent: true })
    wrapper.unmount()
  })

  it('从房间详情带来的 room_id 可见、导出时带上、可以清除', async () => {
    routeMock.query = { room_id: '42', status: 'unpaid' }
    apiMocks.listBills.mockResolvedValue({ items: [{ ...rent, room_id: 42 }], total: 1, summary: { status_counts: {} } })
    const wrapper = mountList()
    await flushPromises()
    expect(wrapper.find('.active-filter').text()).toContain('102')

    apiMocks.exportBills.mockResolvedValue({ blob: new Blob(), totalCount: 1, exportedCount: 1 })
    await wrapper.findAll('button').find((b) => b.text().includes('导出')).trigger('click')
    await flushPromises()
    expect(apiMocks.exportBills).toHaveBeenCalledWith(expect.objectContaining({ room_id: 42, status: 'unpaid' }))

    await wrapper.findAll('button').find((b) => b.text() === '清除房间筛选').trigger('click')
    await flushPromises()
    expect(wrapper.vm.query.room_id).toBeNull()
    expect(apiMocks.listBills).toHaveBeenLastCalledWith(expect.not.objectContaining({ room_id: expect.anything() }), { silent: true })
    expect(wrapper.find('.active-filter').exists()).toBe(false)
    wrapper.unmount()
  })

  it('院落下拉第一项是「全部院落」，选中后不再带 courtyard_id', async () => {
    metaMock.courtyards = [{ id: 7, name: '南门院' }]
    routeMock.query = { courtyard_id: '7' }
    const wrapper = mountList()
    await flushPromises()
    const select = wrapper.findAll('select').find((node) => node.attributes('aria-label') === '院落')
    expect(select.findAll('option')[0].text()).toBe('全部院落')
    await select.findAll('option')[0].setSelected()
    await flushPromises()
    expect(wrapper.vm.query.courtyard_id).toBeNull()
    expect(apiMocks.listBills).toHaveBeenLastCalledWith(expect.not.objectContaining({ courtyard_id: expect.anything() }), { silent: true })
    metaMock.courtyards = []
    wrapper.unmount()
  })

  it('Tab 文案取后端枚举标签，计数缺键时不显示 undefined', async () => {
    apiMocks.listBills.mockResolvedValue({ items: [], total: 0, summary: { status_counts: { '': 9, partial: 2, refund: 3, refund_pending: 1 } } })
    const wrapper = mountList()
    await flushPromises()
    const tabs = wrapper.vm.billTabs
    expect(tabs.map((tab) => tab.label)).toEqual(['全部', '待收', '逾期', '部分已收', '已收', '已作废', '押金退还', '待退押金'])
    expect(tabs.find((tab) => tab.value === 'refund').count).toBe(3)
    expect(tabs.find((tab) => tab.value === 'refund_pending').count).toBe(1)
    expect(tabs.find((tab) => tab.value === 'paid').count).toBeUndefined()
    wrapper.unmount()
  })

  it('Safari 文本账期「2026/9」规范成 2026-09 后再查询，认不出的写法给中文提示、不重查', async () => {
    const wrapper = mountList()
    await flushPromises()
    // jsdom 的 month 输入框会像 Chrome 一样丢弃非法值；这里直接模拟 Safari 退化成文本框后的输入
    const period = wrapper.findComponent({ name: 'PeriodInput' })
    // PeriodInput 内的 UInput 经自动导入解析为 Nuxt UI 的 Input，替身按该名称挂载
    const input = period.findComponent({ name: 'Input' })
    const type = async (text) => {
      input.vm.$emit('update:modelValue', text)
      input.vm.$emit('change')
      await flushPromises()
    }
    await type('2026/9')
    expect(wrapper.vm.query.period).toBe('2026-09')
    expect(apiMocks.listBills).toHaveBeenLastCalledWith(expect.objectContaining({ period: '2026-09' }), { silent: true })

    const calls = apiMocks.listBills.mock.calls.length
    await type('下个月')
    expect(messages.warning).toHaveBeenCalledWith('请写年和月，例如 2026-09，或点右边的日历选')
    expect(wrapper.vm.query.period).toBe('2026-09')
    expect(apiMocks.listBills.mock.calls.length).toBe(calls)
    wrapper.unmount()
  })
})

describe('BillList 退款方式', () => {
  it('登记退款的方式下拉不含押金抵扣', async () => {
    userMock.isAdmin = true
    const wrapper = mountList()
    await flushPromises()
    wrapper.vm.openRefund(refund)
    await flushPromises()
    const values = wrapper.vm.payMethodItems.map((item) => item.value)
    expect(values).toContain('cash')
    expect(values).not.toContain('deposit')
    wrapper.unmount()
  })
})

describe('BillList 普通账单退款', () => {
  it('再次打开退款时已无可退流水，空表单可以直接关闭', async () => {
    userMock.isAdmin = true
    const paid = { ...rent, can_refund: true }
    apiMocks.getBill.mockResolvedValueOnce({ payments: [{ id: 501, direction: 'in', amount: 30, refundable_amount: 30 }] })
      .mockResolvedValueOnce({ payments: [] })
    const wrapper = mountList()
    await flushPromises()
    await wrapper.vm.openOrdinaryRefund(paid)
    wrapper.vm.ordinaryRefundVisible = false
    await wrapper.vm.openOrdinaryRefund(paid)
    expect(wrapper.vm.ordinaryRefundVisible).toBe(true)
    expect(wrapper.vm.ordinaryRefundDirty).toBe(false)
  })

  it('管理员从原收款流水选择退款方式并提交普通退款', async () => {
    userMock.isAdmin = true
    const paid = { ...rent, amount_received: 80, status: 'partial', effective_status: 'partial', can_void: false, can_refund: true }
    apiMocks.listBills.mockResolvedValue({ items: [paid], total: 1, summary: {} })
    apiMocks.getBill.mockResolvedValue({
      ...paid,
      payments: [{ id: 501, direction: 'in', voucher_no: 'SJ-1', paid_at: '2026-09-02 10:00:00', amount: 80, pay_method: 'wechat', refundable_amount: 30, pay_method_label: '微信' }],
    })
    apiMocks.refundPayment.mockResolvedValue({ payment: { id: 601, amount: -20 } })
    const wrapper = mountList()
    await flushPromises()

    // 退款收在「更多」里，不和收款挤在一起
    const menu = wrapper.findAllComponents(UDropdownMenu)[0]
    const action = menu.props('items')[0].find((item) => item.label === '退款')
    expect(action).toBeTruthy()
    await action.onSelect()
    await flushPromises()
    expect(apiMocks.getBill).toHaveBeenCalledWith(paid.id)
    expect(wrapper.vm.ordinaryRefundVisible).toBe(true)
    expect(wrapper.vm.ordinaryRefundForm.payment_id).toBe(501)
    expect(wrapper.vm.ordinaryRefundForm.amount).toBe(30)
    // 微信收的默认微信退；只有一笔能退时直接写出来，不让人再选
    expect(wrapper.vm.ordinaryRefundForm.pay_method).toBe('wechat')
    expect(wrapper.find('[data-test="refund-only-payment"]').text()).toContain('最多可退 ¥30.00')

    // 多敲一个 0：不悄悄夹成全部可退，错误写在金额框上，不提交
    wrapper.vm.ordinaryRefundForm.amount = 300
    await wrapper.vm.submitOrdinaryRefund()
    expect(apiMocks.refundPayment).not.toHaveBeenCalled()
    expect(wrapper.vm.ordinaryRefundAmountError).toBe('这笔收款最多还能退 ¥30.00')

    // 钱往外走先复述，取消就不退
    wrapper.vm.ordinaryRefundForm.amount = 20
    wrapper.vm.ordinaryRefundForm.effect = 'discount'
    confirmAction.mockResolvedValueOnce(false)
    await wrapper.vm.submitOrdinaryRefund()
    expect(confirmAction).toHaveBeenLastCalledWith(expect.stringContaining('¥20.00'), expect.objectContaining({ title: '确认退款', tone: 'danger' }))
    expect(apiMocks.refundPayment).not.toHaveBeenCalled()

    await wrapper.vm.submitOrdinaryRefund()
    expect(apiMocks.refundPayment).toHaveBeenCalledWith(42, 501, expect.objectContaining({
      amount: 20,
      effect: 'discount',
      pay_method: 'wechat',
      idempotency_key: expect.stringContaining('ordinary-refund-42-501-'),
    }))
    expect(messages.success).toHaveBeenCalledWith('已退 ¥20.00，应收同步减少')
    wrapper.unmount()
  })

  it('房管员看不到普通退款入口，且没有请求账单收款详情', async () => {
    const paid = { ...rent, amount_received: 80, status: 'partial', effective_status: 'partial' }
    apiMocks.listBills.mockResolvedValue({ items: [paid], total: 1, summary: {} })
    const wrapper = mountList()
    await flushPromises()
    expect(wrapper.findAll('button').some((item) => item.text() === '退款')).toBe(false)
    expect(apiMocks.getBill).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})

describe('BillList 收据撤销与重签', () => {
  it('管理员在收据弹窗里重新出一张、作废链接；行上不再挂这两个按钮', async () => {
    userMock.isAdmin = true
    const paid = { ...rent, amount_received: 100, status: 'partial', effective_status: 'partial' }
    apiMocks.listBills.mockResolvedValue({ items: [paid], total: 1, summary: {} })
    apiMocks.createReceipt.mockResolvedValue({ code: 'old-code' })
    apiMocks.listReceiptStatus.mockResolvedValue([])
    apiMocks.reissueReceipt.mockResolvedValue({ old_code: 'old-code', code: 'new-code', revoked: true })
    apiMocks.revokeReceipt.mockResolvedValue({ code: 'new-code', revoked: true })
    const wrapper = mountList()
    await flushPromises()

    const share = wrapper.findAll('button').find((item) => item.text() === '收据')
    expect(share).toBeTruthy()
    await share.trigger('click')
    await flushPromises()
    expect(wrapper.vm.receiptCodeFor(paid.id)).toBe('old-code')
    expect(wrapper.findAll('button').some((item) => ['重签收据', '撤销收据'].includes(item.text()))).toBe(false)

    const dialog = wrapper.findComponent({ name: 'ReceiptShareDialog' })
    expect(dialog.vm.$attrs.manageable).toBe(true)
    dialog.vm.$emit('reissue')
    await flushPromises()
    expect(apiMocks.reissueReceipt).toHaveBeenCalledWith(paid.id, expect.objectContaining({ code: 'old-code' }))
    expect(wrapper.vm.receiptCodeFor(paid.id)).toBe('new-code')

    dialog.vm.$emit('revoke')
    await flushPromises()
    expect(confirmAction).toHaveBeenLastCalledWith(expect.stringContaining('不能恢复'), expect.objectContaining({ confirmLabel: '作废链接', tone: 'danger' }))
    expect(apiMocks.revokeReceipt).toHaveBeenCalledWith('new-code', expect.any(Object))
    expect(wrapper.vm.receiptCodeFor(paid.id)).toBe('')
    wrapper.unmount()
  })

  it('整单收据签发后又收过钱：照给现有链接并说明已过时；重签（会作废旧链接）由管理员自己点，不替人做', async () => {
    const paid = { ...rent, amount_received: 1200, status: 'paid', effective_status: 'paid' }
    apiMocks.listBills.mockResolvedValue({ items: [paid], total: 1, summary: {} })
    apiMocks.listReceiptStatus.mockResolvedValue([{ code: 'old-code', payment_id: null, active: true, stale: true }])
    apiMocks.reissueReceipt.mockResolvedValue({ old_code: 'old-code', code: 'fresh-code', revoked: true })

    const staff = mountList()
    await flushPromises()
    await staff.findAll('button').find((item) => item.text() === '收据').trigger('click')
    await flushPromises()
    expect(apiMocks.reissueReceipt).not.toHaveBeenCalled()
    expect(staff.vm.receiptCode).toBe('old-code')
    expect(staff.vm.receiptHint).toContain('请让管理员重新签发')
    staff.unmount()

    userMock.isAdmin = true
    const admin = mountList()
    await flushPromises()
    await admin.findAll('button').find((item) => item.text() === '收据').trigger('click')
    await flushPromises()
    expect(apiMocks.reissueReceipt).not.toHaveBeenCalled()
    expect(admin.vm.receiptCode).toBe('old-code')
    expect(admin.vm.receiptHint).toContain('重新出一张')
    admin.unmount()
  })

  it('只剩被撤销的收据：管理员直接重签，房管员被告知找管理员，不去撞 409', async () => {
    const paid = { ...rent, amount_received: 1200, status: 'paid', effective_status: 'paid' }
    apiMocks.listBills.mockResolvedValue({ items: [paid], total: 1, summary: {} })
    apiMocks.listReceiptStatus.mockResolvedValue([{ code: 'gone', payment_id: null, active: false, stale: false }])
    apiMocks.reissueReceipt.mockResolvedValue({ old_code: 'gone', code: 'again', revoked: true })

    const staff = mountList()
    await flushPromises()
    await staff.findAll('button').find((item) => item.text() === '收据').trigger('click')
    await flushPromises()
    expect(apiMocks.createReceipt).not.toHaveBeenCalled()
    expect(messages.warning).toHaveBeenCalledWith('这张账单的收据被管理员撤销了，请联系管理员重新签发')
    staff.unmount()

    userMock.isAdmin = true
    const admin = mountList()
    await flushPromises()
    await admin.findAll('button').find((item) => item.text() === '收据').trigger('click')
    await flushPromises()
    expect(apiMocks.createReceipt).not.toHaveBeenCalled()
    expect(apiMocks.reissueReceipt).toHaveBeenCalledWith(paid.id, expect.not.objectContaining({ code: expect.anything() }))
    expect(admin.vm.receiptCode).toBe('again')
    admin.unmount()
  })

  it('刷新后先查询收据状态，已有整单收据时不重复签发', async () => {
    userMock.isAdmin = true
    const paid = { ...rent, amount_received: 100, status: 'partial', effective_status: 'partial' }
    apiMocks.listBills.mockResolvedValue({ items: [paid], total: 1, summary: {} })
    apiMocks.listReceiptStatus.mockResolvedValue([{ id: 10, code: 'existing-code', active: true, payment_id: null }])
    const wrapper = mountList()
    await flushPromises()
    await wrapper.findAll('button').find((item) => item.text() === '收据').trigger('click')
    await flushPromises()
    expect(apiMocks.listReceiptStatus).toHaveBeenCalledWith(paid.id)
    expect(apiMocks.createReceipt).not.toHaveBeenCalled()
    expect(wrapper.vm.receiptCodeFor(paid.id)).toBe('existing-code')
    wrapper.unmount()
  })
})

describe('BillList 调整账单（D2 / D4）与多缴说明', () => {
  const partialRent = { ...rent, id: 43, amount_due: 1000, amount_received: 600, status: 'partial', effective_status: 'partial' }
  const depositBill = { ...rent, id: 44, type: 'deposit', type_label: '押金', amount_due: 1000, amount_received: 300, status: 'partial', effective_status: 'partial', amount_edit: 'admin' }
  const overpaidRent = { ...rent, id: 45, amount_due: 357.14, amount_received: 1000, status: 'paid', effective_status: 'paid', amount_edit: 'none', detail: { rent: 357.14, overpaid_out: 642.86 } }
  const listWith = (rows) => apiMocks.listBills.mockResolvedValue({
    items: rows, total: rows.length,
    summary: { status_counts: {}, income_due: 0, income_received: 0, income_remaining: 0, deposit_received: 0, refund_due: 0, refund_received: 0, refund_remaining: 0 },
  })
  const adjustCount = (wrapper) => wrapper.findAll('button').filter((button) => button.text() === '调整').length

  it('D2：部分已收的经营账单可改额；押金类与押金退还单的金额只有管理员可改（应缴日 / 备注人人可改）', async () => {
    listWith([partialRent, depositBill, refund])
    let wrapper = mountList()
    await flushPromises()
    expect(adjustCount(wrapper)).toBe(6) // 未作废的单都能打开调整（C-11）
    expect([partialRent, depositBill, refund].map((row) => wrapper.vm.canEditAmount(row))).toEqual([true, false, false])
    wrapper.unmount()
    userMock.isAdmin = true
    wrapper = mountList()
    await flushPromises()
    expect([partialRent, depositBill, refund].map((row) => wrapper.vm.canEditAmount(row))).toEqual([true, true, true])
    wrapper.unmount()
  })

  it('C-11：已结清的单也能打开调整改备注，金额锁定并说明原因', async () => {
    const paidRent = { ...rent, id: 48, amount_received: 1200, status: 'paid', effective_status: 'paid', amount_edit: 'none' }
    listWith([paidRent])
    apiMocks.updateBill.mockResolvedValue({ id: 48 })
    const wrapper = mountList()
    await flushPromises()
    expect(adjustCount(wrapper)).toBe(2)
    wrapper.vm.openEdit(paidRent)
    await flushPromises()
    expect(wrapper.vm.editAmountLocked).toBe(true)
    expect(wrapper.find('[data-test="edit-hint"]').text()).toContain('已经收清，金额不能再改')
    // 说明和提示不再打架：金额锁着时只说能改什么
    expect(wrapper.vm.editDescription).toBe('这张单只能改应缴日和备注。')
    wrapper.vm.editForm.remark = '现金已交房东'
    await wrapper.vm.saveEdit()
    expect(apiMocks.updateBill).toHaveBeenCalledWith(48, expect.objectContaining({ remark: '现金已交房东', amount_due: 1200 }))
    wrapper.unmount()
  })

  it('D4：已结清但挂着追加扣款的押金退还单，管理员仍有调整入口（改高撤销扣款）；没挂扣款的已结清退还单没有', async () => {
    const settledWithDeduction = { ...refund, id: 46, amount_due: 0, amount_received: 0, status: 'paid', effective_status: 'paid', can_raise_settled_refund: true, amount_edit: 'admin' }
    const settledPlain = { ...refund, id: 47, amount_due: 500, amount_received: 500, status: 'paid', effective_status: 'paid', can_raise_settled_refund: false, amount_edit: 'none' }
    listWith([settledWithDeduction, settledPlain])
    userMock.isAdmin = true
    let wrapper = mountList()
    await flushPromises()
    // 只有挂着扣款的那张能改额；两张都能打开调整改备注
    expect([settledWithDeduction, settledPlain].map((row) => wrapper.vm.canEditAmount(row))).toEqual([true, false])
    wrapper.unmount()
    userMock.isAdmin = false
    wrapper = mountList()
    await flushPromises()
    expect([settledWithDeduction, settledPlain].map((row) => wrapper.vm.canEditAmount(row))).toEqual([false, false])
    wrapper.unmount()
  })

  it('D2：新应收低于已收时前端拦下并提示已收金额；等于已收提交并提示结清', async () => {
    listWith([partialRent])
    apiMocks.updateBill.mockResolvedValue({ id: 43 })
    const wrapper = mountList()
    await flushPromises()
    wrapper.vm.openEdit(partialRent)
    await flushPromises()
    expect(wrapper.find('[data-test="edit-hint"]').text()).toContain('等于已收即结清（抹零）')
    wrapper.vm.editForm.amount_due = 599.99
    await wrapper.vm.saveEdit()
    expect(apiMocks.updateBill).not.toHaveBeenCalled()
    // 错误写在金额框上，不只是一条提示
    expect(wrapper.vm.editAmountError).toBe('新应收不能低于已收金额 ¥600.00；等于已收即结清（抹零）')

    wrapper.vm.editForm.amount_due = 600
    await wrapper.vm.saveEdit()
    expect(apiMocks.updateBill).toHaveBeenCalledWith(43, expect.objectContaining({ amount_due: 600 }))
    expect(messages.success).toHaveBeenCalledWith('已调整，账单按已收金额结清')
    wrapper.unmount()
  })

  it('D4：管理员改低押金退还单先确认差额转收入，成功后提示追加扣款单号与金额', async () => {
    userMock.isAdmin = true
    const { confirmAction } = await import('../services/feedback')
    listWith([refund])
    apiMocks.updateBill.mockResolvedValue({ id: 41, deduction_bill: { bill_id: 99, bill_no: 'ZD-PC-99', amount: 120 } })
    const wrapper = mountList()
    await flushPromises()
    wrapper.vm.openEdit(refund)
    await flushPromises()
    expect(wrapper.find('[data-test="edit-hint"]').text()).toContain('改低的差额将生成一张「退租后追加扣款」并计入收入')
    wrapper.vm.editForm.amount_due = 380
    await wrapper.vm.saveEdit()
    expect(confirmAction).toHaveBeenCalledWith(expect.stringContaining('差额 ¥120.00 将生成一张「退租后追加扣款」'), expect.any(Object))
    expect(apiMocks.updateBill).toHaveBeenCalledWith(41, expect.objectContaining({ amount_due: 380 }))
    expect(messages.success).toHaveBeenCalledWith('已调整，已生成退租后追加扣款 ZD-PC-99（¥120.00），计入收入')
    wrapper.unmount()
  })

  it('押金退还单：管理员可改成 0（全部扣下），且列表里不显示作废按钮', async () => {
    userMock.isAdmin = true
    const { confirmAction } = await import('../services/feedback')
    confirmAction.mockResolvedValue(true)
    listWith([refund])
    apiMocks.updateBill.mockResolvedValue({ id: 41, deduction_bill: { bill_id: 99, bill_no: 'ZD-PC-99', amount: 500 } })
    const wrapper = mountList()
    await flushPromises()
    const voidButtons = wrapper.findAll('button').filter((b) => b.text() === '作废')
    expect(voidButtons).toHaveLength(0)
    wrapper.vm.openEdit(refund)
    await flushPromises()
    wrapper.vm.editForm.amount_due = 0
    await wrapper.vm.saveEdit()
    expect(apiMocks.updateBill).toHaveBeenCalledWith(41, expect.objectContaining({ amount_due: 0 }))
    wrapper.unmount()
  })

  it('U-11：出账结果里有被跳过的合同时，结果留在弹窗里列出合同号与原因', async () => {
    userMock.isAdmin = true
    listWith([])
    apiMocks.generateBills.mockResolvedValue({
      period: '2026-09', created_count: 3,
      skipped_count: 1, skipped: [{ lease_no: 'HT-9', reason: '应收 120000000.00 超过单张账单金额上限 99999999.99，已跳过，请核对租金与读数' }],
    })
    const wrapper = mountList()
    await flushPromises()
    wrapper.vm.openGenerate()
    wrapper.vm.genPeriod = '2026-09'
    await wrapper.vm.doGenerate()
    await flushPromises()
    expect(messages.success).toHaveBeenCalledWith('已生成 3 张账单')
    // 跳过的名单不靠 5 秒就消失的提示：弹窗不关，结果写在里面
    expect(wrapper.vm.genVisible).toBe(true)
    const result = wrapper.find('[data-test="gen-result"]').text()
    expect(result).toContain('新出了 3 张账单')
    expect(result).toContain('HT-9')
    expect(result).toContain('超过单张账单金额上限')

    // 一张都没新出：直接说之前都出过了，不写「共 0 笔」
    apiMocks.generateBills.mockResolvedValue({ period: '2026-09', created_count: 0, skipped: [] })
    wrapper.vm.openGenerate()
    wrapper.vm.genPeriod = '2026-09'
    await wrapper.vm.doGenerate()
    await flushPromises()
    expect(wrapper.find('[data-test="gen-result"]').text()).toContain('之前都出过了')
    wrapper.unmount()
  })

  it('提交出账前会校验 PeriodInput 的草稿，不会按上一次有效账期出账', async () => {
    userMock.isAdmin = true
    listWith([])
    const wrapper = mountList()
    await flushPromises()
    wrapper.vm.openGenerate()
    await flushPromises()

    const periodInput = wrapper.findAllComponents({ name: 'PeriodInput' }).at(-1)
    const input = periodInput.findComponent({ name: 'Input' })
    input.vm.$emit('update:modelValue', '下个月')
    await wrapper.vm.doGenerate()

    expect(apiMocks.generateBills).not.toHaveBeenCalled()
    expect(messages.warning).toHaveBeenCalledWith('请写年和月，例如 2026-09，或点右边的日历选')
    wrapper.unmount()
  })

  it('D4：管理员改高押金退还单，提示被撤销的追加扣款单号', async () => {
    userMock.isAdmin = true
    listWith([refund])
    apiMocks.updateBill.mockResolvedValue({ id: 41, deduction_bill: null, undone_bills: ['ZD-PC-98', 'ZD-PC-99'] })
    const wrapper = mountList()
    await flushPromises()
    wrapper.vm.openEdit(refund)
    await flushPromises()
    wrapper.vm.editForm.amount_due = 520
    await wrapper.vm.saveEdit()
    expect(messages.success).toHaveBeenCalledWith('已调整，已撤销追加扣款 ZD-PC-98、ZD-PC-99（冲回收入与押金抵扣）')
    wrapper.unmount()
  })

  it('D4：取消确认不提交；改高不弹确认（超限由后端报错并直接显示）', async () => {
    userMock.isAdmin = true
    const { confirmAction } = await import('../services/feedback')
    listWith([refund])
    const wrapper = mountList()
    await flushPromises()
    wrapper.vm.openEdit(refund)
    confirmAction.mockResolvedValueOnce(false)
    wrapper.vm.editForm.amount_due = 300
    await wrapper.vm.saveEdit()
    expect(apiMocks.updateBill).not.toHaveBeenCalled()

    confirmAction.mockClear()
    apiMocks.updateBill.mockRejectedValueOnce({ code: 400, error: 'refund_raise_exceeds_settlement', message: '应退不能超过结算时算出的 500.00' })
    wrapper.vm.editForm.amount_due = 800
    await wrapper.vm.saveEdit().catch(() => {})
    expect(confirmAction).not.toHaveBeenCalled()
    expect(apiMocks.updateBill).toHaveBeenCalledWith(41, expect.objectContaining({ amount_due: 800 }))
    expect(wrapper.vm.editSaving).toBe(false)
    expect(wrapper.vm.editVisible).toBe(true)
    wrapper.unmount()
  })

  it('月中退租后已收 > 应收的单：待收 0，并说明多缴已随押金退还/抵扣欠款', async () => {
    listWith([overpaidRent])
    const wrapper = mountList()
    await flushPromises()
    const notes = wrapper.findAll('[data-test="overpaid-note"]').map((node) => node.text())
    expect(notes.length).toBeGreaterThan(0)
    expect(notes[0]).toBe('多缴 ¥642.86，已随押金退还/抵扣欠款')
    const mobileDue = wrapper.findAll('.bill-card-amounts .cell').find((cell) => cell.text().startsWith('待收'))
    expect(mobileDue.text()).toContain('¥0.00')
    expect(wrapper.text()).not.toContain('−¥642.86')
    wrapper.unmount()
  })
})

describe('BillList 展示与异步操作护栏', () => {
  it('收款后下一笔只取当前列表中后续未结清的普通账单', async () => {
    apiMocks.listBills.mockResolvedValue({
      items: [rent, { ...rent, id: 43, status: 'paid' }, refund, { ...rent, id: 44, status: 'partial', amount_received: 200 }],
      total: 4, summary: { status_counts: {} },
    })
    const wrapper = mountList()
    await flushPromises()
    wrapper.vm.openPay(42)
    expect(wrapper.vm.payNextId).toBe(44)
    wrapper.vm.openPay(44)
    expect(wrapper.vm.payNextId).toBeNull()
    wrapper.unmount()
  })

  it('从抄表返回的账单深链重新打开收款弹窗，并保留房间和账期', async () => {
    routeMock.query = { period: '2026-10', room_id: '2', pay_bill_id: '42' }
    const wrapper = mountList()
    await flushPromises()
    expect(wrapper.vm.query.period).toBe('2026-10')
    expect(wrapper.vm.query.room_id).toBe(2)
    expect(wrapper.vm.payTarget).toBe(42)
    expect(wrapper.vm.payVisible).toBe(true)
    // 打开后从地址栏拿掉 pay_bill_id：按返回、刷新不会对已收清的单再弹一次；别的筛选留着
    expect(routerMock.replace).toHaveBeenCalledWith({ query: { period: '2026-10', room_id: '2' } })
    wrapper.unmount()
  })

  it('列表自己把筛选写回地址栏时不重查、不回第一页；别处改了地址栏才按它重查', async () => {
    const wrapper = mountList()
    await flushPromises()
    wrapper.vm.query.page = 3
    await wrapper.vm.load()
    const calls = apiMocks.listBills.mock.calls.length
    // 模拟 syncRoute 写回的地址：值和当前查询一样
    routeMock.query = { page: '3' }
    await flushPromises()
    expect(apiMocks.listBills.mock.calls.length).toBe(calls)
    expect(wrapper.vm.query.page).toBe(3)
    // 命令面板跳来一个新状态：按它查、回第一页
    routeMock.query = { status: 'overdue' }
    await flushPromises()
    expect(apiMocks.listBills).toHaveBeenLastCalledWith(expect.objectContaining({ status: 'overdue', page: 1 }), { silent: true })
    wrapper.unmount()
  })

  it('登记押金退还先复述退给谁多少，登记后直接给退款收据', async () => {
    userMock.isAdmin = true
    apiMocks.refundBill.mockResolvedValue({ bill: { ...refund, amount_received: 500 }, payment: { id: 77, amount: 500 } })
    apiMocks.createReceipt.mockResolvedValue({ code: 'refund-rcpt' })
    const wrapper = mountList()
    await flushPromises()
    wrapper.vm.openRefund(refund)
    await flushPromises()
    confirmAction.mockResolvedValueOnce(false)
    await wrapper.vm.submitRefund()
    expect(confirmAction).toHaveBeenLastCalledWith(expect.stringContaining('张三'), expect.objectContaining({ title: '确认已退押金', tone: 'danger' }))
    expect(apiMocks.refundBill).not.toHaveBeenCalled()
    await wrapper.vm.submitRefund()
    await flushPromises()
    expect(apiMocks.refundBill).toHaveBeenCalledWith(41, expect.objectContaining({ amount: 500 }))
    expect(apiMocks.createReceipt).toHaveBeenCalledWith(41, 77)
    expect(wrapper.vm.receiptCode).toBe('refund-rcpt')
    expect(wrapper.vm.receiptVisible).toBe(true)
    wrapper.unmount()
  })

  it('搜索框确认中文候选词不查询，普通 Enter 才查询', async () => {
    const wrapper = mountList()
    await flushPromises()
    const search = wrapper.find('input[aria-label="搜索账单"]')
    const initialCalls = apiMocks.listBills.mock.calls.length
    await search.trigger('keydown', { key: 'Enter', isComposing: true })
    await search.trigger('keydown', { key: 'Enter', keyCode: 229 })
    expect(apiMocks.listBills.mock.calls.length).toBe(initialCalls)
    await search.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(apiMocks.listBills.mock.calls.length).toBe(initialCalls + 1)
    wrapper.unmount()
  })

  it('正常待收保持普通金额，逾期余额才用危险色', async () => {
    apiMocks.listBills.mockResolvedValue({ items: [rent, { ...rent, id: 43, effective_status: 'overdue' }], total: 2, summary: { status_counts: {} } })
    const wrapper = mountList()
    await flushPromises()
    expect(wrapper.findAll('.bill-card-amounts .cell:last-child .amount-value').map((node) => node.classes())).toEqual([
      expect.arrayContaining(['tone-default']),
      expect.arrayContaining(['tone-bad']),
    ])
    wrapper.unmount()
  })

  it('账单核心列保留识别与余额，费用分项按需展开且不在页面重算', async () => {
    apiMocks.listBills.mockResolvedValue({
      items: [{ ...rent, charge_lines: [{ code: 'rent', label: '租金', amount: 1200 }, { code: 'water', label: '水费', amount: 15 }] }],
      total: 1,
      summary: { status_counts: {}, income_due: 1200, income_received: 0, income_remaining: 1200 },
    })
    const wrapper = mountList()
    await flushPromises()

    expect(wrapper.text()).toContain('南门院')
    expect(wrapper.text()).toContain(rent.bill_no)
    expect(wrapper.text()).toContain('¥1,200.00')

    expect(wrapper.findAll('.charge-breakdown')).toHaveLength(0)
    const detailsButton = wrapper.findAll('button').find((button) => button.text() === '费用明细')
    expect(detailsButton).toBeTruthy()
    await detailsButton.trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.findAll('.charge-breakdown').length).toBeGreaterThan(0)
    expect(wrapper.text()).toContain('水费')
    // 桌面上费用明细进抽屉，不在行里展开（展开会把一行撑成三四行高）
    const drawer = wrapper.find('[role="dialog"]')
    expect(drawer.find('[data-test="bill-drawer"]').exists()).toBe(true)
    expect(drawer.attributes('aria-label')).toBe(`账单 ${rent.bill_no}`)
    expect(drawer.findAll('.charge-breakdown')).toHaveLength(1)
    wrapper.unmount()
  })

  it('单据号复制失败只提示失败，不误报成功', async () => {
    const originalExecCommand = document.execCommand
    const execCommand = vi.fn(() => false)
    Object.defineProperty(document, 'execCommand', { configurable: true, value: execCommand })
    try {
      const wrapper = mountList()
      await flushPromises()
      await wrapper.vm.copyBillNo(rent)
      expect(execCommand).toHaveBeenCalledWith('copy')
      expect(messages.warning).toHaveBeenCalledWith('复制失败，请手动选择单据号复制')
      expect(messages.success).not.toHaveBeenCalledWith('单据号已复制')
      wrapper.unmount()
    } finally {
      Object.defineProperty(document, 'execCommand', { configurable: true, value: originalExecCommand })
    }
  })

  it('收据请求按账单同步防重，失败后恢复可重试', async () => {
    const row = { ...rent, status: 'partial', effective_status: 'partial', amount_received: 300 }
    apiMocks.listBills.mockResolvedValue({ items: [row], total: 1, summary: { status_counts: {} } })
    const pending = deferred()
    apiMocks.createReceipt.mockReturnValue(pending.promise)
    const wrapper = mountList()
    await flushPromises()

    const first = wrapper.vm.shareReceipt(row)
    const second = wrapper.vm.shareReceipt(row)
    await flushPromises()
    expect(apiMocks.createReceipt).toHaveBeenCalledExactlyOnceWith(row.id)
    expect(wrapper.vm.receiptBusy(row.id)).toBe(true)
    pending.reject(new Error('网络错误'))
    await first
    await second
    expect(messages.error).toHaveBeenCalledWith('网络错误')
    expect(wrapper.vm.receiptBusy(row.id)).toBe(false)

    apiMocks.createReceipt.mockResolvedValueOnce({ code: 'receipt-retry' })
    await wrapper.vm.shareReceipt(row)
    expect(apiMocks.createReceipt).toHaveBeenCalledTimes(2)
    expect(wrapper.vm.receiptVisible).toBe(true)
    wrapper.unmount()
  })

  it('请求层已提示的收据错误不再重复弹出 Axios 英文错误', async () => {
    const row = { ...rent, status: 'partial', effective_status: 'partial', amount_received: 300 }
    apiMocks.listBills.mockResolvedValue({ items: [row], total: 1, summary: { status_counts: {} } })
    apiMocks.createReceipt.mockRejectedValueOnce(Object.assign(new Error('Request failed with status code 400'), { isAxiosError: true, __notified: true }))
    const wrapper = mountList()
    await flushPromises()

    await wrapper.vm.shareReceipt(row)
    expect(messages.error).not.toHaveBeenCalled()
    expect(wrapper.vm.receiptBusy(row.id)).toBe(false)
    wrapper.unmount()
  })

  it('离开页面后收据响应不再打开过时弹窗', async () => {
    const row = { ...rent, status: 'partial', effective_status: 'partial', amount_received: 300 }
    apiMocks.listBills.mockResolvedValue({ items: [row], total: 1, summary: { status_counts: {} } })
    const pending = deferred()
    apiMocks.createReceipt.mockReturnValue(pending.promise)
    const wrapper = mountList()
    await flushPromises()
    const request = wrapper.vm.shareReceipt(row)
    wrapper.unmount()
    pending.resolve({ code: 'stale-receipt' })
    await request
    expect(wrapper.vm.receiptVisible).toBe(false)
  })

  it('手机深链的活动筛选芯片始终可见，更多表单可折叠，搜索输入即搜', async () => {
    metaMock.courtyards = [{ id: 7, name: '南门院' }]
    routeMock.query = { status: 'refund_pending', period: '2026-08', courtyard_id: '7', room_id: '42', keyword: 'A103' }
    apiMocks.listBills.mockResolvedValue({ items: [{ ...rent, room_id: 42 }], total: 1, summary: { status_counts: {} } })
    const wrapper = mountList()
    await flushPromises()

    expect(wrapper.vm.mobileMoreVisible).toBe(false)
    expect(wrapper.find('.mobile-more-filters').exists()).toBe(false)
    expect(wrapper.find('.mobile-active-filters').text()).toContain('待退押金')
    expect(wrapper.find('.mobile-active-filters').text()).toContain('2026-08')
    expect(wrapper.find('.mobile-active-filters').text()).toContain('A103')
    expect(wrapper.vm.mobileBillTabs.map((tab) => tab.value)).toContain('refund_pending')

    const moreButton = wrapper.find('.mobile-filter-toolbar button')
    expect(moreButton.attributes('aria-expanded')).toBe('false')
    await moreButton.trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('.mobile-more-filters').exists()).toBe(true)
    expect(moreButton.attributes('aria-expanded')).toBe('true')
    const mobileKeyword = wrapper.find('.mobile-more-filters input[aria-label="搜索账单"]')
    expect(mobileKeyword.element.value).toBe('A103')
    await moreButton.trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('.mobile-more-filters').exists()).toBe(false)

    // 搜索输入即搜：不再有「待查询」这一层，停手一会儿就按新关键词查
    vi.useFakeTimers()
    wrapper.vm.query.keyword = 'draft-keyword'
    await wrapper.vm.$nextTick()
    expect(wrapper.find('.mobile-pending-filters').exists()).toBe(false)
    await vi.advanceTimersByTimeAsync(350)
    vi.useRealTimers()
    await flushPromises()
    expect(apiMocks.listBills).toHaveBeenLastCalledWith(expect.objectContaining({ keyword: 'draft-keyword', page: 1 }), { silent: true })
    expect(wrapper.find('.mobile-active-filters').text()).toContain('draft-keyword')

    await wrapper.find('.mobile-active-filters button[aria-label="清除状态筛选"]').trigger('click')
    await flushPromises()
    expect(wrapper.vm.query.status).toBe('')
    expect(wrapper.find('.mobile-more-filters').exists()).toBe(false)
    wrapper.unmount()
    metaMock.courtyards = []
  })
})

describe('BillList 账期月柱', () => {
  it('按接口返回的账期数渲染柱子，柱高是应收、填充是已收', async () => {
    apiMocks.getPeriodSummary.mockResolvedValue([
      { period: '2026-09', due: 1000, received: 400 },
      { period: '2026-10', due: 2000, received: 2000 },
    ])
    const wrapper = mount(BillList, { global: { stubs: uiStubs() } })
    await flushPromises()

    const bars = wrapper.findAll('.mb-col')
    expect(bars).toHaveLength(2)
    // 没有离群账期时按线性刻度：1000/2000 = 50%，2000/2000 = 100%
    expect(bars[0].find('.mb-stack').attributes('style')).toContain('height: 50%')
    expect(bars[1].find('.mb-stack').attributes('style')).toContain('height: 100%')
    // 填充按已收占应收的比例：400/1000 = 40%，2000/2000 = 100%
    expect(bars[0].find('.mb-fill').attributes('style')).toContain('height: 40%')
    expect(bars[1].find('.mb-fill').attributes('style')).toContain('height: 100%')
    // 没选账期时没有柱子是「选中」的：列表看的是全部账期，别标得像在看本月
    expect(wrapper.findAll('.mb-col.is-active')).toHaveLength(0)
    await bars[0].trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.mb-col.is-active').map((bar) => bar.text())).toEqual(['09'])
    // 再点一次回到全部账期
    await bars[0].trigger('click')
    await flushPromises()
    expect(wrapper.vm.query.period).toBe('')
    wrapper.unmount()
  })

  it('离群账期不会把其余账期的柱子压没：最小应收不到最大的 1/10 时换对数刻度', async () => {
    // 真实数据形态：9、10 两个账期是 1.5 亿 / 1.0 亿，前面十个月是几千到几万。
    // 线性刻度下 1.5 亿那根占满全高，其余全被压成 0.3%，图上只剩两根柱。
    apiMocks.getPeriodSummary.mockResolvedValue([
      { period: '2026-08', due: 48000, received: 48000 },
      { period: '2026-09', due: 150044958, received: 150026490 },
    ])
    const wrapper = mount(BillList, { global: { stubs: uiStubs() } })
    await flushPromises()

    const bars = wrapper.findAll('.mb-col')
    // 常规月在对数刻度下仍要有可见高度（线性刻度下只有 0.03%）
    const smallHeight = parseInt(bars[0].find('.mb-stack').attributes('style').match(/height:\s*(\d+)%/)[1], 10)
    expect(smallHeight).toBeGreaterThanOrEqual(50)
    // 离群月是满高
    expect(bars[1].find('.mb-stack').attributes('style')).toContain('height: 100%')
    wrapper.unmount()
  })

  it('应收相近的几个月按线性刻度，高低差看得出来', async () => {
    // 演示库的真实形态：7 ~ 11 月从 6,972 涨到 10,405，对数刻度下五根柱都在 95% 以上
    apiMocks.getPeriodSummary.mockResolvedValue([
      { period: '2026-07', due: 6972.58, received: 6972.58 },
      { period: '2026-11', due: 10405.8, received: 9133 },
    ])
    const wrapper = mount(BillList, { global: { stubs: uiStubs() } })
    await flushPromises()
    const bars = wrapper.findAll('.mb-col')
    expect(bars[0].find('.mb-stack').attributes('style')).toContain('height: 67%')
    expect(bars[1].find('.mb-stack').attributes('style')).toContain('height: 100%')
    wrapper.unmount()
  })

  it('网格列数跟着返回的账期数走，不写死 12 列', async () => {
    apiMocks.getPeriodSummary.mockResolvedValue([
      { period: '2026-09', due: 1000, received: 0 },
      { period: '2026-10', due: 1000, received: 0 },
      { period: '2026-11', due: 1000, received: 0 },
    ])
    const wrapper = mount(BillList, { global: { stubs: uiStubs() } })
    await flushPromises()

    expect(wrapper.find('.mb-row').attributes('style')).toContain('repeat(3, minmax(0, 1fr))')
    wrapper.unmount()
  })

  it('tooltip 写明是账期实收，与报表页的到账月口径区分开', async () => {
    apiMocks.getPeriodSummary.mockResolvedValue([{ period: '2026-10', due: 1000, received: 400 }])
    const wrapper = mount(BillList, { global: { stubs: uiStubs() } })
    await flushPromises()

    expect(wrapper.find('.mb-col').attributes('title')).toContain('账期实收')
    wrapper.unmount()
  })

  it('开头还没有账的月份不画，中间断开的月份照常留位', async () => {
    apiMocks.getPeriodSummary.mockResolvedValue([
      { period: '2026-06', due: 0, received: 0 },
      { period: '2026-07', due: 0, received: 0 },
      { period: '2026-08', due: 1000, received: 1000 },
      { period: '2026-09', due: 0, received: 0 },
      { period: '2026-10', due: 1000, received: 0 },
    ])
    const wrapper = mount(BillList, { global: { stubs: uiStubs() } })
    await flushPromises()

    expect(wrapper.findAll('.mb-label').map((n) => n.text())).toEqual(['08', '09', '10'])
    expect(wrapper.find('.mb-row').attributes('style')).toContain('repeat(3, minmax(0, 1fr))')
    wrapper.unmount()
  })

  it('全是空月时不渲染月柱', async () => {
    apiMocks.getPeriodSummary.mockResolvedValue([{ period: '2026-09', due: 0, received: 0 }, { period: '2026-10', due: 0, received: 0 }])
    const wrapper = mount(BillList, { global: { stubs: uiStubs() } })
    await flushPromises()

    expect(wrapper.find('.month-bars').exists()).toBe(false)
    wrapper.unmount()
  })

  it('月柱默认收起（手机上生效），点展开切换状态', async () => {
    apiMocks.getPeriodSummary.mockResolvedValue([{ period: '2026-10', due: 1000, received: 400 }])
    const wrapper = mount(BillList, { global: { stubs: uiStubs() } })
    await flushPromises()

    expect(wrapper.find('.month-bars').classes()).not.toContain('is-open')
    await wrapper.findAll('button').find((b) => b.text() === '展开').trigger('click')
    expect(wrapper.find('.month-bars').classes()).toContain('is-open')
    wrapper.unmount()
  })

  it('接口没有账期数据时不渲染月柱，不留一排空柱子', async () => {
    apiMocks.getPeriodSummary.mockResolvedValue([])
    const wrapper = mount(BillList, { global: { stubs: uiStubs() } })
    await flushPromises()

    expect(wrapper.find('.month-bars').exists()).toBe(false)
    wrapper.unmount()
  })

  it('前端不再自己封顶已收：封顶规则归后端，前端套一层 Math.min 就是重推规则（ADR-0008）', async () => {
    // 后端已逐单封好（received ≤ due 恒成立）。如果前端再封一次，
    // 后端哪天改口径（例如允许某类多缴计入账期实收），月柱会静默按旧规则截断。
    // 用 received > due 的数据验证：前端原样画，不截断。
    apiMocks.getPeriodSummary.mockResolvedValue([
      { period: '2026-10', due: 1000, received: 1500 },
    ])
    const wrapper = mount(BillList, { global: { stubs: uiStubs() } })
    await flushPromises()

    // 不截断成 100%，就是 150%
    expect(wrapper.find('.mb-fill').attributes('style')).toContain('height: 150%')
    wrapper.unmount()
  })
})
