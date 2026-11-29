import { beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { noopStub, nuxtUIStubs, slotStub as uiSlotStub } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({
  getMeterSheet: vi.fn(),
  batchMeter: vi.fn(),
  batchWaterCharges: vi.fn(),
  deleteWaterCharge: vi.fn(),
}))
const messages = vi.hoisted(() => ({
  success: vi.fn(),
  warning: vi.fn(),
  error: vi.fn(),
}))
const feedback = vi.hoisted(() => ({ confirmAction: vi.fn(), notify: messages }))
const meta = vi.hoisted(() => ({ courtyards: [], limits: { readingMax: 9999999999.99, moneyMax: 99999999.99, areaMax: 9999.99, importMaxMb: 2 }, ensure: vi.fn() }))

vi.mock('../api', () => apiMocks)
vi.mock('../services/feedback', () => feedback)
const routeHolder = vi.hoisted(() => ({ value: { query: {} } }))
vi.mock('vue-router', () => ({ onBeforeRouteLeave: vi.fn(), useRoute: () => routeHolder.value }))
vi.mock('../stores/meta', () => ({ useMetaStore: () => meta }))
// 简洁模式的唯一来源是 app store；页面不再读 <html> 上的 class
const appMock = vi.hoisted(() => ({ simpleHome: false }))
vi.mock('../stores/app', () => ({ useAppStore: () => appMock }))

const { default: MeterSheet } = await import('./MeterSheet.vue')

const mountOptions = {
  global: {
    stubs: {
      ...nuxtUIStubs(),
      PageHeader: uiSlotStub('PageHeader'),
      LoadState: uiSlotStub('LoadState'),
      StateMarker: noopStub('StateMarker'),
      RoomCode: noopStub('RoomCode'),
      AmountValue: noopStub('AmountValue'),
    },
  },
}

// 水费格：抄表 sheet 的 v2 结构（大人、小孩分开计价，金额为数字）；无记录时 charge_id/adults/children/amount/mode 为 null
const waterCell = (overrides = {}) => ({
  charge_id: null, adults: null, children: null, adult_price: null, child_price: null, amount: null, mode: null,
  default_adults: 2, default_children: 0, default_adult_price: 15, default_child_price: 5,
  legacy_reading_id: null, legacy_amount: null, locked: false, ...overrides,
})
const savedWater = (overrides = {}) => waterCell({ charge_id: 501, adults: 2, children: 0, adult_price: 15, child_price: 5, amount: 30, mode: 'persons', ...overrides })
const savedCharge = (overrides = {}) => ({ id: 900, lease_id: 11, room_id: 1, billing_month: '2026-10', adults: 2, children: 0, adult_price: 15, child_price: 5, amount: 30, mode: 'persons', locked: false, ...overrides })

const sheet = () => [{
  room_id: 1,
  lease_id: 11,
  room_no: '101',
  tenant_name: '张三',
  water: savedWater(),
  electric: { reading: 20, previous_reading: 19, unit_price: 0.6, locked: false },
}]

