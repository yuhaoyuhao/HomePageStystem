import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nuxtUIStubs } from '../test/nuxtUIStubs'

const messages = vi.hoisted(() => ({ success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() }))
vi.mock('../services/feedback', () => ({ notify: messages }))

const apiMocks = vi.hoisted(() => ({ checkoutLease: vi.fn(), previewCheckout: vi.fn(), listWaterCharges: vi.fn(), getRoomDetail: vi.fn() }))
vi.mock('../api', () => apiMocks)
const metaMock = vi.hoisted(() => ({ limits: { moneyMax: 99999999.99 } }))
vi.mock('../stores/meta', () => ({ useMetaStore: () => metaMock }))
const userMock = vi.hoisted(() => ({ isAdmin: true }))
vi.mock('../stores/user', () => ({ useUserStore: () => userMock }))
const routerMock = vi.hoisted(() => ({ push: vi.fn() }))
vi.mock('vue-router', () => ({ useRouter: () => routerMock }))

const { default: CheckoutDialog } = await import('./CheckoutDialog.vue')
const { money, todayStr } = await import('../utils/format')

const mountOptions = {
  global: { stubs: nuxtUIStubs() },
}

// 列表行：后端 _serialize 不传第三个参数时 deposit_paid 恒为 null
const listRow = {
  id: 7,
  tenant_name: '张三',
  courtyard_name: '东院',
  room_no: '101',
  deposit: 0,
  deposit_paid: null,
  unpaid_amount: 200,
}

const open = async (lease) => {
  const w = mount(CheckoutDialog, { ...mountOptions, props: { lease, modelValue: false } })
  await w.setProps({ modelValue: true })
  await flushPromises()
  return w
}

const settle = async (w, result) => {
  apiMocks.checkoutLease.mockResolvedValue(result)
  // 预览算完才能提交（算的时候按钮是「正在计算…」）
  await vi.advanceTimersByTimeAsync(500)
  await flushPromises()
  await w.findAll('button').find((b) => b.text() === '确认退租结算').trigger('click')
  await flushPromises()
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  userMock.isAdmin = true
  apiMocks.previewCheckout.mockResolvedValue(null)
  apiMocks.listWaterCharges.mockResolvedValue([])
  apiMocks.getRoomDetail.mockResolvedValue({ room: { last_electric_reading: { reading: 1234.5, reading_date: '2026-09-01' } } })
})
afterEach(() => { vi.useRealTimers() })

describe('CheckoutDialog 押金口径', () => {
  // 押金是实收口径：续约/接续链上合同数字与实收不同，
  // 直接显示 lease.deposit 就是按合同数字编造押金（deposit_settlement 的告警）。
  it('优先显示实收押金，不显示合同上的数字', async () => {
    const w = await open({ ...listRow, deposit: 0, deposit_paid: 3000 })
    expect(w.text()).toContain(`房屋 ${money(3000)}`)
    expect(w.text()).not.toContain(`房屋 ${money(0)}`)
    w.unmount()
  })

  it('实收押金存在时即使合同押金非 0 也用实收', async () => {
    const w = await open({ ...listRow, deposit: 1200, deposit_paid: 1000 })
    expect(w.text()).toContain(`房屋 ${money(1000)}`)
    expect(w.text()).not.toContain(`房屋 ${money(1200)}`)
    w.unmount()
  })

  // deposit_paid 为 null（列表接口现状）时回退合同值，弹窗不能空着或显示 0
  it('deposit_paid 为 null 时回退到合同押金', async () => {
    const w = await open({ ...listRow, deposit: 1200, deposit_paid: null })
    expect(w.text()).toContain(`房屋 ${money(1200)}`)
    w.unmount()
  })

  it('deposit_paid 为 0（确实没收押金）时显示 0 而不是回退', async () => {
    const w = await open({ ...listRow, deposit: 1200, deposit_paid: 0 })
    expect(w.text()).toContain(`房屋 ${money(0)}`)
    w.unmount()
  })
})

