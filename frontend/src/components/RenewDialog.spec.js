import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { deferred } from '../test/nuxtUIStubs'
import { nuxtUIStubs } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({ renewLease: vi.fn() }))
const messages = vi.hoisted(() => ({ success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() }))
const metaMock = vi.hoisted(() => ({
  limits: { importMaxMb: 2, moneyMax: 99999999.99, areaMax: 9999.99, readingMax: 9999999999.99 },
  ensure: vi.fn(),
}))

vi.mock('../api', () => apiMocks)
vi.mock('../stores/meta', () => ({ useMetaStore: () => metaMock }))
vi.mock('../services/feedback', () => ({ notify: messages }))

const { default: RenewDialog } = await import('./RenewDialog.vue')

const lease = (overrides = {}) => ({
  id: 5,
  lease_no: 'HT-5',
  room_no: '101',
  end_date: '2027-08-31',
  rent_price: 1200,
  deposit: 1200,
  payment_cycle: 'monthly',
  ...overrides,
})

// 弹窗的预填挂在 watch(visible) 上（非 immediate），所以先以关闭态挂载再打开
const mountView = async (props = {}) => {
  const wrapper = mount(RenewDialog, {
    props: { lease: lease(), modelValue: false, ...props },
    global: { stubs: nuxtUIStubs() },
  })
  await wrapper.setProps({ modelValue: true })
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  metaMock.ensure.mockResolvedValue()
  apiMocks.renewLease.mockReset()
  apiMocks.renewLease.mockResolvedValue({ id: 6 })
})

