import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { deferred } from '../test/nuxtUIStubs'
import { nuxtUIStubs } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({
  listRooms: vi.fn(),
  getRoomDetail: vi.fn(),
  listTenants: vi.fn(),
  createLease: vi.fn(),
  uploadFile: vi.fn(),
}))
const routeMock = vi.hoisted(() => ({ query: {} }))
const routerMock = vi.hoisted(() => ({ push: vi.fn(), back: vi.fn() }))
const metaMock = vi.hoisted(() => ({
  courtyards: [{ id: 10, name: '东院' }],
  limits: { importMaxMb: 2, moneyMax: 99999999.99, areaMax: 9999.99, readingMax: 9999999999.99 },
  // /meta/enums 的 live_lease_statuses（后端 LIVE_LEASE_STATUSES）
  liveLeaseStatuses: ['pending', 'active', 'expiring'],
  // GET /config 的结构：{ key: { value, remark } }
  config: { electric_deposit_default: { value: '300', remark: '新签电费押金默认' } },
  ensure: vi.fn(),
}))
const messages = vi.hoisted(() => ({ success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() }))
const leaveGuard = vi.hoisted(() => vi.fn())
const confirmLeaveMock = vi.hoisted(() => vi.fn())

vi.mock('../api', () => apiMocks)
vi.mock('vue-router', () => ({ useRoute: () => routeMock, useRouter: () => routerMock, onBeforeRouteLeave: leaveGuard }))
vi.mock('../stores/meta', () => ({ useMetaStore: () => metaMock }))
vi.mock('../services/feedback', () => ({ notify: messages, confirmAction: confirmLeaveMock }))

const { default: LeaseCreate } = await import('./LeaseCreate.vue')

const room = (id, roomNo = String(id)) => ({
  id,
  courtyard_id: 10,
  courtyard_name: '东院',
  room_no: roomNo,
  rent_price: 1200,
  area: 20,
  facilities: [],
  status: 'vacant',
})

const tenant = {
  id: 7,
  name: '张三',
  phone: '13800000001',
  is_blacklist: false,
  current_lease: null,
}

const wrappers = []
const mountView = () => {
  const wrapper = mount(LeaseCreate, { attachTo: document.body, global: { stubs: nuxtUIStubs() } })
  wrappers.push(wrapper)
  return wrapper
}
afterEach(() => { wrappers.splice(0).forEach(wrapper => wrapper.unmount()) })

describe('LeaseCreate 输入保护与恢复', () => {
  it('初始化预选不拦离开，选择房间后取消离开保留输入', async () => {
    routeMock.query = { room_id: '99' }
    const wrapper = mountView()
    await flushPromises()
    const guard = leaveGuard.mock.calls[0][0]
    expect(await guard()).toBe(true)
    expect(confirmLeaveMock).not.toHaveBeenCalled()
    await wrapper.find('.pick-room').trigger('click')
    wrapper.vm.form.remark = '请保留这段输入'
    expect(await guard()).toBe(false)
    expect(wrapper.vm.form.remark).toBe('请保留这段输入')
    expect(wrapper.vm.form.room_id).toBe(1)
    expect(confirmLeaveMock).toHaveBeenCalledWith(expect.stringContaining('尚未保存'), expect.objectContaining({ confirmLabel: '丢弃并离开', cancelLabel: '继续填写' }))
  })

  it('重复离开请求只弹一次，取消后下次仍可确认', async () => {
    const decision = deferred()
    confirmLeaveMock.mockReturnValueOnce(decision.promise)
    const wrapper = mountView()
    await flushPromises()
    await wrapper.find('.pick-room').trigger('click')
    const guard = leaveGuard.mock.calls[0][0]
    const first = guard(), second = guard()
    expect(confirmLeaveMock).toHaveBeenCalledTimes(1)
    decision.resolve(false)
    expect(await first).toBe(false)
    expect(await second).toBe(false)
    confirmLeaveMock.mockResolvedValueOnce(true)
    expect(await guard()).toBe(true)
    expect(confirmLeaveMock).toHaveBeenCalledTimes(2)
  })

  it('签约失败仍保护输入，成功后离开不再提示', async () => {
    const wrapper = mountView()
    await flushPromises()
    await wrapper.find('.pick-room').trigger('click')
    wrapper.vm.pickTenant(tenant)
    apiMocks.createLease.mockRejectedValueOnce(new Error('测试失败'))
    await wrapper.vm.submit()
    const guard = leaveGuard.mock.calls[0][0]
    expect(await guard()).toBe(false)
    confirmLeaveMock.mockClear()
    await wrapper.vm.submit()
    expect(await guard()).toBe(true)
    expect(confirmLeaveMock).not.toHaveBeenCalled()
    // 签完落在「账单与收付」：押金单当场就能收
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/leases/100', query: { tab: 'bills' } })
  })

  it('新租客空白姓名可触发校验并聚焦姓名，步骤切换聚焦新标题', async () => {
    const wrapper = mountView()
    await flushPromises()
    await wrapper.find('.pick-room').trigger('click')
    await wrapper.findAll('button').find(button => button.text() === '下一步').trigger('click')
    await flushPromises()
    expect(document.activeElement.textContent).toBe('选择租客')
    wrapper.vm.tenantMode = 'new'
    wrapper.vm.newTenant.name = '   '
    wrapper.vm.newTenant.phone = '13800000001'
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === '下一步').trigger('click')
    await flushPromises()
    expect(wrapper.vm.step).toBe(1)
    expect(document.activeElement).toBe(wrapper.find('[data-field="name"] input').element)
    expect(apiMocks.createLease).not.toHaveBeenCalled()
  })

  it('默认值请求迟到时不覆盖用户已清空的电费押金', async () => {
    const metadata = deferred()
    metaMock.ensure.mockReturnValueOnce(metadata.promise)
    const wrapper = mountView()
    wrapper.vm.step = 2
    await flushPromises()
    await wrapper.find('[data-field="electric_deposit"] input').setValue('')
    metadata.resolve()
    await flushPromises()
    expect(wrapper.vm.form.electric_deposit).toBeNull()
    expect(await leaveGuard.mock.calls[0][0]()).toBe(false)
  })
})