describe('CheckoutDialog 结算结果呈现', () => {
  it('多缴确实并入押金退还时才提示（refund > 0）', async () => {
    const w = await open(listRow)
    await settle(w, {
      lease_no: 'HT1',
      deposit: 2000,
      unpaid_total: 0,
      compensation: 0,
      overpaid: 500,
      refund: 2500,
      occupied_days: 30,
      prorated_rent: 0,
      bills_created: ['ZD1'],
    })
    // 多缴单独成行：押金 − 欠缴 − 赔偿 + 多缴 = 应退，卡片上能加得起来
    expect(w.find('[data-test="result-overpaid"]').text()).toContain('多缴（并入退还）')
    w.unmount()
  })

  // 押金 1000 / 欠缴 3000 / 多缴 500 → refund = -1500，后端 refund_plan 返回 None
  // 根本没生成押金退还单，多缴只是抵了欠缴。此时说这行话就是错的。
  it('净额为负时不再声称多缴已并入押金退还', async () => {
    const w = await open(listRow)
    await settle(w, {
      lease_no: 'HT2',
      deposit: 1000,
      unpaid_total: 3000,
      compensation: 0,
      overpaid: 500,
      refund: -1500,
      occupied_days: 30,
      prorated_rent: 0,
      bills_created: [],
      note: '押金不足以抵扣欠缴，租客还需另付 1500.00',
    })
    expect(w.text()).not.toContain('已并入押金退还')
    expect(w.find('[data-test="result-overpaid"]').text()).toContain('多缴（抵扣欠款）')
    // 后端的说明仍在，替代了前端那句不成立的断言
    expect(w.text()).toContain('押金不足以抵扣欠缴')
    w.unmount()
  })

  it('净额为 0（押金刚好抵平）时同样不提示并入退还', async () => {
    const w = await open(listRow)
    await settle(w, {
      lease_no: 'HT3',
      deposit: 1000,
      unpaid_total: 1500,
      compensation: 0,
      overpaid: 500,
      refund: 0,
      occupied_days: 30,
      prorated_rent: 0,
      bills_created: [],
    })
    expect(w.text()).not.toContain('已并入押金退还')
    expect(w.find('[data-test="result-overpaid"]').text()).toContain('多缴（抵扣欠款）')
    w.unmount()
  })

  it('多缴按后端字段单列并显示成功状态', async () => {
    const w = await open(listRow)
    await settle(w, {
      lease_no: 'HT4',
      deposit: 1000,
      unpaid_total: 0,
      compensation: 0,
      overpaid: 300,
      refund: 1300,
      occupied_days: 30,
      prorated_rent: 0,
      bills_created: [],
    })
    const overpaid = w.find('[data-test="result-overpaid"]')
    expect(overpaid).toBeTruthy()
    expect(overpaid.find('b').classes()).toContain('tone-ok')
    w.unmount()
  })

  it('结算明细卡明确展示押金、多缴、欠费、赔偿公式和退款待办', async () => {
    const w = await open(listRow)
    await settle(w, {
      lease_no: 'HT5',
      deposit: 1500,
      unpaid_total: 200,
      compensation: 100,
      overpaid: 50,
      refund: 1250,
      refund_bill_pending: true,
      occupied_days: 10,
      prorated_rent: 333.33,
      bills_created: ['ZD1'],
    })
    const formula = w.find('[data-test="settlement-formula"]')
    expect(formula.text()).toContain('实收押金 ¥1,500.00')
    expect(formula.text()).toContain('＋多缴 ¥50.00')
    expect(formula.text()).toContain('−欠费 ¥200.00')
    expect(formula.text()).toContain('−赔偿 ¥100.00')
    expect(formula.text()).toContain('＝应退 ¥1,250.00')
    // 管理员：说清楚下一步，并给「去登记退款」直达这份合同的待退还单
    expect(w.find('[data-test="refund-status"]').text()).toContain('去登记退款')
    expect(w.vm.nextStep.label).toBe('去登记退款')
    w.vm.goNext()
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/bills', query: { status: 'refund_pending', lease_id: 7 } })
    w.unmount()
  })

  it('房管员不被指去做登记退款（只有管理员能做），只说找管理员', async () => {
    userMock.isAdmin = false
    const w = await open(listRow)
    await settle(w, { lease_no: 'HT5', deposit: 1500, unpaid_total: 0, compensation: 0, overpaid: 0, refund: 1500, refund_bill_pending: true, occupied_days: 10, prorated_rent: 1, bills_created: [] })
    expect(w.find('[data-test="refund-status"]').text()).toContain('请管理员登记退款')
    expect(w.vm.nextStep).toBe(null)
    expect(w.find('[data-test="checkout-next"]').exists()).toBe(false)
    w.unmount()
  })

  it('负差额不伪造等号，预览和结果都说明确认后才抵扣并继续收差额', async () => {
    const w = await open(listRow)
    apiMocks.previewCheckout.mockResolvedValue({
      deposit: 1000, unpaid_total: 1500, compensation: 0, overpaid: 0, refund: -500,
      offset_bills: [], manual_offset_bills: [],
    })
    await vi.advanceTimersByTimeAsync(450)
    await flushPromises()
    expect(w.find('[data-test="settlement-formula"]').text()).toContain('结算差额 −¥500.00；需补缴 ¥500.00')
    expect(w.text()).toContain('确认退租后将用押金抵扣，差额仍需收取')
    apiMocks.checkoutLease.mockResolvedValue({
      lease_no: 'HT6', deposit: 1000, unpaid_total: 1500, compensation: 0, overpaid: 0, refund: -500,
      occupied_days: 10, prorated_rent: 333.33, bills_created: [],
    })
    await w.find('[data-test="checkout-submit"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-test="settlement-formula"]').text()).toContain('结算差额 −¥500.00；需补缴 ¥500.00')
    expect(w.find('[data-test="refund-status"]').text()).toContain('押金已优先抵扣欠费')
    w.unmount()
  })
})

