import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { nuxtUIStubs } from '../test/nuxtUIStubs'

// 资金组件（收款/退租结算）是钱进钱出的最后一道闸，值得打破「只测纯逻辑」的约定。
// UI 组件只渲染插槽，断言聚焦业务状态、金额和请求归属。
const messages = { success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() }
const ChargeBreakdownStub = defineComponent({
  name: 'ChargeBreakdownStub',
  props: { lines: { type: Array, default: () => [] } },
  setup(props) {
    return () => h('div', props.lines.map((line) => h('div', `${line.label}${money(line.value)}`)))
  },
})
const AmountValueStub = defineComponent({
  name: 'AmountValueStub',
  props: { value: { type: [Number, String], default: null } },
  setup(props) {
    return () => h('span', props.value === null || props.value === undefined ? '—' : money(props.value))
  },
})
const LoadStateStub = defineComponent({
  name: 'LoadStateStub',
  props: { error: { default: null }, errorDescription: { type: String, default: '' } },
  setup(props) {
    return () => h('div', { role: 'alert' }, props.errorDescription)
  },
})

const apiMocks = vi.hoisted(() => ({
  getBill: vi.fn(),
  payBill: vi.fn(),
  createReceipt: vi.fn(),
  refundPayment: vi.fn(),
  revokeReceipt: vi.fn(),
  checkoutLease: vi.fn(),
}))

vi.mock('../api', () => apiMocks)
vi.mock('../api/request', () => ({ handledByRequestLayer: () => false }))
// 复述只在简洁模式出现；撤销只给管理员。两个开关都由用例自己拨
const appMock = vi.hoisted(() => ({ simpleHome: false }))
vi.mock('../stores/app', () => ({ useAppStore: () => appMock }))
const userMock = vi.hoisted(() => ({ isAdmin: true }))
vi.mock('../stores/user', () => ({ useUserStore: () => userMock }))
const confirmMock = vi.hoisted(() => vi.fn())
vi.mock('../services/feedback', () => ({ notify: messages, confirmAction: confirmMock }))
// CheckoutDialog 从 meta 取金额上限
vi.mock('../stores/meta', () => ({ useMetaStore: () => ({ limits: { moneyMax: 99999999.99 } }) }))
// CheckoutDialog 结算后要给「去登记退款 / 去收款」的跳转
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))

const { default: PaymentDrawer } = await import('./PaymentDrawer.vue')
const { default: CheckoutDialog } = await import('./CheckoutDialog.vue')
const { money } = await import('../utils/format')

const mountOptions = {
  global: {
    stubs: {
      ...nuxtUIStubs(),
      LoadState: LoadStateStub,
      AmountValue: AmountValueStub,
      ChargeBreakdown: ChargeBreakdownStub,
      ReceiptShareDialog: true,
    },
  },
}

const bill = {
  id: 5,
  courtyard_name: '东院',
  room_no: '101',
  tenant_name: '张三',
  type_label: '租金+水电',
  period: '2026-08',
  bill_no: 'ZD20260801001',
  amount_due: 1500,
  amount_received: 1000,
  detail: { rent: 1200, water: 200, electric: 100 },
  charge_lines: [
    { code: 'rent', label: '租金', amount: 1200 },
    { code: 'water', label: '水费', amount: 200 },
    { code: 'electric', label: '电费', amount: 100 },
  ],
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  appMock.simpleHome = false
  userMock.isAdmin = true
})

