import { beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick, reactive } from 'vue'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { deferred, noopStub } from '../test/nuxtUIStubs'
import { nuxtUIStubs } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({
  getLease: vi.fn(),
  createBill: vi.fn(),
  signFileUrl: vi.fn(),
  cancelLease: vi.fn(),
  updateLease: vi.fn(),
}))
const confirmAction = vi.hoisted(() => vi.fn())
const routeHolder = vi.hoisted(() => ({ value: null }))
const routerHolder = vi.hoisted(() => ({ value: null }))
const userMock = vi.hoisted(() => ({ isAdmin: true }))
const messages = vi.hoisted(() => ({ success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() }))

vi.mock('../api', () => apiMocks)
vi.mock('vue-router', () => ({
  useRoute: () => routeHolder.value,
  useRouter: () => routerHolder.value,
}))
vi.mock('../stores/user', () => ({ useUserStore: () => userMock }))
vi.mock('../stores/meta', () => ({
  useMetaStore: () => ({ limits: { importMaxMb: 2, moneyMax: 99999999.99, areaMax: 9999.99, readingMax: 9999999999.99 } }),
}))
vi.mock('../services/feedback', () => ({ notify: messages, confirmAction }))

const routeMock = reactive({ params: { id: 'A' } })
const routerMock = { push: vi.fn() }
routeHolder.value = routeMock
routerHolder.value = routerMock

const { default: LeaseDetail } = await import('./LeaseDetail.vue')

const bill = (overrides = {}) => ({
  id: 11,
  bill_no: 'ZD-11',
  type: 'rent',
  type_label: '租金',
  detail: { rent: 1200 },
  amount_due: 1200,
  amount_received: 0,
  paid_at: null,
  due_date: '2026-09-01',
  status: 'unpaid',
  is_refund: false,
  counts_as_income: true,
  ...overrides,
})

const leaseData = (id = 'A', bills = [], overrides = {}) => ({
  id,
  lease_no: `HT-${id}`,
  courtyard_name: '东院',
  room_no: '101',
  tenant_name: '张三',
  tenant_phone: '13800000001',
  start_date: '2026-09-01',
  end_date: '2027-08-31',
  rent_price: 1200,
  deposit: 1200,
  deposit_paid: 1200,
  payment_cycle: 'monthly',
  payment_cycle_label: '月付',
  payment_day: 1,
  status: 'active',
  contract_files: [],
  unpaid_amount: 0,
  bills,
  tenant: { name: '张三', phone: '13800000001', id_card_masked: '110***********1234', is_blacklist: false },
  ...overrides,
})

const mountView = (options = {}) => mount(LeaseDetail, {
  ...options,
  global: {
    mocks: { $router: routerMock },
    stubs: {
      ...nuxtUIStubs(),
      CheckoutDialog: noopStub('CheckoutDialog'),
      RenewDialog: noopStub('RenewDialog'),
      PaymentDrawer: noopStub('PaymentDrawer'),
    },
  },
})

beforeEach(() => {
  vi.clearAllMocks()
  routeMock.params.id = 'A'
  userMock.isAdmin = true
  apiMocks.getLease.mockResolvedValue(leaseData())
  apiMocks.createBill.mockReset()
  apiMocks.signFileUrl.mockResolvedValue('/signed/file')
})