const deferred = () => {
  let resolve
  let reject
  const promise = new Promise((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.removeItem('meter-entry-mode')
  localStorage.removeItem('meter-room-order:v1')
  appMock.simpleHome = false
  routeHolder.value = reactive({ query: {} })
  meta.ensure.mockResolvedValue()
  feedback.confirmAction.mockResolvedValue(true)
  apiMocks.batchMeter.mockResolvedValue({ created: 0, updated: 0, errors: [] })
  apiMocks.batchWaterCharges.mockResolvedValue({ saved: [], errors: [] })
})

describe('MeterSheet 抄表上下文与批量保存', () => {
  it('账期框保留非法月份时不把读数写回旧月份', async () => {
    apiMocks.getMeterSheet.mockResolvedValue(sheet())
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.rows[0].electric.edit = 21
    wrapper.getComponent({ name: 'PeriodInput' }).getComponent({ name: 'Input' }).vm.$emit('update:modelValue', '下个月')
    await wrapper.vm.save()
    expect(apiMocks.batchMeter).not.toHaveBeenCalled()
    expect(apiMocks.batchWaterCharges).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it('切换账期加载期间清空旧 rows，保存不会把旧读数写入新账期', async () => {
    const nextSheet = deferred()
    apiMocks.getMeterSheet
      .mockResolvedValueOnce(sheet())
      .mockReturnValueOnce(nextSheet.promise)
    const wrapper = mount(MeterSheet, { ...mountOptions, attachTo: document.body })
    await flushPromises()

    wrapper.vm.rows[0].electric.edit = 21
    wrapper.vm.period = '2099-01'
    const changing = wrapper.vm.onContextChange()
    await flushPromises()

    expect(wrapper.vm.rows).toHaveLength(0)
    await wrapper.vm.save()
    expect(apiMocks.batchMeter).not.toHaveBeenCalled()
    expect(apiMocks.batchWaterCharges).not.toHaveBeenCalled()

    nextSheet.resolve(sheet())
    await changing
    expect(apiMocks.getMeterSheet).toHaveBeenLastCalledWith({ period: '2099-01', courtyard_id: undefined })
  })

  it('部分失败保留失败输入和具体原因，重试只提交失败项', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([
      sheet()[0],
      { ...sheet()[0], room_id: 2, lease_id: 12, room_no: '102' },
    ])
    apiMocks.batchMeter
      .mockResolvedValueOnce({
        created: 1,
        updated: 0,
        errors: [{ room_id: 1, lease_id: 11, meter_type: 'electric', error: '本次读数不能小于上次读数（19）' }],
      })
      .mockResolvedValueOnce({ created: 0, updated: 1, errors: [] })
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()

    wrapper.vm.rows[0].electric.edit = 18
    wrapper.vm.rows[1].electric.edit = 21
    await wrapper.vm.save()
    await flushPromises()

    expect(wrapper.vm.rows[1].electric.__original).toBe(21)
    expect(wrapper.vm.rows[0].electric.edit).toBe(18)
    expect(wrapper.vm.rows[0].electric.error).toContain('不能小于上次读数')
    expect(wrapper.vm.dirtyCount).toBe(1)
    expect(wrapper.find('.meter-save-result').text()).toContain('本次保存：1 项成功，1 项失败')

    await wrapper.vm.save()
    await flushPromises()
    const retriedItems = apiMocks.batchMeter.mock.calls[1][0].items
    expect(retriedItems).toEqual([
      expect.objectContaining({ room_id: 1, meter_type: 'electric', reading: 18 }),
    ])
    expect(wrapper.vm.dirtyCount).toBe(0)
    expect(wrapper.find('.meter-save-result').text()).toContain('本次保存：1 项成功')
  })

  it('未保存、预填待确认和已锁定同时出现时分别提示，批量保存只计可提交项', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([
      { ...sheet()[0], water: waterCell() },
      { ...sheet()[0], room_id: 2, lease_id: 12, room_no: '102', water: savedWater({ locked: true }), electric: { ...sheet()[0].electric, locked: true } },
    ])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.rows[0].electric.edit = 21
    await flushPromises()

    expect(wrapper.find('.context-status').text()).toContain('1 项还没保存')
    expect(wrapper.find('.context-status').text()).toContain('1 户水费按合同人数算好了，保存即可')
    expect(wrapper.findAll('.desktop-only .meter-status')[0].text()).toContain('未保存')
    expect(wrapper.findAll('.desktop-only .meter-status')[0].text()).toContain('水费已算好，待保存')
    expect(wrapper.findAll('.desktop-only .meter-status')[1].text()).toContain('已收齐，不能改')
    expect(wrapper.vm.saveCount).toBe(2)
    // 顶部四格与表格同一优先级：锁定的房间只计「已结算锁定」，不再落进已录入
    expect(wrapper.find('.ct.locked .num').text()).toBe('1')
    expect(wrapper.find('.ct.prefill .num').text()).toBe('1')
    expect(wrapper.find('.ct.done .num').text()).toBe('0')
    wrapper.unmount()
  })

  it('没有可保存的项时不显示底部保存条，改了一格才出现', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([{ ...sheet()[0], water: savedWater() }])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    expect(wrapper.vm.saveCount).toBe(0)
    expect(wrapper.find('.meter-save-bar').exists()).toBe(false)

    wrapper.vm.rows[0].electric.edit = 21
    await flushPromises()
    expect(wrapper.find('.meter-save-bar').text()).toContain('改了 1 项')
    wrapper.unmount()
  })

  it('一类请求失败而另一类成功时，页面保留成功与未确认数量及失败输入', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([{ ...sheet()[0], water: waterCell() }])
    apiMocks.batchMeter.mockResolvedValue({ created: 0, updated: 1, errors: [] })
    apiMocks.batchWaterCharges.mockRejectedValueOnce(Object.assign(new Error('network'), { isAxiosError: true, __notified: true }))
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.rows[0].electric.edit = 21
    await wrapper.vm.save()
    await flushPromises()

    expect(wrapper.find('.meter-save-result').text()).toContain('1 项成功，1 项结果未确认')
    expect(wrapper.vm.rows[0].electric.__original).toBe(21)
    expect(wrapper.vm.rows[0].water.error).toContain('结果未确认')
    expect(wrapper.vm.pendingWaterCount).toBe(1)
    wrapper.unmount()
  })

  it('电表返回的成功数不完整时保留输入，不报保存成功', async () => {
    apiMocks.getMeterSheet.mockResolvedValue(sheet())
    apiMocks.batchMeter.mockResolvedValue({ created: 0, updated: 0, errors: [] })
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.rows[0].electric.edit = 21
    await wrapper.vm.save()
    await flushPromises()

    expect(wrapper.vm.rows[0].electric.__original).toBe(20)
    expect(wrapper.vm.dirtyCount).toBe(1)
    expect(wrapper.find('.meter-save-result').text()).toContain('0 项成功，1 项结果未确认')
    expect(messages.success).not.toHaveBeenCalled()
    expect(messages.warning).toHaveBeenCalledWith(expect.stringContaining('1 项结果未确认'))
    wrapper.unmount()
  })

  it('真实 UInputNumber 输入事件更新 dirty 值并进入保存 payload', async () => {
    apiMocks.getMeterSheet.mockResolvedValue(sheet())
    apiMocks.batchMeter.mockResolvedValue({ created: 0, updated: 1, errors: [] })
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()

    const electricInput = wrapper.find('input[aria-label="101本次度读数"]')
    expect(electricInput.exists()).toBe(true)
    await electricInput.setValue('21')
    await flushPromises()

    expect(wrapper.vm.rows[0].electric.edit).toBe(21)
    expect(wrapper.vm.dirtyCount).toBe(1)
    await wrapper.vm.save()
    expect(apiMocks.batchMeter).toHaveBeenCalledWith({
      period: wrapper.vm.loadedPeriod,
      items: [expect.objectContaining({ room_id: 1, meter_type: 'electric', reading: 21 })],
    })
    // 水费没动：不发水费请求
    expect(apiMocks.batchWaterCharges).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('已结算读数的真实输入框锁定，输入事件不会改变值或 dirty 状态', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([{
      ...sheet()[0],
      water: savedWater({ locked: true }),
      electric: { ...sheet()[0].electric, locked: true },
    }])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()

    const electricInput = wrapper.find('input[aria-label="101本次度读数"]')
    expect(electricInput.attributes('disabled')).toBeDefined()
    // 锁定的水费只读展示，不出输入框
    expect(wrapper.find('input[aria-label="101本月水费大人数"]').exists()).toBe(false)
    expect(wrapper.find('.desktop-only .water-cell.locked').text()).toContain('大人 2')
    expect(wrapper.vm.rows[0].electric.edit).toBe(20)
    expect(wrapper.vm.saveCount).toBe(0)
    expect(apiMocks.batchMeter).not.toHaveBeenCalled()
  })

  it('Enter 在真实输入框之间跳格，不依赖旧 Element Plus 私有 class', async () => {
    apiMocks.getMeterSheet.mockResolvedValue(sheet())
    const wrapper = mount(MeterSheet, { ...mountOptions, attachTo: document.body })
    await flushPromises()

    const inputs = wrapper.findAll('input[data-meter-input]')
    expect(inputs.length).toBeGreaterThanOrEqual(2)
    inputs.forEach((input) => Object.defineProperty(input.element, 'offsetParent', { configurable: true, value: {} }))
    inputs[0].element.focus()
    inputs[0].element.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', bubbles: true }))
    await flushPromises()
    expect(document.activeElement).toBe(inputs[1].element)
    wrapper.unmount()
  })
})

