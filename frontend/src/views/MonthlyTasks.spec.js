import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import { nuxtUIStubs, slotStub } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({ getMonthlyTasks: vi.fn(), generateBills: vi.fn() }))
const messages = vi.hoisted(() => ({ success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() }))
const confirmMock = vi.hoisted(() => vi.fn())
const userMock = vi.hoisted(() => ({ isAdmin: true }))
vi.mock('../api', () => apiMocks)
vi.mock('../services/feedback', () => ({ notify: messages, confirmAction: confirmMock }))
vi.mock('../stores/user', () => ({ useUserStore: () => userMock }))

const { default: MonthlyTasks } = await import('./MonthlyTasks.vue')

const PaymentDrawerStub = defineComponent({
  name: 'PaymentDrawer', props: { billId: { type: Number, default: null }, modelValue: Boolean },
  setup: (props) => () => h('div', { 'data-test': 'drawer', 'data-bill': props.billId ?? '' }),
})
const rows = () => [
  { lease_id: 1, room_id: 1, room_no: 'A101', courtyard_name: '东院', tenant_name: '陈小兰', missing: ['electric'], locked: false, bill: { id: 11, status: 'unpaid', remaining: 1200 } },
  { lease_id: 2, room_id: 2, room_no: 'A102', courtyard_name: '东院', tenant_name: '王五', missing: [], locked: false, bill: null },
]
const mountPage = async (data = rows()) => {
  apiMocks.getMonthlyTasks.mockResolvedValue({ period: '2026-10', rows: data })
  const wrapper = mount(MonthlyTasks, {
    global: { stubs: { ...nuxtUIStubs(), PeriodInput: true, PageHeader: slotStub('PageHeader'), PaymentDrawer: PaymentDrawerStub } },
  })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  userMock.isAdmin = true
})

describe('MonthlyTasks 本月要做的事', () => {
  it('三步各列还没做的户，第一个没做完的步骤是当前步骤', async () => {
    const wrapper = await mountPage()
    expect(apiMocks.getMonthlyTasks).toHaveBeenCalledWith({ period: expect.stringMatching(/^\d{4}-\d{2}$/) })
    const meter = wrapper.find('[data-test="step-meter"]')
    expect(meter.classes()).toContain('step-current')
    expect(meter.text()).toContain('还差 1 户没录（共 2 户）')
    expect(meter.text()).toContain('还没录：电表读数')
    expect(wrapper.find('[data-test="step-bill"]').text()).toContain('A102')
    const rent = wrapper.find('[data-test="step-rent"]')
    expect(rent.text()).toContain('还差 1 户没收齐')
    expect(rent.find('[data-test="pending-warn"]').exists()).toBe(true)
  })

  it('收租列表点「收款」打开这户的收款弹窗', async () => {
    const wrapper = await mountPage()
    const pay = wrapper.find('[data-test="step-rent"]').findAll('button').find((button) => button.text() === '收款')
    await pay.trigger('click')
    expect(wrapper.find('[data-test="drawer"]').attributes('data-bill')).toBe('11')
  })

  it('管理员确认后生成本月账单并重新取数；都生成过时说明', async () => {
    const wrapper = await mountPage()
    confirmMock.mockResolvedValue(true)
    apiMocks.generateBills.mockResolvedValue({ created_count: 0, skipped_count: 0 })
    await wrapper.find('[data-test="generate-bills"]').trigger('click')
    await flushPromises()
    expect(apiMocks.generateBills).toHaveBeenCalledWith('2026-10')
    expect(messages.info).toHaveBeenCalledWith('2026-10 的账单之前都生成过了')
    expect(apiMocks.getMonthlyTasks).toHaveBeenCalledTimes(2)
  })

  it('取消确认就不生成', async () => {
    const wrapper = await mountPage()
    confirmMock.mockResolvedValue(false)
    await wrapper.find('[data-test="generate-bills"]').trigger('click')
    await flushPromises()
    expect(apiMocks.generateBills).not.toHaveBeenCalled()
  })

  it('房管员看不到生成按钮，提示找管理员', async () => {
    userMock.isAdmin = false
    const wrapper = await mountPage()
    expect(wrapper.find('[data-test="generate-bills"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="step-bill"]').text()).toContain('请联系管理员')
  })

  it('没有在租房间时显示空态', async () => {
    const wrapper = await mountPage([])
    expect(wrapper.text()).toContain('没有在租的房间')
    expect(wrapper.find('[data-test="step-meter"]').exists()).toBe(false)
  })
})