describe('PaymentDrawer（登记收款）', () => {
  const open = async () => {
    apiMocks.getBill.mockResolvedValue(bill)
    const w = mount(PaymentDrawer, { ...mountOptions, props: { billId: 5, modelValue: false } })
    await w.setProps({ modelValue: true })
    await flushPromises()
    return w
  }

  it('输入框不夹值；收款金额超过本次待收时提示并不提交（C-08）', async () => {
    const w = await open()
    expect(w.find('input.payment-amount').attributes('max')).toBeUndefined()
    const focus = vi.spyOn(w.find('input.payment-amount').element, 'focus')
    w.vm.form.amount = 5000 // 想收 500 敲成 5000：以前失焦被悄悄改成待收全额
    await w.findAll('button').find((b) => b.text() === '确认收款').trigger('click')
    await flushPromises()
    expect(apiMocks.payBill).not.toHaveBeenCalled()
    expect(w.vm.amountError).toBe(`收款金额不能超过本次待收 ${money(500)}`)
    expect(focus).toHaveBeenCalledOnce()
    w.vm.form.amount = 400
    await flushPromises()
    expect(w.vm.amountError).toBe('')
    w.unmount()
  })

  it('打开后展示待收余额与费用明细，待收金额自动填成收款金额', async () => {
    const w = await open()
    const text = w.text()
    expect(text).toContain('本次待收')
    expect(text).toContain(money(500))
    expect(text).toContain(money(1200))
    expect(text).toContain('水费')
    expect(text).toContain('电费')
    w.vm.form.remark = '前台收款'

    const payBtn = w.findAll('button').find((b) => b.text() === '确认收款')
    apiMocks.payBill.mockResolvedValue({ bill, payment: { id: 9, voucher_no: 'SJ20260901001' } })
    await payBtn.trigger('click')
    await flushPromises()

    // 金额默认带出待收余额，幂等键按账单生成
    expect(apiMocks.payBill).toHaveBeenCalledWith(5, expect.objectContaining({ amount: 500, pay_method: 'cash', remark: '前台收款' }))
    expect(apiMocks.payBill.mock.calls[0][1].idempotency_key).toMatch(/^web-5-[\da-f-]+$/)
  })

  it('重新打开收款弹窗时恢复默认现金', async () => {
    const w = await open()
    await w.find('select').setValue('wechat')
    await w.setProps({ modelValue: false })
    await w.setProps({ modelValue: true })
    await flushPromises()
    expect(w.find('select').element.value).toBe('cash')
    w.unmount()
  })

  it('收款成功后关弹窗、发 success 事件并弹出电子收据', async () => {
    const w = await open()
    apiMocks.payBill.mockResolvedValue({ bill, payment: { id: 9, voucher_no: 'SJ20260901001' } })
    apiMocks.createReceipt.mockResolvedValue({ code: 'rcpt-abc' })

    await w.findAll('button').find((b) => b.text() === '确认收款').trigger('click')
    await flushPromises()

    expect(apiMocks.createReceipt).toHaveBeenCalledWith(5, 9)
    expect(w.emitted('success')).toHaveLength(1)
    expect(w.emitted('update:modelValue')[0]).toEqual([false])
    expect(messages.success).toHaveBeenCalledWith(expect.stringContaining('SJ20260901001'))
  })

  it('有下一笔时收据可继续收款，先关闭收据再交回下一张账单 ID', async () => {
    apiMocks.getBill.mockResolvedValue(bill)
    apiMocks.payBill.mockResolvedValue({ bill, payment: { id: 9, voucher_no: 'SJ20260901001' } })
    apiMocks.createReceipt.mockResolvedValue({ code: 'rcpt-abc' })
    const w = mount(PaymentDrawer, {
      props: { billId: 5, nextBillId: 6, modelValue: false },
      global: { stubs: { ...mountOptions.global.stubs, ReceiptShareDialog: false } },
    })
    await w.setProps({ modelValue: true })
    await flushPromises()
    await w.findAll('button').find(b => b.text() === '确认收款').trigger('click')
    await flushPromises()
    const next = w.findAll('button').find(b => b.text() === '下一笔待收')
    expect(next).toBeTruthy()
    await next.trigger('click')
    await flushPromises()
    expect(w.emitted('next')).toEqual([[6]])
    expect(w.vm.receiptVisible).toBe(false)
    w.unmount()
  })

  it('幂等命中时提示已提交过，不再重复记账', async () => {
    const w = await open()
    apiMocks.payBill.mockResolvedValue({ bill, payment: { id: 9, voucher_no: 'SJ1' }, duplicated: true })

    await w.findAll('button').find((b) => b.text() === '确认收款').trigger('click')
    await flushPromises()

    expect(messages.info).toHaveBeenCalledWith(expect.stringContaining('未重复记账'))
    expect(w.emitted('success')).toHaveLength(1)
  })

  it('待收为 0 时提交被挡下，不发请求', async () => {
    apiMocks.getBill.mockResolvedValue({ ...bill, amount_received: bill.amount_due })
    const w = mount(PaymentDrawer, { ...mountOptions, props: { billId: 5, modelValue: false } })
    await w.setProps({ modelValue: true })
    await flushPromises()
    await w.findAll('button').find((b) => b.text() === '确认收款').trigger('click')
    await flushPromises()
    expect(w.vm.amountError).toBe('请输入收款金额')
    expect(apiMocks.payBill).not.toHaveBeenCalled()
  })

  it('重开另一账单时清除旧摘要，加载完成前不能提交', async () => {
    const w = await open()
    w.vm.form.remark = '上一张账单备注'
    let finish
    apiMocks.getBill.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve }))
    await w.setProps({ modelValue: false })
    await w.setProps({ billId: 6, modelValue: true })
    expect(w.text()).not.toContain('张三')
    expect(w.findAll('button').some((button) => button.text() === '确认收款')).toBe(false)
    finish({ ...bill, id: 6, tenant_name: '李四', amount_due: 1800 })
    await flushPromises()
    expect(w.text()).toContain('李四')
    expect(w.vm.form.remark).toBe('')
    apiMocks.payBill.mockResolvedValue({ payment: { id: 10, voucher_no: 'SJ2' } })
    await w.findAll('button').find((button) => button.text() === '确认收款').trigger('click')
    await flushPromises()
    expect(apiMocks.payBill).toHaveBeenCalledWith(6, expect.objectContaining({ amount: 800 }))
    w.unmount()
  })

  it('切换账单后丢弃旧加载响应', async () => {
    let finishOld
    apiMocks.getBill.mockImplementationOnce(() => new Promise((resolve) => { finishOld = resolve }))
    const w = mount(PaymentDrawer, { ...mountOptions, props: { billId: 5, modelValue: true } })
    apiMocks.getBill.mockResolvedValue({ ...bill, id: 6, tenant_name: '李四' })
    await w.setProps({ billId: 6 })
    await flushPromises()
    finishOld(bill)
    await flushPromises()
    expect(w.text()).toContain('李四')
    expect(w.text()).not.toContain('张三')
    w.unmount()
  })

  it('提交防重，收据使用提交时的账单 ID，不关闭后来打开的账单', async () => {
    const w = await open()
    let finishPayment
    apiMocks.payBill.mockImplementationOnce(() => new Promise((resolve) => { finishPayment = resolve }))
    const button = w.findAll('button').find((item) => item.text() === '确认收款')
    await button.trigger('click')
    await button.trigger('click')
    expect(apiMocks.payBill).toHaveBeenCalledTimes(1)
    await w.setProps({ modelValue: false })
    apiMocks.getBill.mockResolvedValue({ ...bill, id: 6, tenant_name: '李四' })
    await w.setProps({ billId: 6, modelValue: true })
    await flushPromises()
    apiMocks.createReceipt.mockResolvedValue({ code: 'receipt-old' })
    finishPayment({ payment: { id: 9, voucher_no: 'SJ1' } })
    await flushPromises()
    expect(apiMocks.createReceipt).toHaveBeenCalledWith(5, 9)
    expect(w.emitted('update:modelValue')).toBeUndefined()
    expect(w.text()).toContain('李四')
    w.unmount()
  })

  it('已有收款流水展示备注（有值才显示），没有流水时不渲染该区块', async () => {
    apiMocks.getBill.mockResolvedValue({ ...bill, payments: [
      { id: 1, amount: 600, direction: 'in', pay_method: 'wechat', pay_method_label: '微信', paid_at: '2026-09-02T10:20:00', voucher_no: 'SJ1', remark: '房东代收' },
      { id: 2, amount: 400, direction: 'in', pay_method: 'cash', pay_method_label: '现金', paid_at: '2026-09-05 08:00:00', voucher_no: 'SJ2', remark: null },
    ] })
    const w = mount(PaymentDrawer, { ...mountOptions, props: { billId: 5, modelValue: false } })
    await w.setProps({ modelValue: true })
    await flushPromises()
    const records = w.findAll('.payment-record')
    expect(records).toHaveLength(2)
    expect(records[0].text()).toContain('备注：房东代收')
    expect(records[0].text()).toContain('2026-09-02 10:20')
    expect(records[1].text()).not.toContain('备注')

    const plain = await open()
    expect(plain.find('.payment-records').exists()).toBe(false)
  })

  it('收款方式下拉不含押金抵扣；流水里的押金抵扣照常显示标签', async () => {
    apiMocks.getBill.mockResolvedValue({ ...bill, payments: [
      { id: 3, amount: 200, direction: 'in', pay_method: 'deposit', paid_at: '2026-09-30 12:00:00', voucher_no: 'SJ3' },
    ] })
    const w = mount(PaymentDrawer, { ...mountOptions, props: { billId: 5, modelValue: false } })
    await w.setProps({ modelValue: true })
    await flushPromises()
    const options = w.find('select').findAll('option').map((option) => option.attributes('value'))
    expect(options).toEqual(expect.arrayContaining(['cash', 'wechat']))
    expect(options).not.toContain('deposit')
    expect(w.find('.payment-record').text()).toContain('押金抵扣')
  })

  it('提交中取消按钮不可用，不能在入账途中关掉抽屉', async () => {
    const w = await open()
    let finishPayment
    apiMocks.payBill.mockImplementationOnce(() => new Promise((resolve) => { finishPayment = resolve }))
    await w.findAll('button').find((b) => b.text() === '确认收款').trigger('click')
    const cancel = w.findAll('button').find((b) => b.text() === '取消')
    expect(cancel.element.disabled).toBe(true)
    finishPayment({ payment: { id: 9, voucher_no: 'SJ1' } })
    await flushPromises()
  })

  it('展示完整费用行，包含各项费用和负数减免', async () => {
    apiMocks.getBill.mockResolvedValue({ ...bill, charge_lines: [
      { code: 'other', label: '其他', amount: 100 },
      { code: 'discount', label: '减免', amount: -30 },
    ] })
    const w = mount(PaymentDrawer, { ...mountOptions, props: { billId: 5, modelValue: true } })
    await flushPromises()
    expect(w.text()).toContain('其他')
    expect(w.text()).toContain('减免')
    expect(w.text()).toContain(money(-30))
    w.unmount()
  })

  // 纯 HTTP 部署（默认形态，nginx listen 80、证书可选）里 crypto.randomUUID 不可用。
  it('没有 crypto.randomUUID 时仍能加载出账单并提交（纯 HTTP 部署）', async () => {
    const original = globalThis.crypto.randomUUID
    globalThis.crypto.randomUUID = undefined
    try {
      apiMocks.getBill.mockResolvedValue(bill)
      const w = mount(PaymentDrawer, { ...mountOptions, props: { billId: 5, modelValue: false } })
      await w.setProps({ modelValue: true })
      await flushPromises()

      // 账单加载出来了，没有落到 LoadFailed 分支
      expect(w.text()).toContain('本次待收')
      expect(w.text()).toContain('张三')

      apiMocks.payBill.mockResolvedValue({ bill, payment: { id: 9, voucher_no: 'SJ20260901001' } })
      await w.findAll('button').find((b) => b.text() === '确认收款').trigger('click')
      await flushPromises()

      expect(apiMocks.payBill).toHaveBeenCalledTimes(1)
      const key = apiMocks.payBill.mock.calls[0][1].idempotency_key
      expect(key).toMatch(/^web-5-/)
      // 兜底段不是空串：后端靠它去重，空键等于没有幂等保护
      expect(key.length).toBeGreaterThan('web-5-'.length)
      w.unmount()
    } finally {
      globalThis.crypto.randomUUID = original
    }
  })

  it('提交失败重试沿用同一个幂等键，不重新生成', async () => {
    const w = await open()
    // 直接调 submit 并自己接住错误：组件里 submit 没有 catch，
    // 经由按钮点击触发时这个 rejection 会冒到测试运行器上。
    apiMocks.payBill.mockRejectedValueOnce(new Error('网络异常'))
    await w.vm.submit().catch(() => {})
    const first = apiMocks.payBill.mock.calls[0][1].idempotency_key

    // 失败后抽屉仍开着（未关闭），重试要用同一个 key：后端 payment_service 靠它去重
    apiMocks.payBill.mockResolvedValue({ bill, payment: { id: 9, voucher_no: 'SJ2' } })
    await w.vm.submit()
    await flushPromises()

    expect(apiMocks.payBill).toHaveBeenCalledTimes(2)
    expect(apiMocks.payBill.mock.calls[1][1].idempotency_key).toBe(first)
    w.unmount()
  })

  it('取数失败才进加载失败态，退款单仍按原样提示', async () => {
    apiMocks.getBill.mockResolvedValue({ ...bill, is_refund: true })
    const w = mount(PaymentDrawer, { ...mountOptions, props: { billId: 5, modelValue: true } })
    await flushPromises()
    // 退款单不是取数失败，但确实是「这笔不能在这里收」：拦截原因必须可见，
    // 否则房管员只看到「加载失败」+ 一个永远不会成功的重试
    expect(w.text()).toContain('退款单请使用登记退款')
    expect(w.text()).not.toContain('本次待收')
    expect(w.findAll('button').some((b) => b.text() === '确认收款')).toBe(false)
    w.unmount()
  })

  const openMissing = async () => {
    apiMocks.getBill.mockResolvedValue({ ...bill, room_id: 3, utility_missing: ['electric'] })
    const w = mount(PaymentDrawer, { ...mountOptions, props: { billId: 5, modelValue: false } })
    await w.setProps({ modelValue: true })
    await flushPromises()
    return w
  }

  it('本月没抄表且这次会收齐：显示提醒，确认时选「先不收」就不提交', async () => {
    const w = await openMissing()
    expect(w.find('[data-test="settle-warning"]').text()).toContain('2026-08的电表读数还没录')
    confirmMock.mockResolvedValue(false)
    await w.findAll('button').find((b) => b.text() === '确认收款').trigger('click')
    await flushPromises()
    expect(confirmMock).toHaveBeenCalledWith(expect.stringContaining('收齐以后'), expect.objectContaining({ confirmLabel: '仍然收齐' }))
    expect(apiMocks.payBill).not.toHaveBeenCalled()

    confirmMock.mockResolvedValue(true)
    apiMocks.payBill.mockResolvedValue({ bill, payment: { id: 9, voucher_no: 'SJ1' } })
    await w.findAll('button').find((b) => b.text() === '确认收款').trigger('click')
    await flushPromises()
    expect(apiMocks.payBill).toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('只收一部分不会锁读数：不提醒也不弹确认', async () => {
    const w = await openMissing()
    w.vm.form.amount = 100
    await flushPromises()
    expect(w.find('[data-test="settle-warning"]').exists()).toBe(false)
    apiMocks.payBill.mockResolvedValue({ bill, payment: { id: 9, voucher_no: 'SJ1' } })
    await w.findAll('button').find((b) => b.text() === '确认收款').trigger('click')
    await flushPromises()
    expect(confirmMock).not.toHaveBeenCalled()
    expect(apiMocks.payBill).toHaveBeenCalledWith(5, expect.objectContaining({ amount: 100 }))
    w.unmount()
  })

  it('收款成功后记住收款方式，下次打开默认选它', async () => {
    const w = await open()
    await w.find('select').setValue('wechat')
    apiMocks.payBill.mockResolvedValue({ bill, payment: { id: 9, voucher_no: 'SJ1' } })
    await w.findAll('button').find((b) => b.text() === '确认收款').trigger('click')
    await flushPromises()
    await w.setProps({ modelValue: false })
    await w.setProps({ modelValue: true })
    await flushPromises()
    expect(w.find('select').element.value).toBe('wechat')
    w.unmount()
  })
})