describe('CheckoutDialog 电费押金与本月水费', () => {
  const detail = {
    ...listRow,
    deposit: 1200,
    deposit_paid: 1200,
    electric_deposit: 300,
    electric_deposit_paid: 300,
    deposit_total_paid: 1500,
    adults: 3,
    children: 1,
  }
  const result = {
    lease_no: 'HT9', deposit: 1500, electric_deposit: 300, unpaid_total: 100, compensation: 0,
    overpaid: 0, refund: 1400, occupied_days: 10, prorated_rent: 400, bills_created: [],
  }

  it('押金展示房屋押金 + 电费押金 + 合计', async () => {
    const w = await open(detail)
    expect(w.vm.depositTotalPaid).toBe(1500)
    expect(w.text()).toContain(money(1500))
    expect(w.text()).toContain(`房屋 ${money(1200)} + 电费 ${money(300)}`)
    w.unmount()
  })

  it('缺 deposit_total_paid 时定点相加兜底', async () => {
    const w = await open({ ...detail, deposit_paid: 1200.1, electric_deposit_paid: 300.2, deposit_total_paid: undefined })
    expect(w.vm.depositTotalPaid).toBe(1500.3)
    w.unmount()
  })

  it('默认按合同大人/小孩数录本月水费，提交 water_adults + water_children，不再提交 water_reading', async () => {
    const w = await open(detail)
    expect(w.vm.waterMode).toBe('persons')
    expect(w.vm.waterAdults).toBe(3)
    expect(w.vm.waterChildren).toBe(1)
    w.vm.form.electric_reading = 520
    await settle(w, result)
    const payload = apiMocks.checkoutLease.mock.calls[0][1]
    expect(payload).toEqual(expect.objectContaining({ water_adults: 3, water_children: 1, electric_reading: 520 }))
    expect(payload).not.toHaveProperty('water_reading')
    expect(payload).not.toHaveProperty('water_persons')
    expect(payload).not.toHaveProperty('water_amount')
    w.unmount()
  })

  it('按金额提交 water_amount', async () => {
    const w = await open(detail)
    await w.findAll('button').find((b) => b.text() === '按金额').trigger('click')
    const input = w.find('input[aria-label="本月水费金额（元）"]')
    await input.setValue('8.5')
    await settle(w, result)
    const payload = apiMocks.checkoutLease.mock.calls[0][1]
    expect(payload.water_amount).toBe(8.5)
    expect(payload).not.toHaveProperty('water_adults')
    expect(payload).not.toHaveProperty('water_children')
    w.unmount()
  })

  it('选「不另录」两个字段都不传', async () => {
    const w = await open(detail)
    await w.findAll('button').find((b) => b.text() === '不另录').trigger('click')
    await settle(w, result)
    const payload = apiMocks.checkoutLease.mock.calls[0][1]
    expect(payload).not.toHaveProperty('water_adults')
    expect(payload).not.toHaveProperty('water_amount')
    w.unmount()
  })

  it('改大人、小孩数后按改后的值提交；小孩清空按 0', async () => {
    const w = await open(detail)
    await w.find('input[aria-label="本月水费大人数"]').setValue('2')
    await w.find('input[aria-label="本月水费小孩数"]').setValue('')
    await settle(w, result)
    expect(apiMocks.checkoutLease.mock.calls[0][1]).toEqual(expect.objectContaining({ water_adults: 2, water_children: 0 }))
    w.unmount()
  })

  it('合同缺入住人数时默认不另录', async () => {
    const w = await open(listRow)
    expect(w.vm.waterMode).toBe('none')
    w.unmount()
  })

  it('人数非法或金额为空时提示落在水费这一栏，不提交', async () => {
    const w = await open(detail)
    w.vm.waterAdults = 0
    await vi.advanceTimersByTimeAsync(500)
    await w.vm.submit()
    expect(apiMocks.checkoutLease).not.toHaveBeenCalled()
    expect(w.vm.problem).toEqual({ field: 'water', message: '本月水费大人数需为 1-20 的整数；不另录请选「不另录」' })
    w.vm.waterAdults = 2
    w.vm.waterChildren = 21
    await vi.advanceTimersByTimeAsync(500)
    await w.vm.submit()
    expect(w.vm.problem.message).toBe('本月水费小孩数需为 0-20 的整数；不另录请选「不另录」')
    w.vm.waterMode = 'amount'
    await vi.advanceTimersByTimeAsync(500)
    await w.vm.submit()
    expect(w.vm.problem.message).toBe('请填写本月水费金额；不另录请选「不另录」')
    expect(apiMocks.checkoutLease).not.toHaveBeenCalled()
    w.unmount()
  })

  it('结算结果展示电费押金与房屋押金拆分', async () => {
    const w = await open(detail)
    await settle(w, result)
    expect(w.vm.resultHouseDeposit).toBe(1200)
    const text = w.text()
    expect(text).toContain('其中电费押金')
    expect(text).toContain(money(300))
    expect(text).toContain('电费押金与房屋押金一并抵扣欠款后退还')
    w.unmount()
  })
})