describe('LeaseDetail 合同与账单操作', () => {
  it('路由从 A 切到 B 时重新获取，迟到的 A 响应不会覆盖 B', async () => {
    const lateA = deferred()
    apiMocks.getLease.mockReset()
    apiMocks.getLease.mockReturnValueOnce(lateA.promise).mockResolvedValueOnce(leaseData('B'))
    const wrapper = mountView()
    await flushPromises()

    routeMock.params.id = 'B'
    await flushPromises()
    expect(apiMocks.getLease).toHaveBeenNthCalledWith(2, 'B')
    expect(wrapper.vm.lease.id).toBe('B')

    lateA.resolve(leaseData('A'))
    await flushPromises()
    expect(wrapper.vm.lease.id).toBe('B')
  })

  it('管理员退款单只导航账单页，不打开 PaymentDrawer；房管员没有退款入口', async () => {
    const refund = bill({
      id: 41,
      bill_no: 'TK-41',
      type: 'deposit_refund',
      type_label: '押金退还',
      detail: { deposit_refund: 500 },
      amount_due: 500,
      is_refund: true,
      counts_as_income: false,
    })
    const rent = bill({ id: 42, bill_no: 'ZD-42' })
    apiMocks.getLease.mockResolvedValue(leaseData('A', [refund, rent]))
    const wrapper = mountView()
    await flushPromises()

    const refundButton = wrapper.findAll('button').find((button) => button.text() === '登记退款')
    expect(refundButton).toBeTruthy()
    await refundButton.trigger('click')
    await nextTick()
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/bills', query: { status: 'refund', keyword: 'TK-41' } })
    expect(wrapper.vm.payVisible).toBe(false)

    userMock.isAdmin = false
    const staffWrapper = mountView()
    await flushPromises()
    expect(staffWrapper.findAll('button').some((button) => button.text() === '登记退款')).toBe(false)
    const payButtons = staffWrapper.findAll('button').filter((button) => button.text() === '收款')
    expect(payButtons.length).toBeGreaterThan(0)
    await payButtons[0].trigger('click')
    expect(staffWrapper.vm.payTarget).toBe(42)
  })

  it('手工添加杂费重复点击只创建一张账单', async () => {
    const pending = deferred()
    apiMocks.createBill.mockReturnValue(pending.promise)
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.manualForm.amount_due = 50

    const first = wrapper.vm.saveManual()
    const second = wrapper.vm.saveManual()
    await flushPromises()
    expect(apiMocks.createBill).toHaveBeenCalledTimes(1)
    expect(apiMocks.createBill).toHaveBeenCalledWith(expect.objectContaining({ lease_id: 'A', amount_due: 50 }))

    pending.resolve({ id: 99 })
    await Promise.all([first, second])
  })

  it('保存成功后杂费表单清空：重开弹窗直接点保存不会再开一张同额账单', async () => {
    apiMocks.createBill.mockResolvedValue({ id: 99 })
    const wrapper = mountView()
    await flushPromises()

    wrapper.vm.manualVisible = true
    wrapper.vm.manualForm.amount_due = 500
    wrapper.vm.manualForm.remark = '换锁'
    await wrapper.vm.saveManual()
    await flushPromises()

    expect(apiMocks.createBill).toHaveBeenCalledTimes(1)
    expect(wrapper.vm.manualForm.amount_due).toBeNull()
    expect(wrapper.vm.manualForm.remark).toBe('')

    // 重开弹窗：不重填就点保存，只会被「请填写金额」拦下，不会再建一张账单
    wrapper.vm.manualVisible = true
    await wrapper.vm.saveManual()
    expect(apiMocks.createBill).toHaveBeenCalledTimes(1)
    expect(messages.warning).toHaveBeenCalledWith('请填写金额')
  })

  it('切换合同时清掉上一份合同残留的杂费表单', async () => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.manualForm.amount_due = 500
    wrapper.vm.manualForm.remark = '上一份合同的备注'

    routeMock.params.id = 'B'
    apiMocks.getLease.mockResolvedValue(leaseData('B'))
    await flushPromises()

    expect(wrapper.vm.manualForm.amount_due).toBeNull()
    expect(wrapper.vm.manualForm.remark).toBe('')
  })

  it('杂费保存失败时保持弹窗打开，loading 复位且不再弹成功', async () => {
    apiMocks.createBill.mockRejectedValueOnce(new Error('boom'))
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.manualVisible = true
    wrapper.vm.manualForm.amount_due = 50

    await expect(wrapper.vm.saveManual()).resolves.toBeUndefined()
    expect(messages.success).not.toHaveBeenCalled()
    // 失败时不关弹窗：房管员填的金额还在，改完可以直接重试
    expect(wrapper.vm.manualVisible).toBe(true)
    expect(wrapper.vm.manualSaving).toBe(false)
  })

  it('月付合同仍显示每月交租', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('月付 · 每月 1 日交租')
  })

  it('待收费用排除押金、退款和作废账单', async () => {
    apiMocks.getLease.mockResolvedValue(leaseData('A', [
      bill({ id: 51, amount_due: 800, counts_as_income: true, status: 'unpaid' }),
      bill({ id: 52, type: 'deposit', type_label: '押金', amount_due: 1200, counts_as_income: false }),
      bill({ id: 53, type: 'deposit_refund', type_label: '押金退还', amount_due: 300, counts_as_income: false, is_refund: true }),
      bill({ id: 54, amount_due: 400, counts_as_income: true, status: 'voided' }),
    ]))
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.vm.currentDue).toBe(800)
    expect(wrapper.text()).toContain('待收费用')
    expect(wrapper.text()).toContain('本合同未结清经营费用，押金单列')
  })

  it('动态只描述真实已收经营账单，并使用 paid_at', async () => {
    apiMocks.getLease.mockResolvedValue(leaseData('A', [
      bill({ id: 61, type: 'deposit', type_label: '押金', counts_as_income: false, status: 'paid', amount_received: 1200, paid_at: '2026-09-03T09:00:00' }),
      bill({ id: 62, type: 'rent', type_label: '租金', counts_as_income: true, status: 'paid', amount_received: 800, paid_at: '2026-09-05T12:30:00' }),
    ]))
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('已收经营账单')
    expect(wrapper.text()).toContain('租金 ZD-11')
    expect(wrapper.text()).toContain('¥800.00')
    expect(wrapper.text()).toContain('2026-09-05 12:30')
    expect(wrapper.text()).not.toContain('本期租金已支付')
  })

  it('条款、更多操作、档案与全部记录入口都有行为', async () => {
    const wrapper = mountView({ attachTo: document.body })
    await flushPromises()

    const tabs = wrapper.find('[role="group"][aria-label="合同详情分区"]')
    expect(tabs.exists()).toBe(true)
    expect(tabs.findAll('button').map((button) => button.attributes('aria-pressed'))).toEqual(['true', 'false', 'false'])

    await wrapper.findAll('button').find((button) => button.text() === '续约条款').trigger('click')
    expect(wrapper.vm.renewVisible).toBe(true)

    await wrapper.findAll('button').find((button) => button.text() === '查看档案').trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith('/tenants')

    const allRecords = wrapper.findAll('button').find((button) => button.text() === '全部记录')
    await allRecords.trigger('click')
    expect(wrapper.vm.activeTab).toBe('bills')

    const more = wrapper.find('button[aria-label="合同更多操作"]')
    await more.trigger('click')
    await flushPromises()
    const files = [...document.querySelectorAll('[role="menuitem"]')].find(item => item.textContent.trim() === '查看附件记录')
    expect(files).toBeTruthy()
    await new DOMWrapper(files).trigger('click')
    expect(wrapper.vm.activeTab).toBe('files')
    expect(wrapper.find('#lease-section-files').attributes('role')).toBeUndefined()
    wrapper.unmount()
  })

  it.each(['pending', 'terminated'])('状态 %s 时不提供续约入口', async status => {
    apiMocks.getLease.mockResolvedValue(leaseData('A', [], { status }))
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.findAll('button').some((button) => button.text() === '续约')).toBe(false)
    expect(wrapper.findAll('button').some((button) => button.text() === '续约条款')).toBe(false)
  })
})