beforeEach(() => {
  vi.clearAllMocks()
  confirmLeaveMock.mockResolvedValue(false)
  routeMock.query = {}
  metaMock.config = { electric_deposit_default: { value: '300', remark: '新签电费押金默认' } }
  metaMock.ensure.mockResolvedValue()
  apiMocks.listRooms.mockResolvedValue({ items: [room(1, '101')], total: 1 })
  apiMocks.getRoomDetail.mockResolvedValue({ room: room(99, 'A99') })
  apiMocks.listTenants.mockResolvedValue({ items: [tenant], total: 1 })
  apiMocks.createLease.mockResolvedValue({ id: 100, lease_no: 'HT20260930001' })
  apiMocks.uploadFile.mockReset()
})

describe('LeaseCreate 选房与金额（C-27）', () => {
  it('再点同一间房不重置已改的月租押金，换房间才按新房间定价', async () => {
    apiMocks.listRooms.mockResolvedValue({ items: [room(1, '101'), room(2, '102')], total: 2 })
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.pickRoom(room(1, '101'))
    wrapper.vm.form.rent_price = 888
    wrapper.vm.form.deposit = 500
    wrapper.vm.pickRoom(room(1, '101'))
    expect([wrapper.vm.form.rent_price, wrapper.vm.form.deposit]).toEqual([888, 500])
    wrapper.vm.pickRoom(room(2, '102'))
    expect(wrapper.vm.form.rent_price).toBe(room(2).rent_price)
  })
})

