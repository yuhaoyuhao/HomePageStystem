import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import { nuxtUIStubs, slotStub } from '../test/nuxtUIStubs'
import { periodStr } from '../utils/format'

const apiMocks = vi.hoisted(() => ({ getMonthlyTasks: vi.fn(), generateBills: vi.fn() }))
const messages = vi.hoisted(() => ({ success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() }))
const confirmMock = vi.hoisted(() => vi.fn())
const userMock = vi.hoisted(() => ({ isAdmin: true }))
const routeMock = vi.hoisted(() => ({ query: {} }))
vi.mock('vue-router', () => ({ useRoute: () => routeMock }))
vi.mock('../api', () => apiMocks)
vi.mock('../services/feedback', () => ({ notify: messages, confirmAction: confirmMock }))
vi.mock('../stores/user', () => ({ useUserStore: () => userMock }))

const { default: MonthlyTasks } = await import('./MonthlyTasks.vue')

const PaymentDrawerStub = defineComponent({
  name: 'PaymentDrawer', props: { billId: { type: Number, default: null }, nextBillId: { type: Number, default: null }, modelValue: Boolean },
  emits: ['next', 'success', 'update:modelValue'],
  setup: (props) => () => h('div', { 'data-test': 'drawer', 'data-bill': props.billId ?? '', 'data-next': props.nextBillId ?? '' }),
})
const rows = () => [
  { lease_id: 1, room_id: 1, room_no: 'A101', courtyard_name: '东院', tenant_name: '陈小兰', missing: ['electric'], locked: false, bill: { id: 11, status: 'unpaid', remaining: 1200 } },
  { lease_id: 2, room_id: 2, room_no: 'A102', courtyard_name: '东院', tenant_name: '王五', missing: [], locked: false, bill: null },
]
const mountPage = async (data = rows()) => {
  apiMocks.getMonthlyTasks.mockImplementation(async ({ period }) => ({ period, rows: data }))
  const wrapper = mount(MonthlyTasks, {
    global: { stubs: { ...nuxtUIStubs(), PageHeader: slotStub('PageHeader'), PaymentDrawer: PaymentDrawerStub } },
  })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  userMock.isAdmin = true
  routeMock.query = {}
})