const openDrawer = async () => {
  apiMocks.getBill.mockResolvedValue(bill)
  const w = mount(PaymentDrawer, { ...mountOptions, props: { billId: 5, modelValue: false } })
  await w.setProps({ modelValue: true })
  await flushPromises()
  return w
}
const clickButton = (w, text) => w.findAll('button').find((b) => b.text() === text).trigger('click')

describe('PaymentDrawer 简洁模式的收款复述', () => {
  it('第一次点确认只进入复述，不入账；复述里说清向谁收、收多少、怎么收', async () => {
    appMock.simpleHome = true
    const w = await openDrawer()
    apiMocks.payBill.mockResolvedValue({ bill, payment: { id: 9, voucher_no: 'SJ20260901001' } })
    apiMocks.createReceipt.mockResolvedValue({ code: 'rcpt-abc' })

    await clickButton(w, '确认收款')
    await flushPromises()
    expect(apiMocks.payBill).not.toHaveBeenCalled()
    const review = w.get('[data-test="payment-review"]')
    expect(review.text()).toContain('张三')
    expect(review.get('[data-test="review-amount"]').text()).toBe(money(500))
    expect(review.get('[data-test="review-method"]').text()).toBe('现金')
    expect(review.text()).toContain('东院 · 101')
    // 表单收起，这一屏只剩要核对的那一件事
    expect(w.find('input.payment-amount').exists()).toBe(false)

    await w.get('[data-test="review-confirm"]').trigger('click')
    await flushPromises()
    expect(apiMocks.payBill).toHaveBeenCalledTimes(1)
    expect(apiMocks.payBill.mock.calls[0][1]).toMatchObject({ amount: 500, pay_method: 'cash' })
    w.unmount()
  })

  it('分次收款时复述里写明收完还差多少；返回修改后复述跟着新金额变', async () => {
    appMock.simpleHome = true
    const w = await openDrawer()
    w.vm.form.amount = 200
    await clickButton(w, '确认收款')
    await flushPromises()
    expect(w.get('[data-test="payment-review"]').text()).toContain(`收完还差${money(300)}`)

    await w.get('[data-test="review-back"]').trigger('click')
    expect(w.find('[data-test="payment-review"]').exists()).toBe(false)
    expect(w.find('input.payment-amount').exists()).toBe(true)
    w.vm.form.amount = 500
    await clickButton(w, '确认收款')
    await flushPromises()
    expect(w.get('[data-test="review-amount"]').text()).toBe(money(500))
    expect(w.get('[data-test="payment-review"]').text()).not.toContain('收完还差')
    expect(apiMocks.payBill).not.toHaveBeenCalled()
    w.unmount()
  })

  it('金额不合规时停在表单上报错，不进复述', async () => {
    appMock.simpleHome = true
    const w = await openDrawer()
    w.vm.form.amount = 5000
    await clickButton(w, '确认收款')
    await flushPromises()
    expect(w.find('[data-test="payment-review"]').exists()).toBe(false)
    expect(w.vm.amountError).toContain('不能超过本次待收')
    w.unmount()
  })

  it('完整模式不多这一步：连着收多笔时一步一停太慢', async () => {
    const w = await openDrawer()
    apiMocks.payBill.mockResolvedValue({ bill, payment: { id: 9, voucher_no: 'SJ20260901001' } })
    apiMocks.createReceipt.mockResolvedValue({ code: 'rcpt-abc' })
    await clickButton(w, '确认收款')
    await flushPromises()
    expect(apiMocks.payBill).toHaveBeenCalledTimes(1)
    w.unmount()
  })
})