describe('LeaseCreate 房间与附件上下文', () => {
  it('翻到下一页时保留已选房间快照', async () => {
    apiMocks.listRooms.mockImplementation(({ page }) => Promise.resolve(
      page === 1 ? { items: [room(1, '101')], total: 2 } : { items: [room(2, '102')], total: 2 },
    ))
    const wrapper = mountView()
    await flushPromises()

    wrapper.vm.pickRoom(room(1, '101'))
    wrapper.vm.vacantPage = 2
    await wrapper.vm.loadVacantRooms()

    expect(wrapper.vm.form.room_id).toBe(1)
    expect(wrapper.vm.pickedRoom.id).toBe(1)
    // 默认看全部院落：不带 courtyard_id
    expect(apiMocks.listRooms).toHaveBeenLastCalledWith({ status: 'vacant', page: 2, page_size: 40 })
  })

  it('看板预选房间通过 getRoomDetail 获取完整对象并保留选择', async () => {
    routeMock.query = { room_id: '99' }
    const target = room(99, 'A99')
    apiMocks.getRoomDetail.mockResolvedValue({ room: target })
    const wrapper = mountView()
    await flushPromises()

    expect(apiMocks.getRoomDetail).toHaveBeenCalledWith(99)
    expect(wrapper.vm.selectedCourtyard).toBe(10)
    expect(wrapper.vm.form.room_id).toBe(99)
    expect(wrapper.vm.pickedRoom.id).toBe(99)
    // 房间已经选好，直接停在选租客，不用再点一次「下一步」
    expect(wrapper.vm.step).toBe(1)
  })

  it('预选房间以后端 rentable 为准：已预订但可签的房也能预选', async () => {
    routeMock.query = { room_id: '99' }
    apiMocks.getRoomDetail.mockResolvedValue({ room: { ...room(99, 'A99'), status: 'booked', rentable: true }, rentable: true })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.vm.form.room_id).toBe(99)
    expect(messages.info).toHaveBeenCalledWith('该房间已有待生效合同，请确认新合同租期与之不重叠')
  })

  it('后端说不可出租的房间不预选，提示用枚举标签', async () => {
    routeMock.query = { room_id: '99' }
    apiMocks.getRoomDetail.mockResolvedValue({ room: { ...room(99, 'A99'), status: 'repairing', rentable: false }, rentable: false })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.vm.form.room_id).toBeNull()
    expect(messages.info).toHaveBeenCalledWith('该房间当前为「维修中」，不能新签合同，请另选一间')
  })

  it('附件上传未完成时不能提交，移除成功附件后提交不引用旧 URL', async () => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.pickRoom(room(1, '101'))
    wrapper.vm.pickTenant(tenant)

    const pending = deferred()
    apiMocks.uploadFile.mockReturnValueOnce(pending.promise)
    const file = { uid: 'file-a', raw: new File(['a'], 'a.pdf'), status: 'ready' }
    const uploading = wrapper.vm.onFileChange(file)
    await flushPromises()
    expect(wrapper.vm.uploading).toBe(true)

    await wrapper.vm.submit()
    expect(apiMocks.createLease).not.toHaveBeenCalled()
    expect(messages.warning).toHaveBeenCalledWith('请先完成附件上传')

    pending.resolve({ url: '/uploads/a.pdf' })
    await uploading
    expect(wrapper.vm.contractFiles).toEqual(['/uploads/a.pdf'])
    wrapper.vm.onFileRemove(file)
    expect(wrapper.vm.contractFiles).toEqual([])

    await wrapper.vm.submit()
    expect(apiMocks.createLease).toHaveBeenCalledWith(expect.objectContaining({ contract_files: [] }))
  })

  it('附件上传失败会阻止签约，已移除文件的晚到响应不会恢复旧 URL', async () => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.pickRoom(room(1, '101'))
    wrapper.vm.pickTenant(tenant)

    const late = deferred()
    apiMocks.uploadFile.mockReturnValueOnce(late.promise)
    const file = { uid: 'file-late', raw: new File(['late'], 'late.pdf'), status: 'ready' }
    const uploading = wrapper.vm.onFileChange(file)
    await flushPromises()
    wrapper.vm.onFileRemove(file)
    late.resolve({ url: '/uploads/stale.pdf' })
    await uploading
    expect(wrapper.vm.contractFiles).toEqual([])

    apiMocks.uploadFile.mockRejectedValueOnce(new Error('upload failed'))
    const failedFile = { uid: 'file-fail', raw: new File(['fail'], 'fail.pdf'), status: 'ready' }
    await wrapper.vm.onFileChange(failedFile)
    expect(wrapper.vm.uploadFailed).toBe(true)
    await wrapper.vm.submit()
    expect(apiMocks.createLease).not.toHaveBeenCalled()
    expect(messages.warning).toHaveBeenCalledWith('请先完成附件上传')
  })
})