describe('CheckoutDialog 退租预览（D3）', () => {
  const detail = { ...listRow, deposit: 1000, deposit_paid: 1000, electric_deposit_paid: 0, deposit_total_paid: 1000, adults: 1, children: 0 }
  const preview = (overrides = {}) => ({
    lease_no: 'HT7', deposit: 1000, electric_deposit: 0, unpaid_total: 300, compensation: 0, overpaid: 0,
    refund: 700, occupied_days: 10, prorated_rent: 333.33, bills_created: [], dry_run: true,
    offset_bills: [], manual_offset_bills: [], ...overrides,
  })
  const manual = { bill_id: 31, bill_no: 'ZD-PC-31', type: 'compensation', type_label: '赔偿', period: '2026-09', amount: 200 }
  const rent = { bill_id: 30, bill_no: 'ZD-RT-30', type: 'rent', type_label: '租金', period: '2026-09', amount: 100 }

  beforeEach(() => { vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }) })
  afterEach(() => { vi.useRealTimers() })

  const openNow = async (lease = detail) => {
    const w = mount(CheckoutDialog, { ...mountOptions, props: { lease, modelValue: false } })
    await w.setProps({ modelValue: true })
    await flushPromises()
    return w
  }
  const elapse = async (ms = 400) => {
    await vi.advanceTimersByTimeAsync(ms)
    await flushPromises()
  }

  it('打开后防抖请求 dry_run 预览，展示应退与欠缴', async () => {
    apiMocks.previewCheckout.mockResolvedValue(preview())
    const w = await openNow()
    expect(apiMocks.previewCheckout).not.toHaveBeenCalled()
    await elapse()
    expect(apiMocks.previewCheckout).toHaveBeenCalledTimes(1)
    expect(apiMocks.previewCheckout).toHaveBeenCalledWith(7, expect.objectContaining({ compensation: 0, water_adults: 1, water_children: 0 }))
    const text = w.find('[data-test="checkout-preview"]').text()
    expect(text).toContain('应退租客')
    expect(text).toContain(money(700))
    expect(text).toContain(money(300))
    expect(apiMocks.checkoutLease).not.toHaveBeenCalled()
    w.unmount()
  })

  it('连续修改只发最后一次输入的预览请求', async () => {
    apiMocks.previewCheckout.mockResolvedValue(preview())
    const w = await openNow()
    await elapse()
    apiMocks.previewCheckout.mockClear()
    w.vm.form.compensation = 50
    await flushPromises()
    await vi.advanceTimersByTimeAsync(100)
    w.vm.form.compensation = 80
    await flushPromises()
    await vi.advanceTimersByTimeAsync(100)
    w.vm.form.checkout_date = '2026-09-20'
    await flushPromises()
    await elapse()
    expect(apiMocks.previewCheckout).toHaveBeenCalledTimes(1)
    expect(apiMocks.previewCheckout).toHaveBeenCalledWith(7, expect.objectContaining({ compensation: 80, checkout_date: '2026-09-20' }))
    w.unmount()
  })

  it('先发的慢响应晚到时不覆盖后一次输入的预览', async () => {
    let resolveSlow
    apiMocks.previewCheckout
      .mockReturnValueOnce(new Promise((resolve) => { resolveSlow = resolve }))
      .mockResolvedValueOnce(preview({ refund: 520, compensation: 180 }))
    const w = await openNow()
    await elapse()
    w.vm.form.compensation = 180
    await flushPromises()
    await elapse()
    expect(w.vm.preview.refund).toBe(520)
    resolveSlow(preview({ refund: 700 }))
    await flushPromises()
    expect(w.vm.preview.refund).toBe(520)
    expect(w.vm.previewLoading).toBe(false)
    w.unmount()
  })

  it('预览失败给中文提示，但不阻止提交退租', async () => {
    apiMocks.previewCheckout.mockRejectedValue({ code: 400, message: '电表终读不能低于本月已录读数 120.00' })
    const w = await openNow()
    await elapse()
    expect(w.find('[data-test="preview-hint"]').text()).toContain('电表终读不能低于本月已录读数 120.00')
    expect(w.find('[data-test="preview-hint"]').text()).toContain('仍可直接提交')
    expect(messages.error).not.toHaveBeenCalled()
    apiMocks.checkoutLease.mockResolvedValue(preview({ dry_run: false }))
    await w.find('[data-test="checkout-submit"]').trigger('click')
    await flushPromises()
    expect(apiMocks.checkoutLease).toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('水费填写不完整时不发预览，提示先填好', async () => {
    const w = await openNow()
    w.vm.waterMode = 'amount'
    await flushPromises()
    await elapse()
    expect(apiMocks.previewCheckout).not.toHaveBeenCalled()
    expect(w.find('[data-test="preview-hint"]').text()).toContain('请填写本月水费金额')
    w.unmount()
  })

  it('有手工账单要从押金扣时醒目列出单号、类型、账期、金额，确认按钮写明会扣', async () => {
    apiMocks.previewCheckout.mockResolvedValue(preview({ offset_bills: [rent, manual], manual_offset_bills: [manual] }))
    const w = await openNow()
    await elapse()
    const block = w.find('[data-test="manual-offset-bills"]')
    expect(block.exists()).toBe(true)
    expect(block.attributes('role')).toBe('alert')
    const text = block.text()
    expect(text).toContain('以下手工账单将从押金中扣除')
    expect(text).toContain('ZD-PC-31')
    expect(text).toContain('赔偿')
    expect(text).toContain('2026-09')
    expect(text).toContain(money(200))
    expect(w.find('[data-test="offset-bills"]').text()).toContain('ZD-RT-30')
    expect(w.find('[data-test="checkout-submit"]').text()).toBe('确认退租（押金扣除 1 张手工账单）')
    w.unmount()
  })

  it('没有手工单时不出警示块，按钮保持原文案', async () => {
    apiMocks.previewCheckout.mockResolvedValue(preview({ offset_bills: [rent] }))
    const w = await openNow()
    await elapse()
    expect(w.find('[data-test="manual-offset-bills"]').exists()).toBe(false)
    expect(w.find('[data-test="checkout-submit"]').text()).toBe('确认退租结算')
    w.unmount()
  })

  it('结算结果页同样展示押金抵扣明细与已扣除的手工账单', async () => {
    const w = await openNow()
    apiMocks.checkoutLease.mockResolvedValue(preview({ dry_run: false, offset_bills: [rent, manual], manual_offset_bills: [manual] }))
    await elapse()
    const previews = apiMocks.previewCheckout.mock.calls.length
    await w.find('[data-test="checkout-submit"]').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('退租结算完成')
    const block = w.find('[data-test="manual-offset-bills"]')
    expect(block.text()).toContain('ZD-PC-31')
    expect(block.text()).toContain('已从押金里抵扣')
    expect(w.find('[data-test="offset-bills"]').text()).toContain(money(300))
    // 结算完成后不再发预览
    await elapse()
    expect(apiMocks.previewCheckout.mock.calls.length).toBe(previews)
    w.unmount()
  })
})


