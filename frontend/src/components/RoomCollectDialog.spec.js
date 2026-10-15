import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { deferred, nuxtUIStubs } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({ listBills: vi.fn(), getBill: vi.fn(), payBill: vi.fn(), createReceipt: vi.fn() }))
const messages = vi.hoisted(() => ({ success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() }))
const confirmMock = vi.hoisted(() => vi.fn())
vi.mock('../api', () => apiMocks)
vi.mock('../services/feedback', () => ({ notify: messages, confirmAction: confirmMock }))

const { default: RoomCollectDialog } = await import('./RoomCollectDialog.vue')

const room = { id: 3, room_no: 'A101', current_lease: { id: 7, tenant_id: 70, tenant_name: '陈小兰', tenant_phone: '13800001122' } }
const bill = (id, over = {}) => ({
  id, lease_id: 7, tenant_id: 70, tenant_name: '陈小兰', room_id: 3, period: '2026-10', type_label: '租金', direction: 'in', is_refund: false,
  amount_due: 1000, amount_received: 0, due_date: `2026-10-${String(id).padStart(2, '0')}`, charge_lines: [], utility_missing: [], ...over,
})

const mountDialog = async (details) => {
  apiMocks.listBills.mockResolvedValue({ items: details })
  apiMocks.getBill.mockImplementation(async (id) => details.find((item) => item.id === id))
  const wrapper = mount(RoomCollectDialog, {
    props: { room, modelValue: true },
    global: { stubs: { ...nuxtUIStubs(), PaymentDrawer: true, ReceiptShareDialog: true, ChargeBreakdown: true } },
  })
  await flushPromises()
  return wrapper
}
const clickCollect = async (wrapper) => {
  await wrapper.find('[data-test="collect-all"]').trigger('click')
  await flushPromises()
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
})