describe('LeaseCreate 老租客可签约性', () => {
  it('有生效中合同的租客不可选，点了只提示不写入 tenant_id', async () => {
    const busy = {
      ...tenant,
      id: 8,
      name: '李四',
      current_lease: { status: 'active', room_no: '102', courtyard_name: '东院' },
    }
    apiMocks.listTenants.mockResolvedValue({ items: [tenant, busy], total: 2 })
    const wrapper = mountView()
    await flushPromises()

    wrapper.vm.pickTenant(busy)
    expect(wrapper.vm.form.tenant_id).toBeNull()
    expect(messages.warning).toHaveBeenCalledWith(expect.stringContaining('李四 已有生效中的合同'))
    expect(messages.warning).toHaveBeenCalledWith(expect.stringContaining('102'))

    // 模板上同样不可点：带 disabled 样式与 aria-disabled
    const nodes = wrapper.findAll('.pick-tenant')
    expect(nodes.length).toBe(2)
    expect(nodes[1].classes()).toContain('disabled')
    expect(nodes[1].attributes('aria-disabled')).toBe('true')
    expect(nodes[1].attributes('tabindex')).toBe('-1')
  })

  it('待生效/即将到期同样算生效中；到期未退租（expired）不算，可先签新居', async () => {
    const wrapper = mountView()
    await flushPromises()
    for (const status of ['pending', 'expiring', 'active']) {
      expect(wrapper.vm.hasLiveLease({ current_lease: { status } })).toBe(true)
    }
    // 后端 find_overlaps 用 LIVE_LEASE_STATUSES（不含 expired），与此处同口径
    expect(wrapper.vm.hasLiveLease({ current_lease: { status: 'expired' } })).toBe(false)
    expect(wrapper.vm.hasLiveLease({ current_lease: null })).toBe(false)
    expect(wrapper.vm.hasLiveLease({})).toBe(false)

    wrapper.vm.pickTenant({ ...tenant, current_lease: { status: 'expired' } })
    expect(wrapper.vm.form.tenant_id).toBe(tenant.id)
  })

  it('签约失败时停留当前页，loading 复位', async () => {
    apiMocks.createLease.mockRejectedValueOnce(new Error('boom'))
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.pickRoom(room(1, '101'))
    wrapper.vm.pickTenant(tenant)

    await expect(wrapper.vm.submit()).resolves.toBeUndefined()
    expect(routerMock.push).not.toHaveBeenCalled()
    expect(messages.success).not.toHaveBeenCalled()
    expect(wrapper.vm.submitting).toBe(false)
  })

  it('没有「已核对」勾选框：必填填完「确认签约」即可点，点击先弹明细、不直接提交', async () => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.pickRoom(room(1, '101'))
    wrapper.vm.pickTenant(tenant)
    wrapper.vm.step = 2
    await flushPromises()

    expect(wrapper.text()).not.toContain('已核对房间、租客与合同条款')
    const button = wrapper.find('[data-test="sign-button"]')
    expect(button.attributes('disabled')).toBeUndefined()

    await button.trigger('click')
    await flushPromises()
    expect(apiMocks.createLease).not.toHaveBeenCalled()
    const details = wrapper.find('[data-test="confirm-details"]')
    expect(details.exists()).toBe(true)
    const text = details.text()
    for (const expected of ['东院 · 101', '张三', '13800000001', '月租', '房屋押金', '电费押金', '押金合计', '每月 1 日', '大人 1']) {
      expect(text).toContain(expected)
    }
  })

  it('明细弹窗里的金额（月租、两笔押金、押金合计）都带 money 样式，文字信息不带', async () => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.pickRoom(room(1, '101'))
    wrapper.vm.pickTenant(tenant)
    wrapper.vm.step = 2
    await flushPromises()
    wrapper.vm.openConfirm()
    await flushPromises()
    const rows = [...wrapper.findAll('[data-test="confirm-details"] dt')].map((dt) => dt.text())
    const cells = wrapper.findAll('[data-test="confirm-details"] dd')
    const moneyLabels = rows.filter((_, i) => cells[i].classes().includes('money'))
    expect(moneyLabels).toEqual(['月租', '房屋押金', '电费押金', '押金合计'])
  })

  it('必填没填完时点击确认可定位错误，不会弹明细', async () => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.pickRoom(room(1, '101'))
    wrapper.vm.pickTenant(tenant)
    wrapper.vm.step = 2
    wrapper.vm.form.rent_price = undefined
    await flushPromises()

    const button = wrapper.find('[data-test="sign-button"]')
    expect(button.attributes('disabled')).toBeUndefined()
    await button.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="confirm-details"]').exists()).toBe(false)
    expect(wrapper.vm.validationProblem.message).toBe('请填写月租，金额需大于 0')
    expect(wrapper.vm.validationProblem).toEqual({ field: 'rent_price', message: '请填写月租，金额需大于 0', step: 2 })
    expect(document.activeElement).toBe(wrapper.find('[data-field="rent_price"] input').element)
  })

  it('明细弹窗里「返回修改」关闭弹窗不提交；「确认并签约」才提交并跳转', async () => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.pickRoom(room(1, '101'))
    wrapper.vm.pickTenant(tenant)
    wrapper.vm.step = 2
    await flushPromises()
    wrapper.vm.openConfirm()
    await flushPromises()

    await wrapper.find('[data-test="confirm-back"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="confirm-details"]').exists()).toBe(false)
    expect(apiMocks.createLease).not.toHaveBeenCalled()

    wrapper.vm.openConfirm()
    await flushPromises()
    await wrapper.find('[data-test="confirm-submit"]').trigger('click')
    await flushPromises()
    expect(apiMocks.createLease).toHaveBeenCalledTimes(1)
    expect(routerMock.push).toHaveBeenCalledWith({ path: '/leases/100', query: { tab: 'bills' } })
  })

  it('明细里列出黑名单租客的强制签约状态与备注', async () => {
    const blacklisted = { ...tenant, is_blacklist: true }
    apiMocks.listTenants.mockResolvedValue({ items: [blacklisted], total: 1 })
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.pickRoom(room(1, '101'))
    wrapper.vm.pickTenant(blacklisted)
    wrapper.vm.step = 2
    wrapper.vm.form.force = true
    wrapper.vm.form.remark = '押一付一'
    await flushPromises()
    wrapper.vm.openConfirm()
    await flushPromises()
    const text = wrapper.find('[data-test="confirm-details"]').text()
    expect(text).toContain('已确认仍然签约')
    expect(text).toContain('押一付一')
  })

  it('黑名单租客没表态就不进核对：停在警示处，焦点在勾选框', async () => {
    const blacklisted = { ...tenant, is_blacklist: true }
    apiMocks.listTenants.mockResolvedValue({ items: [blacklisted], total: 1 })
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.pickRoom(room(1, '101'))
    wrapper.vm.pickTenant(blacklisted)
    wrapper.vm.step = 2
    await flushPromises()
    wrapper.vm.openConfirm()
    await flushPromises()
    expect(wrapper.find('[data-test="confirm-details"]').exists()).toBe(false)
    expect(wrapper.vm.validationProblem.field).toBe('force')
    expect(wrapper.find('[data-field="force"]').text()).toContain('请先确认')
  })

  it('后端说房间被占了：关掉核对，回到选房并重新拉空房', async () => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.pickRoom(room(1, '101'))
    wrapper.vm.pickTenant(tenant)
    wrapper.vm.step = 2
    await flushPromises()
    wrapper.vm.openConfirm()
    await flushPromises()
    const calls = apiMocks.listRooms.mock.calls.length
    apiMocks.createLease.mockRejectedValueOnce({ response: { data: { error: 'room_not_rentable', message: '该房间已被出租' } } })
    await wrapper.vm.submit()
    await flushPromises()
    expect(wrapper.vm.step).toBe(0)
    expect(wrapper.vm.validationProblem).toMatchObject({ field: 'room_id', message: '该房间已被出租' })
    expect(apiMocks.listRooms.mock.calls.length).toBeGreaterThan(calls)
    expect(wrapper.find('[data-test="confirm-details"]').exists()).toBe(false)
  })

  it('搜不到租客时一键新建，并把输入的电话带过去', async () => {
    apiMocks.listTenants.mockResolvedValue({ items: [], total: 0 })
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.step = 1
    wrapper.vm.tenantKeyword = '138 0000 9999'
    await flushPromises()
    await wrapper.find('[data-test="create-from-search"]').trigger('click')
    expect(wrapper.vm.tenantMode).toBe('new')
    expect(wrapper.vm.newTenant.phone).toBe('13800009999')
  })

  it('金额输入接后端下发的入库上限（不再让超限值进到后端）', async () => {
    const wrapper = mountView()
    await flushPromises()
    const numericFields = wrapper.findAllComponents({ name: 'InputNumber' })
    const maxes = numericFields.map((node) => String(node.props('max')))
    expect(maxes).toContain(String(metaMock.limits.moneyMax))
    // 交租日 28 是业务规则（账期对齐），不是入库上限，不受影响
    expect(maxes).toContain('28')
    const mins = numericFields.map((node) => String(node.props('min')))
    // 月租下限 1：后端 LeaseCreateIn 是 gt=0
    expect(mins).toContain('1')
  })
})