describe('MeterSheet 逐户抄表模式（适老）', () => {
  it('简洁模式优先进入逐户抄表，即使之前记住了整页录入', async () => {
    localStorage.setItem('meter-entry-mode', 'table')
    appMock.simpleHome = true
    apiMocks.getMeterSheet.mockResolvedValue(sheet())
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    expect(wrapper.vm.entryMode).toBe('guided')
    expect(wrapper.find('.guided-card').exists()).toBe(true)
    wrapper.unmount()
  })

  it('逐户模式只显示当前户，保存成功后进入下一户', async () => {
    localStorage.setItem('meter-entry-mode', 'guided')
    apiMocks.getMeterSheet.mockResolvedValue([
      sheet()[0],
      { ...sheet()[0], room_id: 2, lease_id: 12, room_no: '102', tenant_name: '李四' },
    ])
    apiMocks.batchMeter.mockResolvedValue({ created: 0, updated: 1, errors: [] })
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()

    expect(wrapper.vm.entryMode).toBe('guided')
    expect(wrapper.vm.guidedRow.room_no).toBe('101')
    expect(wrapper.vm.guidedRow.room_no).not.toBe('102')
    wrapper.vm.guidedRow.electric.edit = 21
    await wrapper.vm.save()
    await flushPromises()

    expect(apiMocks.batchMeter).toHaveBeenCalledWith(expect.objectContaining({
      items: [expect.objectContaining({ room_id: 1, lease_id: 11, reading: 21 })],
    }))
    expect(wrapper.vm.guidedIndex).toBe(1)
    expect(wrapper.vm.guidedRow.room_no).toBe('102')
    wrapper.unmount()
  })

  it('逐户模式的走访顺序只保存在本机，并支持合同深链定位', async () => {
    localStorage.setItem('meter-entry-mode', 'guided')
    routeHolder.value = reactive({ query: { lease_id: '12' } })
    apiMocks.getMeterSheet.mockResolvedValue([
      sheet()[0],
      { ...sheet()[0], room_id: 2, lease_id: 12, room_no: '102', tenant_name: '李四' },
    ])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()

    expect(wrapper.vm.visibleRows.map((row) => row.lease_id)).toEqual([12])
    expect(wrapper.vm.guidedRow.room_no).toBe('102')
    await wrapper.findAll('button').find((button) => button.text() === '显示全部房间').trigger('click')
    expect(wrapper.vm.visibleRows).toHaveLength(2)
    wrapper.vm.moveRowOrder(1)
    expect(wrapper.vm.guidedRow.room_no).toBe('101')
    expect(JSON.parse(localStorage.getItem('meter-room-order:v1'))).toEqual(['2:12', '1:11'])
    wrapper.unmount()

    routeHolder.value = reactive({ query: {} })
    apiMocks.getMeterSheet.mockResolvedValue([
      sheet()[0],
      { ...sheet()[0], room_id: 2, lease_id: 12, room_no: '102', tenant_name: '李四' },
    ])
    const second = mount(MeterSheet, mountOptions)
    await flushPromises()
    expect(second.vm.entryMode).toBe('guided')
    expect(second.vm.guidedRow.room_no).toBe('102')
    expect(localStorage.getItem('meter-entry-mode')).toBe('guided')
    second.unmount()
  })
})

describe('MeterSheet 电表读数低于上次（C-01）', () => {
  it('输入框下限不是上次读数（否则失焦被夹成上次读数、按 0 用量入库）；低于上次读数在状态列标红', async () => {
    apiMocks.getMeterSheet.mockResolvedValue(sheet())
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    const input = wrapper.find('.desktop-only input[aria-label="101本次度读数"]')
    expect(input.attributes('min')).toBe('0')
    await input.setValue('5') // 上次读数 19
    await flushPromises()
    expect(wrapper.vm.rows[0].electric.edit).toBe(5)
    expect(wrapper.find('.desktop-only .meter-status').text()).toContain('低于上次读数')
    wrapper.unmount()
  })
})

describe('MeterSheet 读数异常提醒', () => {
  it('用电量很大时只提示再次核对，不阻止保存', async () => {
    localStorage.setItem('meter-entry-mode', 'guided')
    apiMocks.getMeterSheet.mockResolvedValue(sheet())
    apiMocks.batchMeter.mockResolvedValue({ created: 0, updated: 1, errors: [] })
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.guidedRow.electric.usage_warning_context = { previous_usage: 100, threshold: 300, multiplier: 3 }
    wrapper.vm.guidedRow.electric.edit = 320
    await flushPromises()

    expect(wrapper.find('.guided-alert.warning').text()).toContain('请再核对一次表盘')
    expect(wrapper.find('.meter-status').text()).toContain('请核对用量')
    await wrapper.vm.save()
    await flushPromises()
    expect(apiMocks.batchMeter).toHaveBeenCalled()
    wrapper.unmount()
  })
})

describe('MeterSheet 不满一个月的段不按整月预填水费（C-10）', () => {
  it('partial_month 的段默认按金额且留空，不计入预填；页头不把预填说成「未保存」', async () => {
    const rows = sheet()
    rows[0].water = waterCell({ default_adults: 2, default_children: 0, partial_month: true })
    apiMocks.getMeterSheet.mockResolvedValue(rows)
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    const water = wrapper.vm.rows[0].water
    expect(water.editMode).toBe('amount')
    expect(water.editAmount).toBeNull()
    expect(water.editAdults).toBeNull()
    expect(wrapper.vm.pendingWaterCount).toBe(0)
    expect(wrapper.find('.context-status').text()).not.toContain('未保存')
    wrapper.unmount()
  })
})

describe('MeterSheet 刷新 / 关标签页提示（C-09）', () => {
  it('有已修改的格子时 beforeunload 被拦下；没有修改时放行', async () => {
    apiMocks.getMeterSheet.mockResolvedValue(sheet())
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    const fire = () => {
      const event = new Event('beforeunload', { cancelable: true })
      window.dispatchEvent(event)
      return event.defaultPrevented
    }
    expect(fire()).toBe(false)
    await wrapper.find('.desktop-only input[aria-label="101本次度读数"]').setValue('25')
    await flushPromises()
    expect(fire()).toBe(true)
    wrapper.unmount()
    expect(fire()).toBe(false) // 卸载后监听一并移除
  })
})