describe('CheckoutDialog 退租月水费不覆盖已录金额（C-03）', () => {
  const lease = { ...listRow, adults: 2, children: 1 }
  const submitPayload = async (w) => {
    apiMocks.checkoutLease.mockResolvedValue({ deposit: 0, refund: 0, offset_bills: [] })
    await vi.advanceTimersByTimeAsync(500)
    await flushPromises()
    await w.findAll('button').find((b) => b.text() === '确认退租结算').trigger('click')
    await flushPromises()
    return apiMocks.checkoutLease.mock.calls.at(-1)?.[1] || {}
  }

  it('退租当月抄表页已录水费：默认「不另录」，不带人数提交，沿用已录金额', async () => {
    apiMocks.listWaterCharges.mockResolvedValue([{ id: 9, lease_id: 7, billing_month: todayStr().slice(0, 7), amount: 7.5, mode: 'amount' }])
    const w = await open(lease)
    expect(apiMocks.listWaterCharges).toHaveBeenCalledWith(expect.objectContaining({ lease_id: 7 }))
    const payload = await submitPayload(w)
    expect(payload).not.toHaveProperty('water_adults')
    expect(payload).not.toHaveProperty('water_amount')
    w.unmount()
  })

  it('退租当月没录过水费：仍按合同人数预填', async () => {
    const w = await open(lease)
    const payload = await submitPayload(w)
    expect(payload).toMatchObject({ water_adults: 2, water_children: 1 })
    w.unmount()
  })

  it('结算预览列出本月水费金额与来源', async () => {
    apiMocks.listWaterCharges.mockResolvedValue([{ id: 9, lease_id: 7, billing_month: todayStr().slice(0, 7), amount: 7.5, mode: 'amount' }])
    apiMocks.previewCheckout.mockResolvedValue({ deposit: 0, refund: 0, unpaid_total: 0, overpaid: 0, compensation: 0, offset_bills: [], manual_offset_bills: [], water: 7.5, water_source: 'recorded' })
    const w = await open(lease)
    await vi.advanceTimersByTimeAsync(450)
    await flushPromises()
    const text = w.find('[data-test="checkout-preview"]').text()
    expect(text).toContain('本月水费')
    expect(text).toContain(money(7.5))
    expect(text).toContain('抄表页已录')
    w.unmount()
  })
})