describe('LeaseDetail 待生效合同与账单状态', () => {
  it('待生效合同只给「取消合同」，确认后调用取消接口并刷新详情', async () => {
    apiMocks.getLease.mockResolvedValue(leaseData('A', [], { status: 'pending' }))
    apiMocks.cancelLease.mockResolvedValue({})
    confirmAction.mockResolvedValue(true)
    const wrapper = mountView()
    await flushPromises()
    const texts = wrapper.findAll('button').map((button) => button.text())
    expect(texts).toContain('取消合同')
    expect(texts).not.toContain('办理退租')

    await wrapper.findAll('button').find((button) => button.text() === '取消合同').trigger('click')
    await flushPromises()
    expect(confirmAction).toHaveBeenCalledWith(expect.stringContaining('押金'), expect.objectContaining({ title: '取消合同' }))
    expect(apiMocks.cancelLease).toHaveBeenCalledWith('A')
    expect(apiMocks.getLease).toHaveBeenCalledTimes(2)
    expect(messages.success).toHaveBeenCalledWith('合同已取消，房间已释放')
  })

  it('履行中合同不显示取消入口', async () => {
    const wrapper = mountView()
    await flushPromises()
    const texts = wrapper.findAll('button').map((button) => button.text())
    expect(texts).toContain('办理退租')
    expect(texts).not.toContain('取消合同')
  })

  it('账单状态用逾期口径（effective_status），类型直接用后端 type_label', async () => {
    apiMocks.getLease.mockResolvedValue(leaseData('A', [
      bill({ status: 'unpaid', status_label: '待收', effective_status: 'overdue', effective_status_label: '逾期' }),
      bill({ id: 12, bill_no: 'TK-12', type: 'deposit_refund', type_label: '押金退还', is_refund: true, counts_as_income: false, status: 'unpaid', status_label: '待退', effective_status: 'unpaid', effective_status_label: '待退' }),
    ]))
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.selectTab('bills')
    await flushPromises()
    const rows = wrapper.findAll('#lease-section-bills tbody tr')
    expect(rows[0].text()).toContain('逾期')
    expect(rows[0].text()).not.toContain('待收')
    expect(rows[1].text()).toContain('押金退还')
    expect(rows[1].text()).toContain('待退')
  })
})