describe('MeterSheet 深链与提示', () => {
  const twoRooms = () => [
    sheet()[0],
    { ...sheet()[0], room_id: 2, room_no: '102', tenant_name: '李四' },
  ]

  it('从收款提醒进入后，仅在目标房间保存成功时提供返回账单入口', async () => {
    routeHolder.value = reactive({ query: { room_id: '1', period: '2026-10', return_bill_id: '42' } })
    apiMocks.getMeterSheet.mockResolvedValue(twoRooms())
    apiMocks.batchMeter.mockResolvedValue({ created: 0, updated: 1, errors: [] })
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    expect(wrapper.vm.returnReady).toBe(false)

    wrapper.vm.rows[1].electric.edit = 21
    await flushPromises()
    expect(wrapper.find('.active-filter').text()).toContain('其他房间还有 1 项未保存')
    await wrapper.vm.save()
    expect(wrapper.vm.returnReady).toBe(false)
    expect(apiMocks.batchMeter).not.toHaveBeenCalled()
    wrapper.vm.discardChanges()

    wrapper.vm.rows[0].electric.edit = 21
    await wrapper.vm.save()
    expect(wrapper.vm.returnReady).toBe(true)
    expect(wrapper.vm.returnLink).toEqual({ path: '/bills', query: { period: '2026-10', room_id: 1, pay_bill_id: 42 } })
    expect(wrapper.text()).toContain('返回账单继续核对')
    wrapper.unmount()
  })

  it('收款回访只保存目标房间的预填水费，不写入隐藏房间', async () => {
    routeHolder.value = reactive({ query: { room_id: '1', period: '2026-10', return_bill_id: '42' } })
    apiMocks.getMeterSheet.mockResolvedValue([
      { ...sheet()[0], water: waterCell() },
      { ...sheet()[0], room_id: 2, lease_id: 12, room_no: '102', water: waterCell() },
    ])
    apiMocks.batchWaterCharges.mockResolvedValue({ saved: [savedCharge()], errors: [] })
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    expect(wrapper.vm.saveCount).toBe(1)
    await wrapper.vm.save()
    expect(apiMocks.batchWaterCharges).toHaveBeenCalledWith(expect.objectContaining({
      items: [expect.objectContaining({ lease_id: 11 })],
    }))
    expect(wrapper.vm.returnReady).toBe(true)
    wrapper.unmount()
  })

  it('房间详情带来的 room_id 只显示该房间并可清除；courtyard_id 交给后端缩小范围', async () => {
    routeHolder.value = reactive({ query: { room_id: '2', courtyard_id: '7' } })
    apiMocks.getMeterSheet.mockResolvedValue([
      { ...sheet()[0], water: waterCell() },
      { ...sheet()[0], room_id: 2, lease_id: 12, room_no: '102', water: waterCell() },
    ])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()

    expect(apiMocks.getMeterSheet).toHaveBeenCalledWith(expect.objectContaining({ courtyard_id: 7 }))
    expect(wrapper.vm.visibleRows.map((row) => row.room_id)).toEqual([2])
    expect(wrapper.find('.active-filter').text()).toContain('102')
    expect(wrapper.vm.saveCount).toBe(1)
    expect(wrapper.find('.context-status').text()).toContain('1 户水费按合同人数算好了，保存即可')

    await wrapper.findAll('button').find((b) => b.text() === '显示全部房间').trigger('click')
    expect(wrapper.vm.visibleRows).toHaveLength(2)
    expect(wrapper.vm.saveCount).toBe(2)
    expect(wrapper.find('.active-filter').exists()).toBe(false)
  })

  it('房间本账期不在抄表范围时明确说明，而不是空表', async () => {
    routeHolder.value = reactive({ query: { room_id: '9' } })
    apiMocks.getMeterSheet.mockResolvedValue(twoRooms())
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    expect(wrapper.find('.active-filter').text()).toContain('没有在租合同')
  })

  it('院落下拉第一项是「全部院落」', async () => {
    meta.courtyards = [{ id: 7, name: '南门院' }]
    apiMocks.getMeterSheet.mockResolvedValue(sheet())
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    const select = wrapper.findAll('select').find((node) => node.attributes('aria-label') === '院落')
    expect(select.findAll('option').map((option) => option.text())).toEqual(['全部院落', '南门院'])
    meta.courtyards = []
  })

  it('保存遇到请求错误时不再重复弹第二条提示', async () => {
    apiMocks.getMeterSheet.mockResolvedValue(sheet())
    apiMocks.batchMeter.mockRejectedValueOnce(Object.assign(new Error('Request failed with status code 400'), { isAxiosError: true, __notified: true }))
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.rows[0].electric.edit = 21
    await wrapper.vm.save()
    await flushPromises()
    expect(messages.error).not.toHaveBeenCalled()
    expect(wrapper.vm.dirtyCount).toBe(1)

    apiMocks.batchMeter.mockRejectedValueOnce(new TypeError('boom'))
    await wrapper.vm.save()
    expect(messages.error).toHaveBeenCalledWith('抄表保存失败，请稍后重试')
  })
})

describe('MeterSheet 同月两段（月中换租）', () => {
  const segments = () => [
    { ...sheet()[0], lease_id: 11, tenant_name: '老租客', segment_start: '2026-09-01',
      water: savedWater({ locked: true }), electric: { reading: 300, previous_reading: 200, unit_price: 1, locked: true } },
    { ...sheet()[0], lease_id: 12, tenant_name: '新租客', segment_start: '2026-09-11',
      water: savedWater({ charge_id: 502 }), electric: { reading: null, previous_reading: 300, unit_price: 1, locked: false } },
  ]

  it('同一房间两行用起止日区分，保存按行带上本段 lease_id', async () => {
    apiMocks.getMeterSheet.mockResolvedValue(segments())
    apiMocks.batchMeter.mockResolvedValue({ created: 1, updated: 0, errors: [] })
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    const tags = wrapper.findAll('.desktop-only .segment-tag').map((node) => node.text())
    expect(tags).toEqual(['至 9/10', '9/11 起'])

    wrapper.vm.rows[1].electric.edit = 340
    await wrapper.vm.save()
    await flushPromises()
    expect(apiMocks.batchMeter).toHaveBeenCalledWith({
      period: wrapper.vm.loadedPeriod,
      items: [{ room_id: 1, lease_id: 12, meter_type: 'electric', reading: 340, billing_month: wrapper.vm.loadedPeriod }],
    })
    expect(wrapper.vm.rows[1].electric.__original).toBe(340)
    expect(wrapper.vm.rows[0].electric.__original).toBe(300)
  })

  it('后端错误带 lease_id 时只标记对应那一段', async () => {
    const rows = segments()
    rows[0].electric.locked = false
    apiMocks.getMeterSheet.mockResolvedValue(rows)
    apiMocks.batchMeter.mockResolvedValue({ created: 0, updated: 1, errors: [{ room_id: 1, lease_id: 12, meter_type: 'electric', error: '101 的本次读数不能大于 2026-10（2026-10-05）的电表读数（400）' }] })
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.rows[0].electric.edit = 310
    wrapper.vm.rows[1].electric.edit = 450
    await wrapper.vm.save()
    await flushPromises()
    expect(wrapper.vm.rows[0].electric.error).toBeNull()
    expect(wrapper.vm.rows[0].electric.__original).toBe(310)
    expect(wrapper.vm.rows[1].electric.error).toContain('不能大于')
    expect(wrapper.vm.dirtyCount).toBe(1)
  })

  it('错误没带 lease_id 又分不清是哪段时，两段都保留为未保存', async () => {
    const rows = segments()
    rows[0].electric.locked = false
    apiMocks.getMeterSheet.mockResolvedValue(rows)
    apiMocks.batchMeter.mockResolvedValue({ created: 0, updated: 1, errors: [{ room_id: 1, meter_type: 'electric', error: '读数锁定' }] })
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.rows[0].electric.edit = 310
    wrapper.vm.rows[1].electric.edit = 350
    await wrapper.vm.save()
    await flushPromises()
    expect(wrapper.vm.dirtyCount).toBe(2)
    expect(messages.warning).toHaveBeenCalledWith(expect.stringContaining('2 项失败'))
  })
})

