import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'

// 资金组件（收款/退租结算）是钱进钱出的最后一道闸，值得打破「只测纯逻辑」的约定。
// Element Plus 组件不真渲染：全局注册一个把所有插槽平铺出来的最小替身，
// 让断言能摸到正文与 footer 里的按钮，又完全绕开 Teleport 与样式。
const SlotAll = (name) =>
  defineComponent({
    name,
    inheritAttrs: false,
    setup(_, { slots, attrs }) {
      return () => h('div', attrs, Object.values(slots).map((s) => s?.()))
    },
  })

const ButtonStub = defineComponent({
  name: 'ElButtonStub',
  setup(_, { slots, attrs }) {
    return () => h('button', attrs, slots.default?.())
  },
})

const messages = { success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() }

vi.mock('element-plus', () => ({ ElMessage: messages }))

const apiMocks = vi.hoisted(() => ({
  getBill: vi.fn(),
  payBill: vi.fn(),
  createReceipt: vi.fn(),
  checkoutLease: vi.fn(),
}))

vi.mock('../api', () => apiMocks)

const { default: PaymentDrawer } = await import('./PaymentDrawer.vue')
const { default: CheckoutDialog } = await import('./CheckoutDialog.vue')
const { money } = await import('../utils/format')

const mountOptions = {
  global: {
    components: {
      'el-drawer': SlotAll('ElDrawer'),
      'el-dialog': SlotAll('ElDialog'),
      'el-result': SlotAll('ElResult'),
      'el-button': ButtonStub,
      'el-form': SlotAll('ElForm'),
      'el-form-item': SlotAll('ElFormItem'),
      'el-alert': SlotAll('ElAlert'),
      'el-tag': SlotAll('ElTag'),
      'el-input': SlotAll('ElInput'),
      'el-input-number': SlotAll('ElInputNumber'),
      'el-radio-group': SlotAll('ElRadioGroup'),
      'el-radio-button': SlotAll('ElRadioButton'),
      'el-date-picker': SlotAll('ElDatePicker'),
      'el-icon': SlotAll('ElIcon'),
    },
    stubs: { ReceiptShareDialog: true },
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
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('PaymentDrawer（登记收款）', () => {
  const open = async () => {
    apiMocks.getBill.mockResolvedValue(bill)
    const w = mount(PaymentDrawer, { ...mountOptions, props: { billId: 5, modelValue: false } })
    await w.setProps({ modelValue: true })
    await flushPromises()
    return w
  }

  it('打开后展示待收余额与费用明细，待收金额自动填成收款金额', async () => {
    const w = await open()
    const text = w.text()
    expect(text).toContain('本次待收')
    expect(text).toContain(money(500))
    expect(text).toContain(money(1200))
    expect(text).toContain('水费')
    expect(text).toContain('电费')

    const payBtn = w.findAll('button').find((b) => b.text() === '确认收款')
    apiMocks.payBill.mockResolvedValue({ bill, payment: { id: 9, voucher_no: 'SJ20260901001' } })
    await payBtn.trigger('click')
    await flushPromises()

    // 金额默认带出待收余额，幂等键按账单生成
    expect(apiMocks.payBill).toHaveBeenCalledWith(5, expect.objectContaining({ amount: 500, pay_method: 'wechat' }))
    expect(apiMocks.payBill.mock.calls[0][1].idempotency_key).toMatch(/^web-5-\d+$/)
  })

  it('收款成功后关抽屉、发 success 事件并弹出电子收据', async () => {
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
    expect(messages.warning).toHaveBeenCalledWith('请输入收款金额')
    expect(apiMocks.payBill).not.toHaveBeenCalled()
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