describe('LeaseCreate 提交前校验', () => {
  const ready = async () => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.pickRoom(room(1, '101'))
    wrapper.vm.pickTenant(tenant)
    wrapper.vm.step = 2
    return wrapper
  }

  it.each([
    ['rent_price', undefined, '请填写月租，金额需大于 0'],
    ['deposit', undefined, '请填写押金；不收押金请明确填 0'],
    ['payment_day', undefined, '请填写交租日，范围 1-28 号'],
    ['payment_day', 31, '请填写交租日，范围 1-28 号'],
  ])('清空/越界的 %s 不提交，给中文提示', async (field, value, message) => {
    const wrapper = await ready()
    wrapper.vm.form[field] = value
    await wrapper.vm.submit()
    expect(apiMocks.createLease).not.toHaveBeenCalled()
    expect(wrapper.vm.validationProblem.message).toBe(message)
  })

  it('押金明确填 0 可以签约（不收押金是合法选择）', async () => {
    const wrapper = await ready()
    wrapper.vm.form.deposit = 0
    await wrapper.vm.submit()
    expect(apiMocks.createLease).toHaveBeenCalledWith(expect.objectContaining({ deposit: 0, payment_day: 1, rent_price: 1200 }))
  })

  // 规则变化（D1 只有月付 / D8 去掉固定费用）：原「固定费用半填/超限」「交租单位随周期」用例删除，改为下面两条
  it('D1/D8：只有月付，不再摆一个改不了的「付款周期」框；没有固定费用输入，提交 monthly 且不带 fixed_fees', async () => {
    const wrapper = await ready()
    expect(wrapper.find('[data-test="payment-cycle"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('付款周期')
    expect(wrapper.text()).not.toContain('固定费用')
    await wrapper.vm.submit()
    const payload = apiMocks.createLease.mock.calls[0][0]
    expect(payload.payment_cycle).toBe('monthly')
    expect(payload).not.toHaveProperty('fixed_fees')
  })

  it('确认摘要的房间状态取自枚举，交租日按月展示', async () => {
    const wrapper = await ready()
    expect(wrapper.text()).toContain('空置')
    expect(wrapper.text()).not.toContain('空闲')
    expect(wrapper.text()).toContain('每月 1 日')
  })
})

describe('LeaseCreate 电费押金与入住人数', () => {
  const ready = async () => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.pickRoom(room(1, '101'))
    wrapper.vm.pickTenant(tenant)
    wrapper.vm.step = 2
    return wrapper
  }

  it('电费押金默认取配置 electric_deposit_default，大人默认 1、小孩默认 0，一并提交', async () => {
    const wrapper = await ready()
    expect(wrapper.vm.form.electric_deposit).toBe(300)
    expect(wrapper.vm.form.adults).toBe(1)
    expect(wrapper.vm.form.children).toBe(0)
    await wrapper.vm.submit()
    const payload = apiMocks.createLease.mock.calls[0][0]
    expect(payload).toEqual(expect.objectContaining({ deposit: 1200, electric_deposit: 300, adults: 1, children: 0 }))
    expect(payload).not.toHaveProperty('occupants')
  })

  it('电费押金可改为 0（不收），大人小孩可改；小孩清空按 0 提交', async () => {
    const wrapper = await ready()
    wrapper.vm.form.electric_deposit = 0
    wrapper.vm.form.adults = 3
    wrapper.vm.form.children = 2
    await wrapper.vm.submit()
    expect(apiMocks.createLease).toHaveBeenLastCalledWith(expect.objectContaining({ electric_deposit: 0, adults: 3, children: 2 }))
    wrapper.vm.form.children = null
    await wrapper.vm.submit()
    expect(apiMocks.createLease).toHaveBeenLastCalledWith(expect.objectContaining({ adults: 3, children: 0 }))
  })

  it.each([
    ['electric_deposit', undefined, '请填写电费押金；不收电费押金请明确填 0'],
    ['electric_deposit', -1, '电费押金需在 0 到 99999999.99 元之间'],
    ['adults', undefined, '入住大人数需为 1-20 的整数'],
    ['adults', 0, '入住大人数需为 1-20 的整数'],
    ['adults', 21, '入住大人数需为 1-20 的整数'],
    ['adults', 1.5, '入住大人数需为 1-20 的整数'],
    ['children', -1, '入住小孩数需为 0-20 的整数'],
    ['children', 21, '入住小孩数需为 0-20 的整数'],
  ])('清空/越界的 %s=%s 不提交，给中文提示', async (field, value, message) => {
    const wrapper = await ready()
    wrapper.vm.form[field] = value
    await wrapper.vm.submit()
    expect(apiMocks.createLease).not.toHaveBeenCalled()
    expect(wrapper.vm.validationProblem.message).toBe(message)
  })

  it('配置未下发时不擅自填默认值，要求明确填写', async () => {
    metaMock.config = {}
    const wrapper = await ready()
    expect(wrapper.vm.form.electric_deposit).toBeNull()
    await wrapper.vm.submit()
    expect(wrapper.vm.validationProblem.message).toBe('请填写电费押金；不收电费押金请明确填 0')
  })

  it('确认摘要分列房屋押金、电费押金与定点合计', async () => {
    const wrapper = await ready()
    wrapper.vm.form.deposit = 1200.1
    wrapper.vm.form.electric_deposit = 300.2
    await flushPromises()
    expect(wrapper.vm.depositTotal).toBe(1500.3)
    const text = wrapper.find('.confirmation-panel').text()
    expect(text).toContain('房屋押金')
    expect(text).toContain('电费押金')
    expect(text).toContain('押金合计')
    expect(text).toContain('¥1,500.30')
    expect(text).toContain('大人 1')
    expect(text).not.toContain('小孩 0')
  })
})