describe('RoomCollectDialog 按房间收租', () => {
  it('逐笔展示等待、处理中与已登记，用户能看到批量收款进度', async () => {
    const wrapper = await mountDialog([bill(1), bill(2)])
    const first = deferred(), second = deferred()
    apiMocks.payBill.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)

    const collecting = wrapper.vm.collectAll()
    await flushPromises()
    expect(wrapper.find('[data-test="collect-progress"]').text()).toContain('第 1 / 2 笔，已收 0 笔')
    expect(wrapper.findAll('[data-test="collect-bill"]').map(row => row.text())).toEqual([
      expect.stringContaining('正在收款'),
      expect.stringContaining('等待收款'),
    ])

    first.resolve({ payment: { id: 11, amount: 1000 } })
    await flushPromises()
    expect(wrapper.find('[data-test="collect-progress"]').text()).toContain('第 2 / 2 笔，已收 1 笔')
    expect(wrapper.findAll('[data-test="collect-bill"]').map(row => row.text())).toEqual([
      expect.stringContaining('已登记'),
      expect.stringContaining('正在收款'),
    ])

    second.resolve({ payment: { id: 12, amount: 1000 } })
    await collecting
    expect(wrapper.find('[data-test="collect-done"]').text()).toContain('¥2,000.00')
    wrapper.unmount()
  })

  it('只取这间房的待收单，退还单不在里面，按应缴日从早到晚收', async () => {
    const wrapper = await mountDialog([bill(9), bill(2, { amount_received: 400 }), bill(5, { type_label: '押金退还', direction: 'out', is_refund: true })])
    expect(apiMocks.listBills).toHaveBeenCalledWith({ room_id: 3, status: 'unpaid', page_size: 100 })
    expect(wrapper.findAll('[data-test="collect-bill"]')).toHaveLength(2)
    expect(wrapper.find('[data-test="collect-all"]').text()).toContain('¥1,600.00')

    apiMocks.payBill.mockImplementation(async (id, body) => ({ payment: { id: id * 10, amount: body.amount } }))
    await clickCollect(wrapper)
    expect(apiMocks.payBill.mock.calls.map(([id, body]) => [id, body.amount, body.pay_method])).toEqual([[2, 600, 'cash'], [9, 1000, 'cash']])
    expect(wrapper.find('[data-test="collect-done"]').text()).toContain('¥1,600.00')
    expect(wrapper.emitted('success')).toHaveLength(1)
  })

  it('以前租客的欠款单独列出，不算进收齐', async () => {
    const wrapper = await mountDialog([bill(1), bill(2, { lease_id: 3, tenant_id: 30, tenant_name: '王五' })])
    expect(wrapper.findAll('[data-test="collect-bill"]')).toHaveLength(1)
    expect(wrapper.find('[data-test="collect-others"]').text()).toContain('王五')
    expect(wrapper.find('[data-test="collect-all"]').text()).toContain('¥1,000.00')
  })

  it('续约后的旧合同欠款按同一位租客算进收齐', async () => {
    const wrapper = await mountDialog([bill(1), bill(2, { lease_id: 6 })])
    expect(wrapper.findAll('[data-test="collect-bill"]')).toHaveLength(2)
    expect(wrapper.find('[data-test="collect-others"]').exists()).toBe(false)
  })

  it('中途失败：已收的列出，没收上的留在下面；重试沿用同一个幂等键', async () => {
    const details = [bill(1), bill(2)]
    const wrapper = await mountDialog(details)
    apiMocks.payBill
      .mockResolvedValueOnce({ payment: { id: 11, amount: 1000 } })
      .mockRejectedValueOnce(new Error('网络断了'))
    // 第一张已收：重新取数时只剩第二张
    apiMocks.listBills.mockResolvedValue({ items: [details[1]] })
    await clickCollect(wrapper)
    expect(messages.warning).toHaveBeenCalledWith(expect.stringContaining('已收 1 笔'))
    expect(wrapper.find('[data-test="collect-done"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="collect-left"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-test="collect-bill"]')).toHaveLength(1)
    expect(wrapper.vm.collectProgress[2]).toBe('error')

    const firstKey = apiMocks.payBill.mock.calls[1][1].idempotency_key
    apiMocks.payBill.mockResolvedValueOnce({ payment: { id: 12, amount: 1000 } })
    apiMocks.listBills.mockResolvedValue({ items: [] })
    await clickCollect(wrapper)
    expect(apiMocks.payBill.mock.calls[2][1].idempotency_key).toBe(firstKey)
    expect(wrapper.find('[data-test="collect-done"]').text()).toContain('¥2,000.00')
  })

  it('还没抄表时先确认；连点两下只弹一个确认框，选「先不收」就不收', async () => {
    const wrapper = await mountDialog([bill(1, { utility_missing: ['electric', 'water'] })])
    expect(wrapper.find('[data-test="collect-warning"]').text()).toContain('电表读数和水费还没录')
    let answer
    confirmMock.mockImplementation(() => new Promise((resolve) => { answer = resolve }))
    await wrapper.find('[data-test="collect-all"]').trigger('click')
    await wrapper.find('[data-test="collect-all"]').trigger('click')
    expect(confirmMock).toHaveBeenCalledTimes(1)
    answer(false)
    await flushPromises()
    expect(apiMocks.payBill).not.toHaveBeenCalled()
  })

  it('收款方式按上次的来，收完记住', async () => {
    localStorage.setItem('pay-method', 'wechat')
    const wrapper = await mountDialog([bill(1)])
    apiMocks.payBill.mockResolvedValue({ payment: { id: 11, amount: 1000 } })
    await clickCollect(wrapper)
    expect(apiMocks.payBill.mock.calls[0][1].pay_method).toBe('wechat')
    expect(localStorage.getItem('pay-method')).toBe('wechat')
  })

  it('没有要收的钱时说清楚', async () => {
    const wrapper = await mountDialog([])
    expect(wrapper.find('[data-test="collect-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="collect-all"]').exists()).toBe(false)
  })
})