describe('LeaseDetail 电费押金与入住人数', () => {
  const withElectric = (overrides = {}) => leaseData('A', [], {
    electric_deposit: 300,
    electric_deposit_paid: 300,
    deposit_total_paid: 1500,
    adults: 2,
    children: 1,
    ...overrides,
  })

  it('押金区分列房屋押金与电费押金（约定 / 实收）并显示合计与退租说明', async () => {
    apiMocks.getLease.mockResolvedValue(withElectric({ electric_deposit_paid: 0, deposit_total_paid: 1200 }))
    const wrapper = mountView()
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('电费押金')
    expect(text).toContain('约定 ¥300.00')
    expect(wrapper.vm.electricDepositPaid).toBe(0)
    expect(wrapper.vm.depositTotalPaid).toBe(1200)
    expect(text).toContain('电费押金退租时与房屋押金一起结算退还，平时电费照常按表收')
    expect(text).toContain('大人 2 · 小孩 1')
    // 水价（元/吨）已退役，不再展示
    expect(text).not.toContain('/ 吨')
  })

  it('后端缺 deposit_total_paid 时按两笔实收定点相加', async () => {
    apiMocks.getLease.mockResolvedValue(withElectric({ deposit_paid: 1200.1, electric_deposit_paid: 300.2, deposit_total_paid: undefined }))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.vm.depositTotalPaid).toBe(1500.3)
  })

  it('老合同电费押金为 null 时显示「未设定（待补开）」，不显示 ¥0 或 NaN', async () => {
    apiMocks.getLease.mockResolvedValue(withElectric({ electric_deposit: null, electric_deposit_paid: 0, deposit_total_paid: 1200 }))
    const wrapper = mountView()
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('未设定（待补开）')
    expect(text).not.toContain('NaN')
    expect(text).not.toContain('约定 ¥0.00')
  })

  it('没有小孩的合同只显示大人数', async () => {
    apiMocks.getLease.mockResolvedValue(withElectric({ children: 0 }))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('大人 2')
    expect(wrapper.text()).not.toContain('小孩 0')
  })

  it('修改入住人数调用 PATCH 并刷新', async () => {
    apiMocks.getLease.mockResolvedValue(withElectric())
    apiMocks.updateLease.mockResolvedValue({})
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.vm.canEditOccupants).toBe(true)
    wrapper.vm.openOccupants()
    expect(wrapper.vm.occupantsDraft).toEqual({ adults: 2, children: 1 })
    wrapper.vm.occupantsDraft.adults = 3
    wrapper.vm.occupantsDraft.children = null
    await wrapper.vm.saveOccupants()
    expect(apiMocks.updateLease).toHaveBeenCalledWith('A', { adults: 3, children: 0 })
    expect(messages.success).toHaveBeenCalledWith('入住人数已更新')
    expect(apiMocks.getLease).toHaveBeenCalledTimes(2)
  })

  it('入住人数越界不提交', async () => {
    apiMocks.getLease.mockResolvedValue(withElectric())
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.openOccupants()
    for (const value of [0, 21, 1.5, null]) {
      wrapper.vm.occupantsDraft.adults = value
      await wrapper.vm.saveOccupants()
    }
    expect(messages.warning).toHaveBeenCalledWith('大人数需为 1-20 的整数')
    wrapper.vm.occupantsDraft.adults = 2
    wrapper.vm.occupantsDraft.children = 21
    await wrapper.vm.saveOccupants()
    expect(messages.warning).toHaveBeenCalledWith('小孩数需为 0-20 的整数')
    expect(apiMocks.updateLease).not.toHaveBeenCalled()
  })

  it('已退租合同不能修改入住人数', async () => {
    apiMocks.getLease.mockResolvedValue(withElectric({ status: 'terminated' }))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.vm.canEditOccupants).toBe(false)
    expect(wrapper.find('[aria-label="修改入住人数"]').exists()).toBe(false)
    await wrapper.vm.saveOccupants()
    expect(apiMocks.updateLease).not.toHaveBeenCalled()
  })
})