describe('RenewDialog 续约表单', () => {
  it('打开时按原合同预填，默认再续一年', async () => {
    const wrapper = await mountView()
    expect(wrapper.vm.form.end_date).toBe('2028-08-31')
    expect(wrapper.vm.form.rent_price).toBe(1200)
  })

  it('月租下限为 1、押金下限为 0，两者都接后端下发的入库上限', async () => {
    const wrapper = await mountView()
    const numericFields = wrapper.findAllComponents({ name: 'InputNumber' })
    const mins = numericFields.map((node) => String(node.props('min')))
    const maxes = numericFields.map((node) => String(node.props('max')))
    // 月付 1200 的原合同：月租下限 1（后端 RenewIn 是 gt=0，填 0 必然 422）
    expect(mins).toContain('1')
    expect(mins).toContain('0')
    expect(maxes).toContain(String(metaMock.limits.moneyMax))
  })

  it('续至日期最早只能选原合同结束日的次日', async () => {
    const wrapper = await mountView()
    expect(wrapper.vm.nextStartDate).toBe('2027-09-01')
  })

  it('续约失败时不弹成功提示、不关闭弹窗，loading 会复位', async () => {
    apiMocks.renewLease.mockRejectedValueOnce(new Error('boom'))
    const wrapper = await mountView()
    await expect(wrapper.vm.submit()).resolves.toBeUndefined()
    expect(messages.success).not.toHaveBeenCalled()
    expect(wrapper.emitted('success')).toBeUndefined()
    expect(wrapper.vm.visible).toBe(true)
    expect(wrapper.vm.saving).toBe(false)
  })

  it('续约成功才关闭弹窗并通知父组件刷新', async () => {
    const wrapper = await mountView()
    const pending = deferred()
    apiMocks.renewLease.mockReturnValueOnce(pending.promise)
    wrapper.vm.form.rent_price = 1500
    const saving = wrapper.vm.submit()
    await flushPromises()
    expect(wrapper.vm.saving).toBe(true)
    expect(apiMocks.renewLease).toHaveBeenCalledWith(5, expect.objectContaining({ rent_price: 1500 }))

    pending.resolve({ id: 6, lease_no: 'HT20270901001', start_date: '2027-09-01' })
    await saving
    // C-20：告诉用户新合同号和生效日
    expect(messages.success).toHaveBeenCalledWith(expect.stringContaining('HT20270901001'))
    expect(wrapper.emitted('success')).toEqual([[{ id: 6, lease_no: 'HT20270901001', start_date: '2027-09-01' }]])
    expect(wrapper.vm.visible).toBe(false)
  })

  it('D1：只有月付，不摆改不了的「付款周期」框；续约提交 monthly', async () => {
    const wrapper = await mountView()
    expect(wrapper.find('[data-test="payment-cycle"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('付款周期')
    await wrapper.vm.submit()
    expect(apiMocks.renewLease).toHaveBeenCalledWith(5, expect.objectContaining({ payment_cycle: 'monthly' }))
  })

  it('D8：没有固定费用输入，提交里不带 fixed_fees', async () => {
    const wrapper = await mountView()
    expect(wrapper.text()).not.toContain('固定费用')
    await wrapper.vm.submit()
    const payload = apiMocks.renewLease.mock.calls[0][1]
    expect(payload).not.toHaveProperty('fixed_fees')
  })

  it('清空月租不会静默沿用原值', async () => {
    const wrapper = await mountView()
    wrapper.vm.form.rent_price = undefined
    await wrapper.vm.submit()
    expect(apiMocks.renewLease).not.toHaveBeenCalled()
    // 错误落在月租这一栏上，不是右上角一条提示
    expect(wrapper.vm.problem).toEqual({ field: 'rent_price', message: '请填写月租，金额需大于 0' })
    expect(messages.warning).not.toHaveBeenCalled()
  })

  it('选「续 6 个月」自动算到期日；手改到期日就转成自定义', async () => {
    const wrapper = await mountView()
    const select = wrapper.findAllComponents({ name: 'USelect' })[0]
    await select.vm.$emit('update:modelValue', 6)
    expect(wrapper.vm.form.term_months).toBe(6)
    expect(wrapper.vm.form.end_date).toBe('2028-02-29')
    await wrapper.find('input[type="date"]').setValue('2028-03-10')
    expect(wrapper.vm.form.term_months).toBe(0)
  })

  it('填过内容就算改过：点外面关闭前要先问', async () => {
    const wrapper = await mountView()
    expect(wrapper.vm.dirty).toBe(false)
    wrapper.vm.form.rent_price = 1500
    expect(wrapper.vm.dirty).toBe(true)
  })
})

describe('RenewDialog 电费押金与入住人数', () => {
  const withElectric = () => lease({ electric_deposit: 300, electric_deposit_paid: 300, adults: 2, children: 1 })

  it('打开时带出原合同电费押金与大人/小孩数，未改动时不传这些字段', async () => {
    const wrapper = await mountView({ lease: withElectric() })
    expect(wrapper.vm.form.electric_deposit).toBe(300)
    expect(wrapper.vm.form.adults).toBe(2)
    expect(wrapper.vm.form.children).toBe(1)
    await wrapper.vm.submit()
    const payload = apiMocks.renewLease.mock.calls[0][1]
    expect(payload).not.toHaveProperty('electric_deposit')
    expect(payload).not.toHaveProperty('adults')
    expect(payload).not.toHaveProperty('children')
    expect(payload).not.toHaveProperty('occupants')
  })

  it('改动后按数字提交，只传改了的项', async () => {
    const wrapper = await mountView({ lease: withElectric() })
    wrapper.vm.form.electric_deposit = 500
    wrapper.vm.form.children = 0
    await wrapper.vm.submit()
    const payload = apiMocks.renewLease.mock.calls[0][1]
    expect(payload).toEqual(expect.objectContaining({ electric_deposit: 500, children: 0 }))
    expect(payload).not.toHaveProperty('adults')
  })

  it('原合同电费押金为 null（待补开）时，明确填 0 也会提交', async () => {
    const wrapper = await mountView({ lease: lease({ electric_deposit: null, adults: 1, children: 0 }) })
    expect(wrapper.vm.form.electric_deposit).toBeNull()
    await wrapper.vm.submit()
    expect(apiMocks.renewLease.mock.calls[0][1]).not.toHaveProperty('electric_deposit')
    wrapper.vm.form.electric_deposit = 0
    await wrapper.vm.submit()
    expect(apiMocks.renewLease.mock.calls[1][1]).toEqual(expect.objectContaining({ electric_deposit: 0 }))
  })

  it('老合同没有小孩字段时小孩默认 0', async () => {
    const wrapper = await mountView({ lease: lease({ adults: 1 }) })
    expect(wrapper.vm.form.children).toBe(0)
  })

  it('电费押金与大人留空视为沿用原合同，不传', async () => {
    const wrapper = await mountView({ lease: withElectric() })
    wrapper.vm.form.electric_deposit = null
    wrapper.vm.form.adults = null
    await wrapper.vm.submit()
    const payload = apiMocks.renewLease.mock.calls[0][1]
    expect(payload).not.toHaveProperty('electric_deposit')
    expect(payload).not.toHaveProperty('adults')
    expect(payload).not.toHaveProperty('children')
  })

  it('大人/小孩越界或非整数给中文提示', async () => {
    const wrapper = await mountView({ lease: withElectric() })
    for (const value of [0, 21, 2.5]) {
      wrapper.vm.form.adults = value
      await wrapper.vm.submit()
      expect(wrapper.vm.problem).toEqual({ field: 'adults', message: '入住大人数需为 1-20 的整数' })
    }
    wrapper.vm.form.adults = 2
    wrapper.vm.form.children = 21
    await wrapper.vm.submit()
    expect(wrapper.vm.problem).toEqual({ field: 'children', message: '入住小孩数需为 0-20 的整数' })
    expect(apiMocks.renewLease).not.toHaveBeenCalled()
  })

  it('电费押金为负数时拒绝', async () => {
    const wrapper = await mountView({ lease: withElectric() })
    wrapper.vm.form.electric_deposit = -5
    await wrapper.vm.submit()
    expect(apiMocks.renewLease).not.toHaveBeenCalled()
    expect(wrapper.vm.problem).toEqual({ field: 'electric_deposit', message: '电费押金需在 0 到 99999999.99 元之间' })
  })
})