describe('CheckoutDialog 预览失败不留旧数字（C-07）', () => {
  const okPreview = { deposit: 1000, refund: 800, unpaid_total: 200, overpaid: 0, compensation: 0, offset_bills: [], manual_offset_bills: [], water: 0, water_source: 'none' }
  const waitPreview = async () => { await vi.advanceTimersByTimeAsync(450); await flushPromises() }

  it('先算出应退，之后预览请求失败：旧的应退金额不再显示', async () => {
    apiMocks.previewCheckout.mockResolvedValueOnce(okPreview)
    const w = await open({ ...listRow, adults: 1 })
    await waitPreview()
    expect(w.find('[data-test="preview-refund"]').exists()).toBe(true)
    apiMocks.previewCheckout.mockRejectedValueOnce({ message: '退租电表读数不能小于上次读数' })
    w.vm.form.electric_reading = 1
    await waitPreview()
    expect(w.find('[data-test="preview-refund"]').exists()).toBe(false)
    expect(w.text()).toContain('结算预览暂时算不出来')
    w.unmount()
  })
})

describe('CheckoutDialog 欠缴口径（C-06）', () => {
  it('顶部欠缴取结算预览的欠缴，不用合同上含未收押金、未来账期的 unpaid_amount', async () => {
    apiMocks.previewCheckout.mockResolvedValue({ deposit: 1000, refund: 850, unpaid_total: 150, overpaid: 0, compensation: 0, offset_bills: [], manual_offset_bills: [] })
    const w = await open({ ...listRow, unpaid_amount: 2150 })
    expect(w.find('[data-test="summary-arrears"]').text()).toContain('按退租日计算')
    await vi.advanceTimersByTimeAsync(450)
    await flushPromises()
    const text = w.find('[data-test="summary-arrears"]').text()
    expect(text).toContain(money(150))
    expect(text).not.toContain(money(2150))
    w.unmount()
  })
})