describe('MeterSheet 水费按大人、小孩计', () => {
  const freshRow = (overrides = {}) => ({ ...sheet()[0], water: waterCell(), ...overrides })

  it('无记录时按合同大人/小孩数预填，单价取当前配置，金额定点预览，标记为预填未保存', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([freshRow({ water: waterCell({ default_adults: 3, default_children: 1, default_adult_price: 15.1, default_child_price: 5.2 }) })])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    const cell = wrapper.vm.rows[0].water
    expect(cell.editAdults).toBe(3)
    expect(cell.editChildren).toBe(1)
    expect(wrapper.vm.waterPreview(cell)).toBe(50.5)
    expect(wrapper.vm.waterPriceText(cell)).toBe('¥15.10 / ¥5.20')
    expect(wrapper.vm.pendingWaterCount).toBe(1)
    expect(wrapper.vm.dirtyCount).toBe(0)
    expect(wrapper.vm.saveCount).toBe(1)
    // 提示收进状态列（不再挂在输入框下面把一行撑成两三行）
    expect(wrapper.find('.desktop-only .meter-status').text()).toContain('水费已算好，待保存')
    expect(wrapper.find('.meter-save-bar').text()).toContain('1 户水费按合同人数算好了，保存即可')
  })

  it('小孩缺省按 0，且为 0 时输入框弱化显示', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([freshRow({ water: waterCell({ default_children: null }) })])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    expect(wrapper.vm.rows[0].water.editChildren).toBe(0)
    const childInput = wrapper.find('.desktop-only input[aria-label="101本月水费小孩数"]')
    expect(childInput.exists()).toBe(true)
    expect(wrapper.findAll('.desktop-only .headcount-input')[1].classes()).toContain('muted')
  })

  it('保存本页把预填水费一并提交到 water-charges/batch，电费仍走 meter-readings/batch 且绝不带水表项', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([freshRow()])
    apiMocks.batchWaterCharges.mockResolvedValue({ saved: [savedCharge()], errors: [] })
    apiMocks.batchMeter.mockResolvedValue({ created: 1, updated: 0, errors: [] })
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.rows[0].electric.edit = 21
    await wrapper.vm.save()
    await flushPromises()

    expect(apiMocks.batchWaterCharges).toHaveBeenCalledWith({ period: wrapper.vm.loadedPeriod, items: [{ lease_id: 11, adults: 2, children: 0 }] })
    expect(apiMocks.batchMeter).toHaveBeenCalledWith({
      period: wrapper.vm.loadedPeriod,
      items: [expect.objectContaining({ meter_type: 'electric', reading: 21 })],
    })
    expect(apiMocks.batchMeter.mock.calls[0][0].items.every((item) => item.meter_type === 'electric')).toBe(true)
    const cell = wrapper.vm.rows[0].water
    expect(cell.charge_id).toBe(900)
    expect(wrapper.vm.saveCount).toBe(0)
    expect(messages.success).toHaveBeenCalledWith('已保存 2 项')
  })

  it('真实输入框改大人、小孩数：实时定点预览并提交 adults + children', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([freshRow({ water: savedWater({ adult_price: 12, child_price: 4, amount: 24 }) })])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    await wrapper.find('.desktop-only input[aria-label="101本月水费大人数"]').setValue('3')
    await wrapper.find('.desktop-only input[aria-label="101本月水费小孩数"]').setValue('2')
    await flushPromises()
    // 已有记录按快照单价算：3×12 + 2×4
    expect(wrapper.vm.waterPreview(wrapper.vm.rows[0].water)).toBe(44)
    expect(wrapper.find('.desktop-only .meter-status').text()).toContain('未保存')
    await wrapper.vm.save()
    expect(apiMocks.batchWaterCharges).toHaveBeenCalledWith({ period: wrapper.vm.loadedPeriod, items: [{ lease_id: 11, adults: 3, children: 2 }] })
  })

  it('切换「按金额」直接填金额提交 amount', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([freshRow()])
    apiMocks.batchWaterCharges.mockResolvedValue({ saved: [savedCharge({ id: 901, adults: null, children: null, adult_price: null, child_price: null, amount: 8, mode: 'amount' })], errors: [] })
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()

    const amountButton = wrapper.findAll('.desktop-only .water-mode').find((node) => node.attributes('aria-label') === '按金额')
    await amountButton.trigger('click')
    const input = wrapper.find('input[aria-label="101本月水费金额（元）"]')
    expect(input.exists()).toBe(true)
    await input.setValue('8')
    await flushPromises()
    expect(wrapper.vm.waterPreview(wrapper.vm.rows[0].water)).toBe(8)
    expect(wrapper.vm.dirtyCount).toBe(1)

    await wrapper.vm.save()
    await flushPromises()
    expect(apiMocks.batchWaterCharges).toHaveBeenCalledWith({ period: wrapper.vm.loadedPeriod, items: [{ lease_id: 11, amount: 8 }] })
    expect(wrapper.vm.rows[0].water.mode).toBe('amount')
    expect(wrapper.vm.rows[0].water.editMode).toBe('amount')
  })

  it('已有记录按 mode 显示：按金额记录直接显示金额，未改动不提交', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([freshRow({ water: savedWater({ mode: 'amount', adults: null, children: null, adult_price: null, child_price: null, amount: 8 }) })])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    const cell = wrapper.vm.rows[0].water
    expect(cell.editMode).toBe('amount')
    expect(cell.editAmount).toBe(8)
    expect(wrapper.vm.waterPreview(cell)).toBe(8)
    expect(wrapper.vm.waterPriceText(cell)).toBe('按金额')
    expect(wrapper.vm.saveCount).toBe(0)
  })

  it('旧账期有历史水表读数时只读展示「历史水表」，不预填也不提交', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([freshRow({ water: waterCell({ legacy_reading_id: 77, legacy_amount: 18.5 }) })])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    const cell = wrapper.vm.rows[0].water
    expect(wrapper.vm.saveCount).toBe(0)
    expect(wrapper.vm.waterPreview(cell)).toBe(18.5)
    const text = wrapper.find('.desktop-only .water-cell').text()
    expect(text).toContain('历史水表 ¥18.50')
    expect(text).toContain('以前按水表计')
    expect(wrapper.find('input[aria-label="101本月水费大人数"]').exists()).toBe(false)
  })

  it('水费错误按 lease_id 标记到对应行，电费结果照常落地', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([
      freshRow(),
      freshRow({ room_id: 2, lease_id: 12, room_no: '102' }),
    ])
    apiMocks.batchWaterCharges.mockResolvedValue({
      saved: [savedCharge({ id: 910 })],
      errors: [{ lease_id: 12, code: 'water_charge_locked', message: '该账期账单已结清，水费已锁定' }],
    })
    apiMocks.batchMeter.mockResolvedValue({ created: 1, updated: 0, errors: [] })
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.rows[1].electric.edit = 25
    await wrapper.vm.save()
    await flushPromises()

    expect(wrapper.vm.rows[0].water.error).toBeNull()
    expect(wrapper.vm.rows[0].water.charge_id).toBe(910)
    expect(wrapper.vm.rows[1].water.error).toBe('该账期账单已结清，水费已锁定')
    expect(wrapper.vm.rows[1].electric.error).toBeNull()
    expect(wrapper.vm.rows[1].electric.__original).toBe(25)
    expect(messages.warning).toHaveBeenCalledWith('已保存 2 项，1 项失败，请按提示修正后重试')
  })

  it('水费请求整体失败时保留输入，电费结果仍然落地', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([freshRow()])
    apiMocks.batchWaterCharges.mockRejectedValueOnce(Object.assign(new Error('400'), { isAxiosError: true, __notified: true }))
    apiMocks.batchMeter.mockResolvedValue({ created: 1, updated: 0, errors: [] })
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.rows[0].electric.edit = 21
    await wrapper.vm.save()
    await flushPromises()
    expect(wrapper.vm.rows[0].electric.__original).toBe(21)
    expect(wrapper.vm.pendingWaterCount).toBe(1)
    expect(messages.error).not.toHaveBeenCalled()
  })

  it('人数或金额非法时就地报错不提交', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([freshRow()])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.rows[0].water.editAdults = 21
    await wrapper.vm.save()
    expect(wrapper.vm.rows[0].water.error).toBe('大人数需为 1-20 的整数')
    expect(messages.warning).toHaveBeenCalledWith('1 项水费填写有误，请按提示修正后重试')
    wrapper.vm.rows[0].water.editAdults = 2
    wrapper.vm.rows[0].water.editChildren = 21
    await wrapper.vm.save()
    expect(wrapper.vm.rows[0].water.error).toBe('小孩数需为 0-20 的整数')
    wrapper.vm.rows[0].water.editMode = 'amount'
    wrapper.vm.rows[0].water.editAmount = 8.123
    await wrapper.vm.save()
    expect(wrapper.vm.rows[0].water.error).toBe('水费金额最多两位小数')
    wrapper.vm.rows[0].water.editAmount = -1
    await wrapper.vm.save()
    expect(wrapper.vm.rows[0].water.error).toBe('水费金额需在 0 到 99999999.99 元之间')
    expect(apiMocks.batchWaterCharges).not.toHaveBeenCalled()
  })

  it('清空大人数即本月不录水费，不进入保存', async () => {
    // 后端说这户本月水费还没录（missing 口径归 utility_billing）
    apiMocks.getMeterSheet.mockResolvedValue([freshRow({ missing: ['water'] })])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.rows[0].water.editAdults = null
    await flushPromises()
    expect(wrapper.vm.saveCount).toBe(0)
    expect(wrapper.find('.desktop-only .meter-status').text()).toContain('水费未录')
  })

  it('取消改动恢复到记录值或预填值', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([freshRow(), freshRow({ room_id: 2, lease_id: 12, room_no: '102', water: savedWater() })])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.rows[0].water.editChildren = 1
    wrapper.vm.rows[1].water.editMode = 'amount'
    wrapper.vm.rows[1].water.editAmount = 9
    expect(wrapper.vm.dirtyCount).toBe(2)
    wrapper.vm.discardChanges()
    expect(wrapper.vm.rows[0].water.editChildren).toBe(0)
    expect(wrapper.vm.rows[0].water.editAdults).toBe(2)
    expect(wrapper.vm.rows[1].water.editMode).toBe('persons')
    expect(wrapper.vm.dirtyCount).toBe(0)
    expect(wrapper.vm.pendingWaterCount).toBe(1)
  })

  it('逐户模式取消当前户时保留隐藏户的未保存读数', async () => {
    localStorage.setItem('meter-entry-mode', 'table')
    appMock.simpleHome = true
    apiMocks.getMeterSheet.mockResolvedValue([
      freshRow(),
      freshRow({ room_id: 2, lease_id: 12, room_no: '102', water: savedWater() }),
    ])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    expect(wrapper.vm.entryMode).toBe('guided')
    wrapper.vm.rows[0].electric.edit = 21
    wrapper.vm.rows[1].electric.edit = 22
    expect(wrapper.vm.allDirtyCount).toBe(2)
    wrapper.vm.discardChanges()
    expect(wrapper.vm.rows[0].electric.edit).toBe(wrapper.vm.rows[0].electric.__original)
    expect(wrapper.vm.rows[1].electric.edit).toBe(22)
    expect(wrapper.vm.allDirtyCount).toBe(1)
    wrapper.unmount()
  })

  it('未锁定的水费记录可删除，删除后留空不再自动预填', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([freshRow({ water: savedWater() })])
    apiMocks.deleteWaterCharge.mockResolvedValue({})
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    const button = wrapper.find('.desktop-only button[aria-label="删除101本月水费记录"]')
    expect(button.exists()).toBe(true)
    await button.trigger('click')
    await flushPromises()
    expect(feedback.confirmAction).toHaveBeenCalled()
    expect(apiMocks.deleteWaterCharge).toHaveBeenCalledWith(501)
    const cell = wrapper.vm.rows[0].water
    expect(cell.charge_id).toBeNull()
    expect(cell.editAdults).toBeNull()
    expect(wrapper.vm.saveCount).toBe(0)
    expect(messages.success).toHaveBeenCalledWith('水费记录已删除')
  })

  it('取消确认不删除；锁定记录没有删除入口', async () => {
    feedback.confirmAction.mockResolvedValueOnce(false)
    apiMocks.getMeterSheet.mockResolvedValue([freshRow({ water: savedWater() }), freshRow({ room_id: 2, lease_id: 12, room_no: '102', water: savedWater({ locked: true }) })])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    await wrapper.find('.desktop-only button[aria-label="删除101本月水费记录"]').trigger('click')
    await flushPromises()
    expect(apiMocks.deleteWaterCharge).not.toHaveBeenCalled()
    expect(wrapper.find('.desktop-only button[aria-label="删除102本月水费记录"]').exists()).toBe(false)
  })

  it('页面说明与价格摘要改为按大人、小孩每月计', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([freshRow()])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    expect(wrapper.vm.priceSummary.water).toBe(15)
    expect(wrapper.vm.priceSummary.waterChild).toBe(5)
    const prices = wrapper.find('.meter-prices').text()
    expect(prices).toContain('大人 ¥15.00')
    expect(prices).toContain('小孩 ¥5.00')
    expect(prices).not.toContain('/吨')
  })
})