describe('LeaseDetail 欠款横幅（U-33）', () => {
  it('横幅把经营欠款与未收押金分开显示，经营欠款与「待收费用」一致', async () => {
    const rent = bill({ id: 51, amount_due: 1200, amount_received: 1000.1, status: 'partial' })
    const deposit = bill({ id: 52, type: 'deposit', type_label: '押金', amount_due: 1200, amount_received: 0, counts_as_income: false })
    const electric = bill({ id: 53, type: 'deposit', type_label: '电费押金', amount_due: 200, amount_received: 0, counts_as_income: false })
    const voided = bill({ id: 54, amount_due: 999, status: 'voided' })
    apiMocks.getLease.mockResolvedValue(leaseData('A', [rent, deposit, electric, voided], { unpaid_amount: 1599.9 }))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.vm.currentDue).toBe(199.9)
    expect(wrapper.vm.depositUnpaid).toBe(1400)
    const banner = wrapper.find('[data-test="unpaid-banner"]').text()
    expect(banner).toContain('经营欠款')
    expect(banner).toContain('¥199.90')
    expect(banner).toContain('未收押金')
    expect(banner).toContain('¥1,400.00')
    expect(banner).not.toContain('1,599.90')
  })

  it('只欠押金时横幅不出现「经营欠款」；都结清时不显示横幅', async () => {
    const deposit = bill({ id: 52, type: 'deposit', amount_due: 1200, counts_as_income: false })
    apiMocks.getLease.mockResolvedValue(leaseData('A', [deposit], { unpaid_amount: 1200 }))
    const wrapper = mountView()
    await flushPromises()
    const banner = wrapper.find('[data-test="unpaid-banner"]').text()
    expect(banner).not.toContain('经营欠款')
    expect(banner).toContain('未收押金')

    apiMocks.getLease.mockResolvedValue(leaseData('A', [bill({ amount_received: 1200, status: 'paid' })]))
    await wrapper.vm.load()
    await flushPromises()
    expect(wrapper.find('[data-test="unpaid-banner"]').exists()).toBe(false)
  })
})

describe('LeaseDetail 月中退租多缴', () => {
  it('已收 > 应收的已结清账单显示多缴说明，不计入经营欠款，不出现负数', async () => {
    const overpaid = bill({ id: 61, amount_due: 357.14, amount_received: 1000, status: 'paid', detail: { rent: 357.14, overpaid_out: 642.86 } })
    apiMocks.getLease.mockResolvedValue(leaseData('A', [overpaid], { status: 'terminated' }))
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.selectTab('bills')
    await flushPromises()
    expect(wrapper.vm.currentDue).toBe(0)
    expect(wrapper.find('[data-test="unpaid-banner"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="overpaid-note"]').text()).toBe('多缴 ¥642.86，已随押金退还/抵扣欠款')
    expect(wrapper.text()).not.toContain('−¥642.86')
  })
})