describe('PaymentDrawer 收错了，撤销', () => {
  const receiptDialog = (w) => w.findComponent({ name: 'ReceiptShareDialog' })
  // 收一笔 500 的现金，停在收据弹窗上
  const payOnce = async () => {
    const w = await openDrawer()
    apiMocks.payBill.mockResolvedValue({ bill, payment: { id: 9, amount: 500, voucher_no: 'SJ20260901001' } })
    apiMocks.createReceipt.mockResolvedValue({ code: 'rcpt-abc' })
    await clickButton(w, '确认收款')
    await flushPromises()
    return w
  }
  const refundable = (amount) => apiMocks.getBill.mockResolvedValue({ ...bill, payments: [{ id: 9, amount: 500, refundable_amount: amount }] })

  it('管理员：按后端给的可退余额，原样退回、恢复待收，并作废这张收据', async () => {
    const w = await payOnce()
    expect(receiptDialog(w).props('undoable')).toBe(true)
    refundable(500)
    confirmMock.mockResolvedValue(true)
    apiMocks.refundPayment.mockResolvedValue({})
    apiMocks.revokeReceipt.mockResolvedValue({})

    receiptDialog(w).vm.$emit('undo')
    await flushPromises()

    expect(confirmMock).toHaveBeenCalledWith(expect.stringContaining(money(500)), expect.objectContaining({ tone: 'danger' }))
    expect(apiMocks.refundPayment).toHaveBeenCalledTimes(1)
    expect(apiMocks.refundPayment).toHaveBeenCalledWith(5, 9, expect.objectContaining({
      amount: 500, pay_method: 'cash', effect: 'restore_due', idempotency_key: expect.stringContaining('undo-5-9'),
    }))
    expect(apiMocks.revokeReceipt).toHaveBeenCalledWith('rcpt-abc', expect.objectContaining({ reason: expect.any(String) }))
    expect(messages.success).toHaveBeenCalledWith(expect.stringContaining('已撤销'))
    // 列表要再刷新一次；撤过的这一笔不能再撤
    expect(w.emitted('success')).toHaveLength(2)
    expect(receiptDialog(w).props('undoable')).toBe(false)
    // 撤销是为了收对的那一笔：请页面把同一张单的收款表单接着打开
    expect(w.emitted('reopen')).toEqual([[5]])
    w.unmount()
  })

  it('后端说这笔不可退（押金单、已被结算占用）时不问也不退，指给账单管理', async () => {
    const w = await payOnce()
    refundable(null)
    receiptDialog(w).vm.$emit('undo')
    await flushPromises()
    expect(confirmMock).not.toHaveBeenCalled()
    expect(apiMocks.refundPayment).not.toHaveBeenCalled()
    expect(messages.warning).toHaveBeenCalledWith(expect.stringContaining('账单管理'))
    w.unmount()
  })

  it('确认框里选「不撤销」就什么都不动', async () => {
    const w = await payOnce()
    refundable(500)
    confirmMock.mockResolvedValue(false)
    receiptDialog(w).vm.$emit('undo')
    await flushPromises()
    expect(apiMocks.refundPayment).not.toHaveBeenCalled()
    expect(apiMocks.revokeReceipt).not.toHaveBeenCalled()
    expect(receiptDialog(w).props('undoable')).toBe(true)
    w.unmount()
  })

  it('连点撤销只退一次', async () => {
    const w = await payOnce()
    refundable(500)
    confirmMock.mockResolvedValue(true)
    apiMocks.refundPayment.mockResolvedValue({})
    apiMocks.revokeReceipt.mockResolvedValue({})
    receiptDialog(w).vm.$emit('undo')
    receiptDialog(w).vm.$emit('undo')
    await flushPromises()
    expect(apiMocks.refundPayment).toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('钱退回了但收据没作废成：说清还剩哪一步，不报成功', async () => {
    const w = await payOnce()
    refundable(500)
    confirmMock.mockResolvedValue(true)
    apiMocks.refundPayment.mockResolvedValue({})
    apiMocks.revokeReceipt.mockRejectedValue(new Error('network'))
    receiptDialog(w).vm.$emit('undo')
    await flushPromises()
    expect(messages.warning).toHaveBeenCalledWith(expect.stringContaining('收据链接没有作废'))
    expect(messages.success).not.toHaveBeenCalledWith(expect.stringContaining('已撤销'))
    w.unmount()
  })

  it('房管员没有撤销入口，只有一句该找谁；硬触发也不发请求（退款仅管理员，ADR-0007）', async () => {
    userMock.isAdmin = false
    const w = await payOnce()
    expect(receiptDialog(w).props('undoable')).toBe(false)
    expect(receiptDialog(w).props('undoHint')).toContain('管理员')
    const loads = apiMocks.getBill.mock.calls.length
    receiptDialog(w).vm.$emit('undo')
    await flushPromises()
    expect(apiMocks.getBill.mock.calls.length).toBe(loads)
    expect(apiMocks.refundPayment).not.toHaveBeenCalled()
    w.unmount()
  })
})

describe('CheckoutDialog（退租结算）', () => {
  const lease = {
    id: 7,
    tenant_name: '张三',
    courtyard_name: '东院',
    room_no: '101',
    deposit: 1200,
    unpaid_amount: 200,
  }

  const open = async () => {
    const w = mount(CheckoutDialog, {
      ...mountOptions,
      props: { lease, modelValue: false },
    })
    await w.setProps({ modelValue: true })
    // 预览算完之前「确认退租结算」是灰的（显示「正在计算…」），不能拿旧数字提交；等预览落定
    await new Promise((resolve) => setTimeout(resolve, 450))
    await flushPromises()
    return w
  }

  it('提交退租：按表单默认值调结算接口并渲染结算结果', async () => {
    const w = await open()
    expect(w.text()).toContain('张三')
    expect(w.text()).toContain(money(1200))

    apiMocks.checkoutLease.mockResolvedValue({
      lease_no: 'HT20260101001',
      deposit: 1200,
      unpaid_total: 200,
      compensation: 0,
      refund: 1000,
      occupied_days: 15,
      prorated_rent: 580.65,
      bills_created: ['ZD1'],
    })
    await w.findAll('button').find((b) => b.text() === '确认退租结算').trigger('click')
    await flushPromises()

    expect(apiMocks.checkoutLease).toHaveBeenCalledWith(7, expect.objectContaining({ compensation: 0, remark: '' }))
    const text = w.text()
    expect(text).toContain('应退租客')
    expect(text).toContain(money(1000))
    expect(text).toContain(money(580.65))
    expect(w.emitted('success')).toHaveLength(1)
  })

  it('欠款高于押金时显示「租客需补缴」', async () => {
    const w = await open()
    apiMocks.checkoutLease.mockResolvedValue({
      lease_no: 'HT2',
      deposit: 500,
      unpaid_total: 900,
      compensation: 100,
      refund: -500,
      occupied_days: 10,
      prorated_rent: 300,
      bills_created: [],
    })
    await w.findAll('button').find((b) => b.text() === '确认退租结算').trigger('click')
    await flushPromises()

    expect(w.text()).toContain('租客需补缴')
    expect(w.text()).toContain(money(500))
    expect(messages.success).toHaveBeenCalledWith('退租结算完成')
  })
})

describe('PaymentDrawer 月中退租多缴', () => {
  it('已收 > 应收时待收显示 0 并说明多缴去向', async () => {
    apiMocks.getBill.mockResolvedValue({ ...bill, amount_due: 357.14, amount_received: 1000, status: 'paid', detail: { rent: 357.14 }, charge_lines: [] })
    const w = mount(PaymentDrawer, { ...mountOptions, props: { billId: 5, modelValue: false } })
    await w.setProps({ modelValue: true })
    await flushPromises()
    expect(w.find('[data-test="overpaid-note"]').text()).toBe('多缴 ¥642.86，已随押金退还/抵扣欠款')
    expect(w.vm.remaining ?? 0).toBe(0)
    expect(w.text()).not.toContain('−¥642.86')
  })
})


describe('PaymentDrawer 已收清 / 已作废 / 没改过', () => {
  it('已收清的单不摆 ¥0.00 的收款表单，直接说收清了', async () => {
    apiMocks.getBill.mockResolvedValue({ ...bill, amount_received: 1500, status: 'paid' })
    const w = mount(PaymentDrawer, { ...mountOptions, props: { billId: 5, modelValue: false } })
    await w.setProps({ modelValue: true })
    await flushPromises()
    expect(w.find('[data-test="payment-closed"]').text()).toContain('已经收清了')
    expect(w.findAll('button').some((b) => b.text() === '确认收款')).toBe(false)
    expect(w.findAll('button').some((b) => b.text() === '关闭')).toBe(true)
    w.unmount()
  })

  it('作废的单同样不给收款表单', async () => {
    apiMocks.getBill.mockResolvedValue({ ...bill, amount_received: 0, status: 'voided' })
    const w = mount(PaymentDrawer, { ...mountOptions, props: { billId: 5, modelValue: false } })
    await w.setProps({ modelValue: true })
    await flushPromises()
    expect(w.find('[data-test="payment-closed"]').text()).toContain('已作废')
    expect(w.findAll('button').some((b) => b.text() === '确认收款')).toBe(false)
    w.unmount()
  })

  it('预填没动过时一碰就关，改过金额才算有没保存的内容', async () => {
    apiMocks.getBill.mockResolvedValue({ ...bill })
    const w = mount(PaymentDrawer, { ...mountOptions, props: { billId: 5, modelValue: false } })
    await w.setProps({ modelValue: true })
    await flushPromises()
    expect(w.vm.formDirty).toBe(false)
    w.vm.form.amount = 200
    await flushPromises()
    expect(w.vm.formDirty).toBe(true)
    w.unmount()
  })
})