describe('LeaseCreate 入住电表读数', () => {
  const withReading = { reading: 1180, reading_date: '2026-09-10' }
  const ready = async (target = room(1, '101')) => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.pickRoom(target)
    wrapper.vm.pickTenant(tenant)
    wrapper.vm.step = 2
    await flushPromises()
    return wrapper
  }
  const confirmCells = (wrapper) => {
    const labels = [...wrapper.findAll('[data-test="confirm-details"] dt')].map((dt) => dt.text())
    const cells = wrapper.findAll('[data-test="confirm-details"] dd')
    const at = labels.indexOf('入住电表读数')
    return { present: at >= 0, text: at >= 0 ? cells[at].text() : '', classes: at >= 0 ? cells[at].classes() : [] }
  }

  it('第 3 步有「入住电表读数（度）」输入框：可留空，0 到读数上限，两位小数', async () => {
    const wrapper = await ready()
    const field = wrapper.find('[data-field="initial_electric_reading"]')
    expect(field.exists()).toBe(true)
    expect(field.attributes('label')).toBe('入住电表读数（度）')
    expect(field.attributes('help')).toBe('填入住时电表上的数字，作为第一次抄表的基数，入住当月电费才算得准；留空则第一次抄表只作基数、不收电费')
    expect(field.attributes('hint')).toBeUndefined()
    const input = wrapper.findAllComponents({ name: 'InputNumber' }).find((node) => node.attributes('aria-label') === '入住电表读数（度）')
    expect(String(input.props('min'))).toBe('0')
    expect(String(input.props('max'))).toBe(String(metaMock.limits.readingMax))
    expect(input.props('formatOptions')).toEqual({ minimumFractionDigits: 2, maximumFractionDigits: 2 })
    // 可选：留空不挡签约
    expect(wrapper.vm.form.initial_electric_reading).toBeNull()
    await wrapper.vm.submit()
    expect(wrapper.vm.validationProblem).toBeNull()
    expect(apiMocks.createLease).toHaveBeenCalledTimes(1)
  })

  it('填了就带进 payload（数字），没填不带这个字段', async () => {
    const wrapper = await ready()
    await wrapper.vm.submit()
    expect(apiMocks.createLease.mock.calls[0][0]).not.toHaveProperty('initial_electric_reading')

    await wrapper.find('[data-field="initial_electric_reading"] input').setValue('100.5')
    await wrapper.vm.submit()
    expect(apiMocks.createLease.mock.calls[1][0].initial_electric_reading).toBe(100.5)

    wrapper.vm.form.initial_electric_reading = 0
    await wrapper.vm.submit()
    expect(apiMocks.createLease.mock.calls[2][0].initial_electric_reading).toBe(0)

    wrapper.vm.form.initial_electric_reading = null
    await wrapper.vm.submit()
    expect(apiMocks.createLease.mock.calls[3][0]).not.toHaveProperty('initial_electric_reading')
  })

  it('房间已有读数：输入框换成只读说明，不提交（即使表单里残留了值）', async () => {
    const wrapper = await ready({ ...room(2, '102'), last_electric_reading: withReading })
    const field = wrapper.find('[data-field="initial_electric_reading"]')
    expect(field.find('input').exists()).toBe(false)
    expect(field.find('[data-test="initial-reading-existing"]').text()).toBe('该房间已有电表读数 1180 度（2026-09-10），入住读数沿用，无需填写')
    wrapper.vm.form.initial_electric_reading = 100
    await wrapper.vm.submit()
    expect(apiMocks.createLease).toHaveBeenCalledTimes(1)
    expect(apiMocks.createLease.mock.calls[0][0]).not.toHaveProperty('initial_electric_reading')
    expect(wrapper.vm.validationProblem).toBeNull()
  })

  it('读数带小数时原样显示，不补零不丢位', async () => {
    const wrapper = await ready({ ...room(2, '102'), last_electric_reading: { reading: 1180.5, reading_date: '2026-09-10' } })
    expect(wrapper.find('[data-test="initial-reading-existing"]').text()).toContain('1180.5 度（2026-09-10）')
  })

  it('核对明细与右侧侧栏：填了显示「X 度」，没填说明首次抄表只作基数，已有读数显示沿用；都不是金额样式', async () => {
    const wrapper = await ready()
    wrapper.vm.openConfirm()
    await flushPromises()
    let cell = confirmCells(wrapper)
    expect(cell.present).toBe(true)
    expect(cell.text).toBe('未填（首次抄表只作基数，不收电费）')
    expect(cell.classes).not.toContain('money')
    expect(wrapper.find('[data-test="summary-initial-reading"]').text()).toBe('未填（首次抄表只作基数，不收电费）')

    wrapper.vm.confirmVisible = false
    wrapper.vm.form.initial_electric_reading = 100
    wrapper.vm.openConfirm()
    await flushPromises()
    cell = confirmCells(wrapper)
    expect(cell.text).toBe('100 度')
    expect(cell.classes).not.toContain('money')
    expect(wrapper.find('[data-test="summary-initial-reading"]').text()).toBe('100 度')
  })

  it('已有读数的房间：明细与侧栏显示「沿用已有读数 X 度」', async () => {
    const wrapper = await ready({ ...room(2, '102'), last_electric_reading: withReading })
    wrapper.vm.openConfirm()
    await flushPromises()
    expect(confirmCells(wrapper).text).toBe('沿用已有读数 1180 度')
    expect(wrapper.find('[data-test="summary-initial-reading"]').text()).toBe('沿用已有读数 1180 度')
  })

  it('明细里的金额行仍只有月租、两笔押金和押金合计（读数行不带 money 样式）', async () => {
    const wrapper = await ready()
    wrapper.vm.form.initial_electric_reading = 100
    wrapper.vm.openConfirm()
    await flushPromises()
    const labels = [...wrapper.findAll('[data-test="confirm-details"] dt')].map((dt) => dt.text())
    const cells = wrapper.findAll('[data-test="confirm-details"] dd')
    expect(labels.filter((_, i) => cells[i].classes().includes('money'))).toEqual(['月租', '房屋押金', '电费押金', '押金合计'])
  })

  it.each([
    [10000000000, '入住电表读数需在 0 到 9999999999.99 度之间'],
    [-1, '入住电表读数需在 0 到 9999999999.99 度之间'],
  ])('读数 %s 越界不提交，给中文提示并定位到该字段', async (value, message) => {
    const wrapper = await ready()
    wrapper.vm.form.initial_electric_reading = value
    await wrapper.vm.submit()
    expect(apiMocks.createLease).not.toHaveBeenCalled()
    expect(wrapper.vm.validationProblem).toEqual({ field: 'initial_electric_reading', message, step: 2 })
    await flushPromises()
    expect(wrapper.find('[data-field="initial_electric_reading"]').attributes('error')).toBe(message)
  })

  it('读数上限取后端下发值，恰好等于上限可以提交', async () => {
    const wrapper = await ready()
    wrapper.vm.form.initial_electric_reading = metaMock.limits.readingMax
    await wrapper.vm.submit()
    expect(apiMocks.createLease).toHaveBeenCalledWith(expect.objectContaining({ initial_electric_reading: metaMock.limits.readingMax }))
  })

  it('换选房间会清掉之前填的入住读数（那是另一块表的数字）', async () => {
    const wrapper = await ready()
    wrapper.vm.form.initial_electric_reading = 100
    wrapper.vm.pickRoom(room(3, '103'))
    expect(wrapper.vm.form.initial_electric_reading).toBeNull()
    wrapper.vm.form.initial_electric_reading = 50
    wrapper.vm.pickRoom(room(3, '103')) // 重复点同一间不清
    expect(wrapper.vm.form.initial_electric_reading).toBe(50)
  })

  it('后端拒绝（如读数链上刚有了读数）时停留当前步骤，已填内容保留', async () => {
    apiMocks.createLease.mockRejectedValueOnce(new Error('该房间已有电表读数 1180（2026-09-10），入住读数沿用，无需填写'))
    const wrapper = await ready()
    wrapper.vm.form.initial_electric_reading = 100
    await wrapper.vm.submit()
    expect(routerMock.push).not.toHaveBeenCalled()
    expect(wrapper.vm.step).toBe(2)
    expect(wrapper.vm.form.initial_electric_reading).toBe(100)
  })
})

describe('LeaseCreate 租期推导到期日', () => {
  // 到期日会提交给后端并决定每一期账期，月末、短月、跨年、闰年都要钉住
  it.each([
    ['2026-03-01', 12, '2027-02-28'],
    ['2026-11-15', 3, '2027-02-14'],
    ['2026-08-30', 6, '2027-02-27'],
    ['2026-01-31', 1, '2026-02-28'],
    ['2026-04-30', 1, '2026-05-31'],
    ['2027-12-31', 2, '2028-02-29'],
  ])('起租 %s 租 %i 个月到期 %s', async (start, months, expected) => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.form.start_date = start
    wrapper.vm.applyTermMonths(months)
    expect(wrapper.vm.form.end_date).toBe(expected)
  })

  it('手动改过到期日后，改起租日不再覆盖到期日', async () => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.form.start_date = '2026-03-01'
    wrapper.vm.applyTermMonths(12)
    wrapper.vm.form.end_date = '2027-06-30'
    wrapper.vm.onEndDateChange('2027-06-30')
    wrapper.vm.form.start_date = '2026-04-01'
    wrapper.vm.onStartDateChange('2026-04-01')
    expect(wrapper.vm.form.end_date).toBe('2027-06-30')
  })
})
