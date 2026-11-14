import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nuxtUIStubs } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({ getPublicReceipt: vi.fn() }))
const routeMock = vi.hoisted(() => ({ params: { code: 'receipt-1' } }))

vi.mock('../api', () => apiMocks)
vi.mock('vue-router', () => ({ useRoute: () => routeMock }))

const { default: Receipt } = await import('./Receipt.vue')

const refundReceipt = (statusCode, amountReceived, remaining, payments = []) => ({
  company_name: '东院公寓',
  generated_at: '2026-09-30 10:00',
  is_payment_receipt: false,
  bill: {
    bill_no: 'TK20260930001',
    type_label: '押金退还',
    direction: 'out',
    is_refund: true,
    period: '2026-09',
    courtyard_name: '东院',
    room_no: '101',
    tenant_name: '张三',
    amount_due: 800,
    amount_received: amountReceived,
    remaining,
    status_code: statusCode,
    status: statusCode === 'paid' ? '已退' : '部分已退',
    due_date: '2026-09-30',
  },
  payments,
})

beforeEach(() => {
  vi.clearAllMocks()
  routeMock.params.code = 'receipt-1'
})

describe('Receipt 退款凭证', () => {
  it('普通退款流水凭证标明原收款，并保持原账单的待收语义', async () => {
    const data = refundReceipt('partial', 50, 50, [{
      amount: -30, method: '现金', paid_at: '2026-09-30 10:01',
      voucher_no: 'TK3', direction: 'out', source_voucher_no: 'SJ1',
    }])
    data.is_payment_receipt = true
    Object.assign(data.bill, { direction: 'in', is_refund: false, type_label: '其他', amount_due: 100 })
    apiMocks.getPublicReceipt.mockResolvedValue(data)
    const wrapper = mount(Receipt, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    expect(wrapper.find('h1').text()).toBe('退款收据')
    expect(wrapper.find('.receipt-total').text()).toContain('¥30.00')
    expect(wrapper.find('.receipt-balance').text()).toContain('剩余待收 ¥50.00')
    expect(wrapper.text()).toContain('SJ1')
  })

  it('已退退款凭证显示已退金额和退款记录，不显示收款记录', async () => {
    apiMocks.getPublicReceipt.mockResolvedValue(refundReceipt(
      'paid',
      800,
      0,
      [{ amount: 800, method: '现金', paid_at: '2026-09-30 10:01', voucher_no: 'TK1', direction: 'out' }],
    ))
    const wrapper = mount(Receipt, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('退款账单凭证')
    expect(text).toContain('已退金额')
    expect(text).toContain('已退')
    expect(text).toContain('退款流水')
    expect(text).toContain('TK1')
    expect(text).not.toContain('收款记录')
    // 退钱的事盖「已收讫」是把退写成收。凭证上的章必须跟着资金方向走。
    expect(wrapper.find('.receipt-status').text()).toBe('已退讫')
  })

  it('部分退款显示部分退讫与待退金额', async () => {
    apiMocks.getPublicReceipt.mockResolvedValue(refundReceipt(
      'partial',
      300,
      500,
      [{ amount: 300, method: '微信', paid_at: '2026-09-30 10:01', voucher_no: 'TK2', direction: 'out' }],
    ))
    const wrapper = mount(Receipt, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('部分退讫')
    expect(text).toContain('待退')
    expect(text).toContain('退款流水')
    expect(text).not.toContain('收款记录')
  })
})

describe('Receipt 月中退租多缴', () => {
  it('已收 > 应收的收款凭证显示待收 0 与多缴说明，不再写「应退结余」', async () => {
    const data = refundReceipt('paid', 1000, -642.86)
    Object.assign(data.bill, { bill_no: 'ZD1', type_label: '租金', direction: 'in', is_refund: false, amount_due: 357.14, status: '已收' })
    apiMocks.getPublicReceipt.mockResolvedValue(data)
    const wrapper = mount(Receipt, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    const text = wrapper.find('.receipt-balance').text()
    expect(text).toContain('剩余待收 ¥0.00')
    expect(text).toContain('多缴 ¥642.86，已随押金退还/抵扣欠款')
    expect(text).not.toContain('应退结余')
    expect(text).not.toContain('−')
  })
})

describe('Receipt 押金块', () => {
  it('押金单部分收款时押金块标明是应收，不把应收写成实收', async () => {
    const data = refundReceipt('partial', 500, 1000)
    Object.assign(data.bill, {
      bill_no: 'YJ1', type_label: '押金', direction: 'in', is_refund: false, amount_due: 1500, status: '部分已收',
      charge_lines: [{ code: 'deposit', label: '押金', amount: 1500 }],
    })
    apiMocks.getPublicReceipt.mockResolvedValue(data)
    const wrapper = mount(Receipt, { global: { stubs: nuxtUIStubs() } })
    await flushPromises()
    const block = wrapper.find('.receipt-deposit').text()
    expect(block).toContain('本期押金（应收）')
    expect(block).toContain('¥1,500.00')
    expect(block).not.toContain('实收')
  })
})