describe('MeterSheet 录没录完以后端 missing 为准', () => {
  const missingRow = (overrides = {}) => ({
    ...sheet()[0], room_id: 2, lease_id: 12, room_no: '102', missing: ['electric'],
    water: savedWater(), electric: { reading: null, previous_reading: 30, unit_price: 0.6, locked: false }, ...overrides,
  })

  it('水费存了、电表没抄的户算「还没录」，状态写电表未录；能只看没录的户', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([{ ...sheet()[0], missing: [] }, missingRow()])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    expect(wrapper.find('.ct.done .num').text()).toBe('1')
    expect(wrapper.find('.ct.blank .num').text()).toBe('1')
    expect(wrapper.findAll('.desktop-only .meter-status')[1].text()).toContain('电表未录')

    await wrapper.get('[data-test="only-missing"]').trigger('click')
    expect(wrapper.vm.visibleRows.map((row) => row.room_no)).toEqual(['102'])
    wrapper.unmount()
  })

  it('水费已预填但电表未抄时计入未录完，筛选后只显示这户', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([
      { ...sheet()[0], missing: [] },
      missingRow({ water: waterCell(), missing: ['water', 'electric'] }),
    ])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()

    expect(wrapper.get('.ct.prefill .num').text()).toBe('1')
    expect(wrapper.get('.ct.blank .num').text()).toBe('1')
    expect(wrapper.get('.ct.done .num').text()).toBe('1')
    const filter = wrapper.get('[data-test="only-missing"]')
    expect(filter.element.disabled).toBe(false)
    await filter.trigger('click')
    expect(wrapper.vm.visibleRows.map(row => row.room_no)).toEqual(['102'])
    const status = wrapper.get('.desktop-only .meter-status').text()
    expect(status).toContain('水费已算好，待保存')
    expect(status).toContain('电表未录')
    await filter.trigger('click')
    expect(wrapper.vm.visibleRows.map(row => row.room_no)).toEqual(['101', '102'])
    wrapper.unmount()
  })

  it('逐户模式进来停在第一户没录完的；全录完了给出账单入口', async () => {
    localStorage.setItem('meter-entry-mode', 'guided')
    apiMocks.getMeterSheet.mockResolvedValue([{ ...sheet()[0], missing: [] }, missingRow()])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    expect(wrapper.vm.guidedIndex).toBe(1)
    expect(wrapper.find('[data-test="meter-all-done"]').exists()).toBe(false)
    wrapper.unmount()

    apiMocks.getMeterSheet.mockResolvedValue([{ ...sheet()[0], missing: [] }])
    const done = mount(MeterSheet, mountOptions)
    await flushPromises()
    expect(done.find('[data-test="meter-all-done"]').text()).toContain('都录完了')
    done.unmount()
  })

  it('走访顺序清单：整体列出全部户，当前户高亮，点一行跳过去；挪顺序后仍停在原来看的那一户', async () => {
    localStorage.setItem('meter-entry-mode', 'guided')
    const row = (id, no, missing) => missingRow({ room_id: id, lease_id: 10 + id, room_no: no, tenant_name: `租客${no}`, missing })
    apiMocks.getMeterSheet.mockResolvedValue([row(1, '101', []), row(2, '102', ['electric']), row(3, '103', ['electric'])])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()

    const names = () => wrapper.findAll('[data-test="order-list"] li .order-tenant').map((n) => n.text())
    expect(names()).toEqual(['租客101', '租客102', '租客103'])
    // 状态一眼能看出哪户没录，当前户高亮
    expect(wrapper.findAll('.order-state').map((n) => n.text())).toEqual(['已录', '没录', '没录'])
    expect(wrapper.vm.guidedRow.room_no).toBe('102')
    expect(wrapper.get('[data-test="order-1"]').classes()).toContain('is-current')

    // 点清单里的一户直接跳过去
    await wrapper.get('[data-test="order-2"] .order-jump').trigger('click')
    expect(wrapper.vm.guidedRow.room_no).toBe('103')

    // 清单里把 101 往下挪一格：整体顺序变了，仍停在 103 这一户
    await wrapper.get('[data-test="order-0"] button[aria-label="101下移"]').trigger('click')
    await flushPromises()
    expect(names()).toEqual(['租客102', '租客101', '租客103'])
    expect(wrapper.vm.guidedRow.room_no).toBe('103')
    expect(JSON.parse(localStorage.getItem('meter-room-order:v1'))).toEqual(['2:12', '1:11', '3:13'])
    wrapper.unmount()
  })

  // jsdom 的 MouseEvent 不让改 clientY：用普通 Event，再把需要的字段挂上去
  const fire = async (wrapper, type, props = {}) => {
    wrapper.element.dispatchEvent(Object.assign(new Event(type, { bubbles: true, cancelable: true }), props))
    await flushPromises()
  }

  it('走访顺序清单：按住拖柄拖到别处，松手后整体顺序变了，仍停在原来看的那一户', async () => {
    localStorage.setItem('meter-entry-mode', 'guided')
    const row = (id, no, missing) => missingRow({ room_id: id, lease_id: 10 + id, room_no: no, tenant_name: `租客${no}`, missing })
    apiMocks.getMeterSheet.mockResolvedValue([row(1, '101', []), row(2, '102', ['electric']), row(3, '103', ['electric'])])
    const wrapper = mount(MeterSheet, { ...mountOptions, attachTo: document.body })
    await flushPromises()
    // jsdom 没有排版：把三行各撑成 40 高、依次往下排
    const rows = wrapper.findAll('[data-test="order-list"] li')
    rows.forEach((li, i) => { li.element.getBoundingClientRect = () => ({ top: i * 40, bottom: i * 40 + 40 }) })
    const box = wrapper.get('[data-test="order-list"] ol').element
    box.getBoundingClientRect = () => ({ top: 0, bottom: 120 })
    const names = () => wrapper.findAll('[data-test="order-list"] li .order-tenant').map((n) => n.text())
    expect(wrapper.vm.guidedRow.room_no).toBe('102')

    // 把第 1 户（101）拖到第 3 行：拖的过程中这一行跟着指针走、落点之前的行往上让位，松手才真正移动
    const grip = rows[0].get('[data-test="order-grip"]')
    await fire(grip, 'pointerdown', { button: 0, pointerId: 1, clientY: 20 })
    await fire(grip, 'pointermove', { pointerId: 1, clientY: 90 }) // 不进底边 24px 的自动滚动区
    await new Promise((resolve) => setTimeout(resolve, 32)) // 位移按帧写
    expect(rows[0].element.style.transform).toBe('translateY(70px)')
    expect(rows[1].element.style.transform).toBe('translateY(-40px)')
    expect(rows[2].element.style.transform).toBe('translateY(-40px)')
    expect(wrapper.get('[data-test="order-0"]').classes()).toContain('is-dragging')
    expect(names()).toEqual(['租客101', '租客102', '租客103'])
    await fire(grip, 'pointerup', { pointerId: 1 })
    await flushPromises()

    expect(names()).toEqual(['租客102', '租客103', '租客101'])
    expect(JSON.parse(localStorage.getItem('meter-room-order:v1'))).toEqual(['2:12', '3:13', '1:11'])
    expect(wrapper.vm.guidedRow.room_no).toBe('102')
    expect(wrapper.find('.is-dragging').exists()).toBe(false)
    wrapper.unmount()
  })

  it('走访顺序清单：这户改过没保存时不能挪、不能跳', async () => {
    localStorage.setItem('meter-entry-mode', 'guided')
    apiMocks.getMeterSheet.mockResolvedValue([{ ...sheet()[0], missing: [] }, missingRow()])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.guidedRow.electric.edit = 41
    await flushPromises()
    expect(wrapper.get('[data-test="order-0"] button[aria-label="101下移"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-test="order-0"] .order-jump').trigger('click')
    expect(messages.warning).toHaveBeenCalled()
    expect(wrapper.vm.guidedRow.room_no).toBe('102')
    // 拖也一样：按下拖柄不开始，提示同一句
    messages.warning.mockClear()
    await fire(wrapper.get('[data-test="order-0"] [data-test="order-grip"]'), 'pointerdown', { button: 0, pointerId: 1, clientY: 10 })
    expect(messages.warning).toHaveBeenCalledTimes(1)
    expect(wrapper.find('.is-dragging').exists()).toBe(false)
    wrapper.unmount()
  })

  it('逐户 + 只看没录的：存完一户落到紧挨着的下一户，不漏一户', async () => {
    localStorage.setItem('meter-entry-mode', 'guided')
    const row = (id, no, missing) => missingRow({ room_id: id, lease_id: 10 + id, room_no: no, missing })
    apiMocks.getMeterSheet
      .mockResolvedValueOnce([row(1, '101', ['electric']), row(2, '102', ['electric']), row(3, '103', ['electric'])])
      .mockResolvedValue([row(1, '101', []), row(2, '102', ['electric']), row(3, '103', ['electric'])])
    apiMocks.batchMeter.mockResolvedValue({ created: 1, updated: 0, errors: [] })
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    await wrapper.get('[data-test="only-missing"]').trigger('click')
    expect(wrapper.vm.guidedRow.room_no).toBe('101')
    wrapper.vm.guidedRow.electric.edit = 40
    await wrapper.vm.save()
    await flushPromises()
    expect(wrapper.vm.visibleRows.map((r) => r.room_no)).toEqual(['102', '103'])
    expect(wrapper.vm.guidedRow.room_no).toBe('102')
    wrapper.unmount()
  })

  it('有没保存的输入时，重新加载先问；撤销一大片改动也先问', async () => {
    apiMocks.getMeterSheet.mockResolvedValue([{ ...sheet()[0], missing: [] }, missingRow()])
    const wrapper = mount(MeterSheet, mountOptions)
    await flushPromises()
    wrapper.vm.rows[0].electric.edit = 21
    wrapper.vm.rows[1].electric.edit = 35
    await flushPromises()
    feedback.confirmAction.mockResolvedValue(false)

    await wrapper.vm.reloadSheet()
    expect(apiMocks.getMeterSheet).toHaveBeenCalledTimes(1)
    await wrapper.vm.askDiscard()
    expect(wrapper.vm.rows[0].electric.edit).toBe(21)
    expect(feedback.confirmAction).toHaveBeenCalledTimes(2)

    feedback.confirmAction.mockResolvedValue(true)
    await wrapper.vm.askDiscard()
    expect(wrapper.vm.rows[0].electric.edit).toBe(20)
    wrapper.unmount()
  })
})