describe('MonthlyTasks 本月要做的事', () => {
  it('账期框仍是非法草稿时不按已加载月份生成账单', async () => {
    const wrapper = await mountPage()
    wrapper.getComponent({ name: 'PeriodInput' }).getComponent({ name: 'Input' }).vm.$emit('update:modelValue', '下个月')
    await wrapper.get('[data-test="generate-bills"]').trigger('click')
    expect(apiMocks.generateBills).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it('从首页待办进入时沿用指定账期', async () => {
    routeMock.query = { period: '2026-08' }
    const wrapper = await mountPage()
    expect(apiMocks.getMonthlyTasks).toHaveBeenCalledWith({ period: '2026-08' })
    wrapper.unmount()
  })
  it('三步各列还没做的户，第一个没做完的步骤是当前步骤', async () => {
    const wrapper = await mountPage()
    expect(apiMocks.getMonthlyTasks).toHaveBeenCalledWith({ period: expect.stringMatching(/^\d{4}-\d{2}$/) })
    const meter = wrapper.find('[data-test="step-meter"]')
    expect(meter.classes()).toContain('step-current')
    expect(meter.text()).toContain('还差 1 户没录（共 2 户）')
    expect(meter.text()).toContain('待录 电表读数')
    expect(wrapper.find('[data-test="step-bill"]').text()).toContain('A102')
    const rent = wrapper.find('[data-test="step-rent"]')
    expect(rent.text()).toContain('还差 1 户没收齐')
    expect(rent.find('[data-test="pending-warn"]').exists()).toBe(true)
  })

  it('流程条一行读完三步进度：数字是「做完 / 总数」，当前步骤与步骤卡是同一步', async () => {
    const wrapper = await mountPage()
    const meter = wrapper.find('[data-test="pipe-meter"]')
    expect(meter.classes()).toContain('is-current')
    expect(meter.text()).toContain('1/ 2 户')
    expect(meter.text()).toContain('还差 1 户')
    expect(wrapper.find('[data-test="pipe-bill"]').classes()).not.toContain('is-current')
    // 收租的总数是「已出账的户」，不是全部在租户：没出账的那户还谈不上收
    expect(wrapper.find('[data-test="pipe-rent"]').text()).toContain('0/ 1 户')
    // 前一步没做完，通往下一步的连接点不变绿
    expect(wrapper.findAll('.pipe-link.is-done')).toHaveLength(0)
  })

  it('三步都做完时流程条全绿，且没有当前步骤', async () => {
    const wrapper = await mountPage([
      { lease_id: 1, room_id: 1, room_no: 'A101', courtyard_name: '东院', tenant_name: '张三', missing: [], locked: true, bill: { id: 11, remaining: 0 } },
    ])
    expect(wrapper.findAll('.pipe-step.is-done')).toHaveLength(3)
    expect(wrapper.findAll('.pipe-step.is-current')).toHaveLength(0)
    expect(wrapper.findAll('.pipe-link.is-done')).toHaveLength(2)
    expect(wrapper.find('[data-test="pipe-rent"]').text()).toContain('已完成')
  })

  it('收租列表点「收款」打开这户的收款弹窗', async () => {
    const wrapper = await mountPage()
    const pay = wrapper.find('[data-test="step-rent"]').findAll('button').find((button) => button.text() === '收款')
    await pay.trigger('click')
    expect(wrapper.find('[data-test="drawer"]').attributes('data-bill')).toBe('11')
  })

  it('出账幂等：点了直接生成，不再问「确定吗」，然后重新取数；都生成过时说明', async () => {
    const wrapper = await mountPage()
    apiMocks.generateBills.mockResolvedValue({ created_count: 0, skipped_count: 0 })
    await wrapper.find('[data-test="generate-bills"]').trigger('click')
    await flushPromises()
    expect(confirmMock).not.toHaveBeenCalled()
    expect(apiMocks.generateBills).toHaveBeenCalledWith(periodStr())
    expect(messages.info).toHaveBeenCalledWith(`${periodStr()} 的账单之前都出好了，这次没有新生成的`)
    expect(apiMocks.getMonthlyTasks).toHaveBeenCalledTimes(2)
  })

  it('被跳过的合同写进常驻提示，不让它 5 秒就消失', async () => {
    const wrapper = await mountPage()
    apiMocks.generateBills.mockResolvedValue({ created_count: 1, skipped_count: 1, skipped: [{ lease_no: 'HT20260001' }] })
    await wrapper.find('[data-test="generate-bills"]').trigger('click')
    await flushPromises()
    expect(messages.error).toHaveBeenCalledWith(expect.stringContaining('HT20260001'))
  })

  it('做完的步骤不再摆按钮', async () => {
    const wrapper = await mountPage([
      { lease_id: 1, room_id: 1, room_no: 'A101', courtyard_name: '东院', tenant_name: '张三', missing: [], locked: false, bill: { id: 11, remaining: 300 } },
    ])
    expect(wrapper.find('[data-test="generate-bills"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="step-meter"]').text()).not.toContain('去抄表')
  })

  it('抄表这步每户能直接去抄；收租那步「还没抄表」也点得进去', async () => {
    const wrapper = await mountPage([{ ...rows()[0], courtyard_id: 3 }])
    const link = wrapper.get('[data-test="step-meter"] [data-test="meter-row-link"]')
    expect(link.exists()).toBe(true)
    expect(wrapper.vm.meterLink({ ...rows()[0], courtyard_id: 3 })).toEqual({ path: '/meters', query: { period: periodStr(), courtyard_id: 3, room_id: 1, lease_id: 1 } })
  })

  it('收款时把下一户的单交给收据弹窗，收完接着收', async () => {
    const two = [rows()[0], { ...rows()[0], lease_id: 3, room_id: 3, room_no: 'A103', bill: { id: 13, status: 'unpaid', remaining: 900 } }]
    const wrapper = await mountPage(two)
    const pay = wrapper.find('[data-test="step-rent"]').findAll('button').find((button) => button.text() === '收款')
    await pay.trigger('click')
    expect(wrapper.find('[data-test="drawer"]').attributes('data-next')).toBe('13')
    wrapper.getComponent(PaymentDrawerStub).vm.$emit('next', 13)
    await flushPromises()
    expect(wrapper.find('[data-test="drawer"]').attributes('data-bill')).toBe('13')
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