describe('CheckoutDialog 别让人误碰、别让人猜', () => {
  it('预览还在算时提交按钮不能点，写着「正在计算…」', async () => {
    const w = await open(listRow)
    const button = w.find('[data-test="checkout-submit"]')
    expect(button.text()).toBe('正在计算…')
    expect(button.attributes('disabled')).toBeDefined()
    await w.vm.submit()
    expect(apiMocks.checkoutLease).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(500)
    await flushPromises()
    expect(w.find('[data-test="checkout-submit"]').text()).toBe('确认退租结算')
    w.unmount()
  })

  it('电表读数说清留空的后果，预览单列末月电费；没算时用警示色', async () => {
    apiMocks.previewCheckout.mockResolvedValue({ deposit: 0, refund: 0, unpaid_total: 0, overpaid: 0, compensation: 0, offset_bills: [], manual_offset_bills: [], electric: 0, electric_source: 'none' })
    const w = await open({ ...listRow, room_id: 3 })
    expect(apiMocks.getRoomDetail).toHaveBeenCalledWith(3)
    expect(w.vm.electricHint).toBe('上次抄表 1234.5 度（2026-09-01）。留空的话，这之后用的电不收电费')
    await vi.advanceTimersByTimeAsync(450)
    await flushPromises()
    const line = w.find('[data-test="preview-electric"]')
    expect(line.text()).toContain('上次抄表之后用的电不收电费')
    expect(line.classes()).toContain('result-warning')
    w.unmount()
  })

  it('填过东西就算改过（点外面关闭会先问），刚打开不算', async () => {
    const w = await open(listRow)
    expect(w.vm.dirty).toBe(false)
    w.vm.form.compensation = 200
    expect(w.vm.dirty).toBe(true)
    w.unmount()
  })

  it('需补缴时，结果页给「去收款」直达这份合同的账单', async () => {
    const w = await open(listRow)
    await settle(w, { lease_no: 'HT6', deposit: 1000, unpaid_total: 1500, compensation: 0, overpaid: 0, refund: -500, occupied_days: 10, prorated_rent: 1, bills_created: [] })
    expect(w.vm.nextStep).toEqual({ label: '去收款', to: { path: '/leases/7', query: { tab: 'bills' } } })
    w.unmount()
  })
})
