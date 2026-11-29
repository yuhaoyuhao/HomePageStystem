import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { deferred, nuxtUIStubs } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({
  listUsers: vi.fn(),
  createUser: vi.fn(),
  updateUser: vi.fn(),
  resetUserPassword: vi.fn(),
  unlockUser: vi.fn(),
  deleteUser: vi.fn(),
  listLogs: vi.fn(),
  listLogModules: vi.fn(),
  getConfig: vi.fn(),
  updateConfig: vi.fn(),
  downloadImportTemplate: vi.fn(),
  importPreview: vi.fn(),
  importCommit: vi.fn(),
  getSystemInvariants: vi.fn(),
  fixRoomStatus: vi.fn(),
  backfillElectricDeposit: vi.fn(),
}))

const storeMocks = vi.hoisted(() => ({
  meta: {
    setConfig: vi.fn(),
    limits: { importMaxMb: 2, moneyMax: 99999999.99, areaMax: 9999.99, readingMax: 9999999999.99 },
  },
  user: { isAdmin: true },
}))
const feedback = vi.hoisted(() => ({
  notify: { success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() },
  confirmAction: vi.fn().mockResolvedValue(true),
  promptAction: vi.fn().mockResolvedValue('newpassword'),
}))

vi.mock('../api', () => apiMocks)
vi.mock('../stores/meta', () => ({ useMetaStore: () => storeMocks.meta }))
vi.mock('../stores/user', () => ({ useUserStore: () => storeMocks.user }))
vi.mock('../services/feedback', () => feedback)
const routerMocks = vi.hoisted(() => ({ route: { path: '/system', query: {} }, push: vi.fn(), replace: vi.fn(() => Promise.resolve()), leaveGuard: null }))
vi.mock('vue-router', () => ({
  useRoute: () => routerMocks.route,
  useRouter: () => ({ push: routerMocks.push, replace: routerMocks.replace }),
  onBeforeRouteLeave: (guard) => { routerMocks.leaveGuard = guard },
}))

const { default: System } = await import('./System.vue')

const previewReport = () => ({
  summary: { valid: 1, failed: 0, total: 1 },
  rows: [],
})

const commitReport = () => ({
  summary: { imported: 1, failed: 0, total: 1 },
  rows: [],
})

const pick = (wrapper, kind, file) => {
  wrapper.vm.onFilePicked(kind, { target: { files: [file], value: 'selected' } })
}

const mountView = () => mount(System, { global: { stubs: nuxtUIStubs() } })
// GET /config 的结构：{ key: { value, remark } }，金额参数是字符串
// 参数范围由后端下发（C-12），这里按 services/settings.py 的现值构造
const CONFIG_RANGES = {
  reminder_days: { kind: 'int', min: 1, max: 365 },
  overdue_grace_days: { kind: 'int', min: 0, max: 90 },
  water_fee_per_adult: { kind: 'money', min: 0, max: 1000 },
  water_fee_per_child: { kind: 'money', min: 0, max: 1000 },
  electric_deposit_default: { kind: 'money', min: 0, max: 100000 },
}
const fullConfig = () => ({
  company_name: { value: '槐树院' }, reminder_days: { value: '14' }, overdue_grace_days: { value: '2' },
  water_fee_per_adult: { value: '15' }, water_fee_per_child: { value: '5' }, electric_deposit_default: { value: '300' },
  _limits: { config_ranges: CONFIG_RANGES },
})

beforeEach(() => {
  vi.clearAllMocks()
  // limits 是普通对象，clearAllMocks 不会还原被用例改过的值
  storeMocks.meta.limits.importMaxMb = 2
  apiMocks.listUsers.mockResolvedValue([])
  apiMocks.listLogs.mockResolvedValue({ items: [], total: 0, summary: {} })
  apiMocks.listLogModules.mockResolvedValue([])
  apiMocks.getConfig.mockResolvedValue({})
  apiMocks.importPreview.mockReset()
  apiMocks.importCommit.mockReset()
  apiMocks.getSystemInvariants.mockReset().mockResolvedValue({ ok: true, checked_at: '2026-10-02 09:00:00', issues: [] })
})

describe('System 用户、参数与日志', () => {
  it('成功查询空日志只显示一次空态，失败后显示重试提示', async () => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.tab = 'logs'
    await flushPromises()
    expect(wrapper.text().match(/还没有操作日志/g)).toHaveLength(1)
    expect(wrapper.text()).not.toContain('日志加载失败')
    apiMocks.listLogs.mockRejectedValueOnce(new Error('offline'))
    await wrapper.vm.loadLogs()
    await flushPromises()
    expect(wrapper.text()).toContain('日志加载失败，请检查网络后重试')
    expect(wrapper.text()).not.toContain('还没有操作日志')
  })
  it('保留用户角色编辑、重置密码、解锁与删除确认边界', async () => {
    const row = { id: 2, username: 'staff01', real_name: '小王', role: 'staff', status: 1, locked: true, phone: '13800000000', must_change_password: false }
    apiMocks.listUsers.mockResolvedValue([row])
    apiMocks.updateUser.mockResolvedValue({})
    apiMocks.resetUserPassword.mockResolvedValue({})
    apiMocks.unlockUser.mockResolvedValue({})
    apiMocks.deleteUser.mockResolvedValue({})
    const wrapper = mountView()
    await flushPromises()

    wrapper.vm.openUserDialog(row)
    wrapper.vm.userForm.role = 'admin'
    await wrapper.vm.saveUser()
    expect(apiMocks.updateUser).toHaveBeenCalledWith(2, { real_name: '小王', phone: '13800000000', role: 'admin' })

    await wrapper.vm.resetPwd(row)
    expect(apiMocks.resetUserPassword).toHaveBeenCalledWith(2, { new_password: 'newpassword' })
    await wrapper.vm.unlock(row)
    expect(apiMocks.unlockUser).toHaveBeenCalledWith(2)
    await wrapper.vm.removeUser(row)
    expect(feedback.confirmAction).toHaveBeenCalled()
    expect(apiMocks.deleteUser).toHaveBeenCalledWith(2)
  })

  it('C-19：自己那一行不给停用 / 删除 / 改角色；两次密码不一致不重置；导入落库前二次确认', async () => {
    storeMocks.user.user = { id: 1 }
    const me = { id: 1, username: 'admin', real_name: '房东', role: 'admin', status: 1, locked: false }
    const other = { id: 2, username: 'staff01', real_name: '小王', role: 'staff', status: 1, locked: false, deletable: true }
    // 用过系统的账号后端不让删：不摆删除按钮，说只能停用
    const veteran = { id: 3, username: 'staff02', real_name: '老李', role: 'staff', status: 1, locked: false, deletable: false }
    apiMocks.listUsers.mockResolvedValue([me, other, veteran])
    apiMocks.updateUser.mockResolvedValue({})
    try {
      const wrapper = mountView()
      await flushPromises()
      const rowText = (name) => wrapper.findAll('tr').find((tr) => tr.text().includes(name))?.text() || ''
      expect(rowText('房东')).toContain('当前登录')
      expect(rowText('房东')).not.toContain('删除')
      expect(rowText('小王')).toContain('删除')
      expect(rowText('老李')).not.toContain('删除')
      expect(rowText('老李')).toContain('只能停用')

      wrapper.vm.openUserDialog(me)
      wrapper.vm.userForm.role = 'staff'
      await wrapper.vm.saveUser()
      expect(apiMocks.updateUser).toHaveBeenCalledWith(1, { real_name: '房东', phone: '' })

      feedback.promptAction.mockResolvedValueOnce('password-1').mockResolvedValueOnce('password-2')
      await wrapper.vm.resetPwd(other)
      expect(apiMocks.resetUserPassword).not.toHaveBeenCalled()
      expect(feedback.notify.warning).toHaveBeenLastCalledWith('两次输入的密码不一致，未重置')

      apiMocks.importPreview.mockResolvedValue(previewReport())
      pick(wrapper, 'rooms', new File(['A'], 'a.xlsx'))
      await wrapper.vm.doPreview('rooms')
      feedback.confirmAction.mockResolvedValueOnce(false)
      await wrapper.vm.doCommit('rooms')
      expect(feedback.confirmAction).toHaveBeenLastCalledWith(expect.stringContaining('将导入房源'), expect.objectContaining({ title: '确认导入' }))
      expect(apiMocks.importCommit).not.toHaveBeenCalled()
    } finally { delete storeMocks.user.user }
  })

  it('保存业务参数后同步 meta 配置，并按服务端分页查询日志', async () => {
    apiMocks.getConfig.mockResolvedValue({ ...fullConfig() })
    apiMocks.updateConfig.mockResolvedValue({})
    apiMocks.listLogModules.mockResolvedValue(['用户', '系统'])
    apiMocks.listLogs.mockResolvedValue({ items: [], total: 0, summary: {} })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.vm.configForm.reminder_days).toBe(14)
    expect(wrapper.text()).toContain('数据状态正常')
    expect(wrapper.text()).toContain('2026-10-02 09:00:00')

    wrapper.vm.configForm.reminder_days = 21
    await wrapper.vm.saveConfig()
    expect(apiMocks.updateConfig).toHaveBeenCalledWith({ items: {
      company_name: '槐树院', reminder_days: '21', overdue_grace_days: '2',
      water_fee_per_adult: '15', water_fee_per_child: '5', electric_deposit_default: '300',
    } })
    expect(storeMocks.meta.setConfig).toHaveBeenCalled()

    await wrapper.vm.onLogModuleChange('用户')
    expect(apiMocks.listLogs).toHaveBeenLastCalledWith(expect.objectContaining({ module: '用户', page: 1 }), { silent: true })
    wrapper.vm.logDateStart = '2026-10-01'
    wrapper.vm.logDateEnd = '2026-10-02'
    await wrapper.vm.onLogDateChange()
    expect(apiMocks.listLogs).toHaveBeenLastCalledWith(expect.objectContaining({ start_date: '2026-10-01', end_date: '2026-10-02' }), { silent: true })
  })

  it('进入数据自检 tab 后只调用报告接口，不触发任何写操作', async () => {
    apiMocks.getSystemInvariants.mockResolvedValue({ ok: false, checked_at: '2026-10-02 09:10:00', issues: [{ key: 'bill_due', title: '账单应收', violations: 2, samples: ['ZD1'], advice: '请核查' }] })
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.tab = 'integrity'
    await flushPromises()
    expect(apiMocks.getSystemInvariants).toHaveBeenCalledTimes(1)
    expect(wrapper.vm.integrityIssueCount).toBe(2)
    expect(apiMocks.updateConfig).not.toHaveBeenCalled()
    expect(apiMocks.importCommit).not.toHaveBeenCalled()
  })

  it('有异常时概览卡给出进明细的按钮；每条异常按后端给的目标放跳转按钮', async () => {
    apiMocks.getSystemInvariants.mockResolvedValue({ ok: false, checked_at: '2026-10-02 09:10:00', checks: [
      { key: 'bill_due', title: '账单应收', ok: false, violations: 2, samples: ['ZD1 应收不一致', '没有目标的一条'], targets: [{ type: 'bill', bill_no: 'ZD1' }, null] },
      { key: 'room_status', title: '房态', ok: false, violations: 1, samples: ['房间 101'], targets: [{ type: 'room', room_id: 7 }] },
    ] })
    const wrapper = mountView()
    await flushPromises()
    await wrapper.find('[data-test="integrity-detail"]').trigger('click')
    await flushPromises()
    expect(wrapper.vm.tab).toBe('integrity')
    const rows = wrapper.findAll('.integrity-issue li')
    expect(rows.map((row) => row.findAll('button').map((button) => button.text().trim()))).toEqual([
      ['查看账单'], [], ['按合同重算房态', '查看房间'],
    ])
    expect(wrapper.vm.issueLink({ type: 'bill', bill_no: 'ZD1' }).to).toEqual({ path: '/bills', query: { keyword: 'ZD1' } })
    expect(wrapper.vm.issueLink({ type: 'room', room_id: 7 }).to).toBe('/rooms/7')
    expect(wrapper.vm.issueLink({ type: 'lease', lease_id: 9 }).to).toBe('/leases/9')
    expect(wrapper.vm.issueLink({ type: 'meter', period: '2026-09' }).to).toEqual({ path: '/meters', query: { period: '2026-09' } })
    expect(wrapper.vm.issueLink({ type: 'unknown' })).toBeNull()
  })

  it('明细列全：总览只带前几条的项按 check_key 逐页取完', async () => {
    const sample = (n) => `账单 ZD${n} 没有收入分桶`
    const target = (n) => ({ type: 'bill', bill_no: `ZD${n}` })
    const range = (from, to) => Array.from({ length: to - from + 1 }, (_, index) => from + index)
    apiMocks.getSystemInvariants.mockImplementation(async (params) => {
      if (!params) {
        return { ok: false, checked_at: '2026-10-02 09:10:00', checks: [
          { key: 'income_allocation', title: '缺分类', ok: false, violations: 130, has_more: true, samples: range(1, 20).map(sample), targets: range(1, 20).map(target) },
          { key: 'room_status', title: '房态', ok: false, violations: 1, has_more: false, samples: ['房间 101'], targets: [{ type: 'room', room_id: 7 }] },
        ] }
      }
      const [from, to] = params.page === 1 ? [1, 100] : [101, 130]
      return { checks: [{ key: params.check_key, violations: 130, has_more: params.page === 1, samples: range(from, to).map(sample), targets: range(from, to).map(target) }] }
    })
    const wrapper = mountView()
    await flushPromises()
    // 只为没列全的那一项翻页；已经列全的房态不再请求
    expect(apiMocks.getSystemInvariants.mock.calls.map(([params]) => params)).toEqual([
      undefined,
      { check_key: 'income_allocation', page: 1, page_size: 100 },
      { check_key: 'income_allocation', page: 2, page_size: 100 },
    ])
    wrapper.vm.tab = 'integrity'
    await flushPromises()
    const rows = wrapper.findAll('.integrity-issue')[0].findAll('li')
    expect(rows).toHaveLength(130)
    expect(rows[129].text()).toContain('ZD130')
    expect(wrapper.text()).not.toContain('条数太多')
  })

  it('房态不一致可以直接处理：点了就按合同重算，然后重新自检', async () => {
    apiMocks.getSystemInvariants.mockResolvedValue({ ok: false, checked_at: '2026-10-02 09:10:00', checks: [
      { key: 'room_status', title: '房态', ok: false, violations: 1, samples: ['房间 101'], targets: [{ type: 'room', room_id: 7 }] },
    ] })
    apiMocks.fixRoomStatus.mockResolvedValue({ room_id: 7, room_no: '101', from: 'rented', to: 'vacant', changed: true })
    const wrapper = mountView()
    await flushPromises()

    // 重算只是让房态回到合同说的样子，不再先问「确定吗」
    feedback.confirmAction.mockClear()
    await wrapper.vm.fixRoom({ type: 'room', room_id: 7 })
    expect(feedback.confirmAction).not.toHaveBeenCalled()
    expect(apiMocks.fixRoomStatus).toHaveBeenCalledWith(7)
    expect(feedback.notify.success).toHaveBeenLastCalledWith('房间 101 的状态已按合同重算')
    expect(apiMocks.getSystemInvariants).toHaveBeenCalledTimes(2)
    // 账单类异常没有直接处理，只有跳转
    expect(wrapper.vm.canFixRoom({ key: 'bill_due' }, { type: 'bill', bill_no: 'ZD1' })).toBe(false)
  })

  it('数据正常时概览卡不出现「查看异常并处理」', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.find('[data-test="integrity-detail"]').exists()).toBe(false)
  })

  it('手动重新自检后说出结论；进页面自动跑的那一次不提示', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(feedback.notify.success).not.toHaveBeenCalledWith('自检完成，未发现异常数据')

    await wrapper.vm.recheckIntegrity()
    expect(apiMocks.getSystemInvariants).toHaveBeenCalledTimes(2)
    expect(feedback.notify.success).toHaveBeenLastCalledWith('自检完成，未发现异常数据')

    apiMocks.getSystemInvariants.mockResolvedValue({ ok: false, checked_at: '2026-10-02 09:10:00', issues: [{ key: 'bill_due', violations: 2 }] })
    await wrapper.vm.recheckIntegrity()
    expect(feedback.notify.warning).toHaveBeenLastCalledWith('自检完成，发现 2 项异常')

    // 接口失败时页面已经显示错误与重试，不再报「完成」
    feedback.notify.success.mockClear()
    feedback.notify.warning.mockClear()
    apiMocks.getSystemInvariants.mockRejectedValue(new Error('boom'))
    await wrapper.vm.recheckIntegrity()
    expect(feedback.notify.success).not.toHaveBeenCalled()
    expect(feedback.notify.warning).not.toHaveBeenCalled()
  })
})

describe('System 数据导入竞态', () => {
  it('预览 A 晚到而当前文件已切换为 B 时丢弃结果，不能确认或提交', async () => {
    const latePreview = deferred()
    apiMocks.importPreview.mockReturnValueOnce(latePreview.promise)
    const wrapper = mountView()
    await flushPromises()

    const fileA = new File(['A'], 'a.xlsx')
    const fileB = new File(['B'], 'b.xlsx')
    pick(wrapper, 'rooms', fileA)
    const previewing = wrapper.vm.doPreview('rooms')
    await flushPromises()
    expect(apiMocks.importPreview).toHaveBeenCalledWith('rooms', fileA)

    pick(wrapper, 'rooms', fileB)
    latePreview.resolve(previewReport())
    await previewing

    expect(wrapper.vm.picked.rooms).toBe(fileB)
    expect(wrapper.vm.reports.rooms).toBeNull()
    wrapper.vm.doCommit('rooms')
    expect(apiMocks.importCommit).not.toHaveBeenCalled()
  })

  it('提交只使用已预览文件，重复点击只发一次请求', async () => {
    const commit = deferred()
    apiMocks.importPreview.mockResolvedValue(previewReport())
    apiMocks.importCommit.mockReturnValue(commit.promise)
    const wrapper = mountView()
    await flushPromises()

    const file = new File(['A'], 'a.xlsx')
    pick(wrapper, 'rooms', file)
    await wrapper.vm.doPreview('rooms')
    expect(wrapper.vm.reports.rooms.file).toBe(file)

    const first = wrapper.vm.doCommit('rooms')
    const second = wrapper.vm.doCommit('rooms')
    await flushPromises()
    expect(apiMocks.importCommit).toHaveBeenCalledTimes(1)
    expect(apiMocks.importCommit).toHaveBeenCalledWith('rooms', file)

    commit.resolve(commitReport())
    await Promise.all([first, second])
    expect(wrapper.vm.picked.rooms).toBeNull()
    expect(wrapper.vm.reports.rooms.label).toBe('导入完成')
  })
})

describe('System 导入文件前置校验', () => {
  // 造一个「声称超过上限」的文件：造真实 2MB+ 的字节数组没必要，护栏只读 file.size
  const oversized = (name = 'big.xlsx') => {
    const file = new File(['x'], name)
    Object.defineProperty(file, 'size', { value: 3 * 1024 * 1024 })
    return file
  }

  it('超过后端上限的文件不进入待选列表，也不发预览请求', async () => {
    const wrapper = mountView()
    await flushPromises()

    pick(wrapper, 'rooms', oversized())
    expect(feedback.notify.warning).toHaveBeenCalledWith(expect.stringContaining('2MB'))
    expect(wrapper.vm.picked.rooms).toBeFalsy()
    expect(wrapper.vm.reports.rooms).toBeFalsy()

    wrapper.vm.doPreview('rooms')
    expect(apiMocks.importPreview).not.toHaveBeenCalled()
  })

  it('阈值取自 meta.limits 而不是前端写死的 MB 数', async () => {
    const wrapper = mountView()
    await flushPromises()
    // 同一个 3MB 文件：上限 2MB 时拒绝，放宽到 5MB 后放行
    pick(wrapper, 'rooms', oversized())
    expect(wrapper.vm.picked.rooms).toBeFalsy()

    storeMocks.meta.limits.importMaxMb = 5
    const file = oversized()
    feedback.notify.warning.mockClear()
    pick(wrapper, 'rooms', file)
    expect(feedback.notify.warning).not.toHaveBeenCalled()
    expect(wrapper.vm.picked.rooms).toBe(file)
  })

  it('非 .xlsx 文件在本地就被拒（accept 只是选择器提示，不是校验）', async () => {
    const wrapper = mountView()
    await flushPromises()

    pick(wrapper, 'leases', new File(['x'], '合同.csv'))
    expect(feedback.notify.warning).toHaveBeenCalledWith(expect.stringContaining('.xlsx'))
    expect(wrapper.vm.picked.leases).toBeFalsy()

    wrapper.vm.doPreview('leases')
    expect(apiMocks.importPreview).not.toHaveBeenCalled()
  })

  it('超限被拒后仍可重新选一个合法文件', async () => {
    const wrapper = mountView()
    await flushPromises()

    pick(wrapper, 'rooms', oversized())
    expect(wrapper.vm.picked.rooms).toBeFalsy()

    const good = new File(['x'], 'rooms.xlsx')
    pick(wrapper, 'rooms', good)
    expect(wrapper.vm.picked.rooms).toBe(good)

    apiMocks.importPreview.mockResolvedValue(previewReport())
    await wrapper.vm.doPreview('rooms')
    expect(apiMocks.importPreview).toHaveBeenCalledWith('rooms', good)
  })

  it('预览失败时 busy 复位（否则按钮永久转圈），不产生未捕获 rejection', async () => {
    apiMocks.importPreview.mockRejectedValueOnce(new Error('server boom'))
    const wrapper = mountView()
    await flushPromises()

    pick(wrapper, 'rooms', new File(['x'], 'rooms.xlsx'))
    await expect(wrapper.vm.doPreview('rooms')).resolves.toBeUndefined()
    expect(wrapper.vm.busy.rooms).toBe(false)
    expect(wrapper.vm.reports.rooms).toBeFalsy()
  })
})

describe('System 业务参数数字框', () => {
  it('数字框使用本次返回的提醒天数范围', async () => {
    const cfg = fullConfig()
    cfg._limits = { config_ranges: { ...CONFIG_RANGES, reminder_days: { kind: 'int', min: 3, max: 48 } } }
    apiMocks.getConfig.mockResolvedValue(cfg)
    const wrapper = mountView()
    wrapper.vm.tab = 'config'
    await flushPromises()
    const input = wrapper.findAll('input[type="number"]').find((field) => field.element.value === '14')
    expect(input.attributes('min')).toBe('3')
    expect(input.attributes('max')).toBe('48')
  })

  it('清空提醒天数时给中文提示，不会把 "undefined" 存进库', async () => {
    apiMocks.getConfig.mockResolvedValue(fullConfig())
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.configForm.reminder_days = undefined
    await wrapper.vm.saveConfig()
    expect(apiMocks.updateConfig).not.toHaveBeenCalled()
    expect(feedback.notify.warning).toHaveBeenCalledWith('请填写到期提前提醒天数（1-365 的整数）')

    wrapper.vm.configForm.reminder_days = 14
    wrapper.vm.configForm.overdue_grace_days = 120
    await wrapper.vm.saveConfig()
    expect(apiMocks.updateConfig).not.toHaveBeenCalled()
    expect(feedback.notify.warning).toHaveBeenLastCalledWith('逾期宽限天数需在 0-90 之间')
  })

  it('库里已经是 "undefined" 等脏值时回落默认值，不显示 NaN', async () => {
    apiMocks.getConfig.mockResolvedValue({ reminder_days: { value: 'undefined' }, overdue_grace_days: { value: 'NaN' } })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.vm.configForm.reminder_days).toBe(30)
    expect(wrapper.vm.configForm.overdue_grace_days).toBe(0)
    expect(wrapper.text()).not.toContain('NaN')
  })
})

describe('System 水费单价与电费押金参数', () => {
  it('加载大人/小孩水费与电费押金默认，改动后按字符串保存', async () => {
    apiMocks.getConfig.mockResolvedValue(fullConfig())
    apiMocks.updateConfig.mockResolvedValue({})
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.vm.configForm.water_fee_per_adult).toBe(15)
    expect(wrapper.vm.configForm.water_fee_per_child).toBe(5)
    expect(wrapper.vm.configForm.electric_deposit_default).toBe(300)
    wrapper.vm.configForm.water_fee_per_adult = 16.5
    wrapper.vm.configForm.electric_deposit_default = 0
    await wrapper.vm.saveConfig()
    expect(apiMocks.updateConfig).toHaveBeenCalledWith({ items: expect.objectContaining({ water_fee_per_adult: '16.5', water_fee_per_child: '5', electric_deposit_default: '0' }) })
  })

  it.each([
    ['water_fee_per_adult', undefined, '请填写大人每月水费（0-1000 元）'],
    ['water_fee_per_adult', 1001, '大人每月水费需在 0-1000 元之间'],
    ['water_fee_per_child', -1, '小孩每月水费需在 0-1000 元之间'],
    ['water_fee_per_child', 1.234, '小孩每月水费最多两位小数'],
    ['electric_deposit_default', 100001, '新签电费押金默认需在 0-100000 元之间'],
    ['electric_deposit_default', null, '请填写新签电费押金默认（0-100000 元）'],
  ])('%s=%s 时中文提示不保存', async (key, value, message) => {
    apiMocks.getConfig.mockResolvedValue(fullConfig())
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.configForm[key] = value
    await wrapper.vm.saveConfig()
    expect(apiMocks.updateConfig).not.toHaveBeenCalled()
    expect(feedback.notify.warning).toHaveBeenCalledWith(message)
  })
})

describe('System 补开电费押金', () => {
  const preview = { amount: '300.00', count: 2, leases: [
    { lease_id: 1, lease_no: 'HT1', room_no: '101', tenant_name: '张三' },
    { lease_id: 2, lease_no: 'HT2', room_no: '102', tenant_name: '李四' },
  ] }

  it('先 dry_run 预览，确认后执行 dry_run=false 并提示结果', async () => {
    apiMocks.backfillElectricDeposit.mockImplementation((dryRun) => Promise.resolve(dryRun ? preview : { ...preview }))
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.tab = 'config'
    await flushPromises()
    await wrapper.vm.previewBackfill()
    await flushPromises()
    expect(apiMocks.backfillElectricDeposit).toHaveBeenCalledWith(true)
    const text = wrapper.find('.backfill-card').text()
    expect(text).toContain('HT1')
    expect(text).toContain('李四')
    expect(text).toContain('¥300.00')

    await wrapper.vm.runBackfill()
    expect(feedback.confirmAction).toHaveBeenCalledWith(expect.stringContaining('2 份'), expect.objectContaining({ title: '补开电费押金' }))
    expect(apiMocks.backfillElectricDeposit).toHaveBeenLastCalledWith(false)
    expect(feedback.notify.success).toHaveBeenCalledWith('已为 2 份合同补开电费押金单（每份 ¥300.00）')
    expect(wrapper.vm.backfillPreview).toBeNull()
  })

  it('取消确认不执行；执行中重复点击不会重复提交', async () => {
    apiMocks.backfillElectricDeposit.mockResolvedValueOnce(preview)
    const wrapper = mountView()
    await flushPromises()
    await wrapper.vm.previewBackfill()
    feedback.confirmAction.mockResolvedValueOnce(false)
    await wrapper.vm.runBackfill()
    expect(apiMocks.backfillElectricDeposit).toHaveBeenCalledTimes(1)

    const pending = deferred()
    apiMocks.backfillElectricDeposit.mockReturnValueOnce(pending.promise)
    const first = wrapper.vm.runBackfill()
    await flushPromises()
    await wrapper.vm.runBackfill()
    expect(apiMocks.backfillElectricDeposit).toHaveBeenCalledTimes(2)
    pending.resolve({ ...preview })
    await first
  })

  it('没有需要补开的合同时不提供执行入口', async () => {
    apiMocks.backfillElectricDeposit.mockResolvedValueOnce({ amount: '300.00', count: 0, leases: [] })
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.tab = 'config'
    await wrapper.vm.previewBackfill()
    await flushPromises()
    expect(wrapper.find('.backfill-card').text()).toContain('没有需要补开电费押金的合同')
    await wrapper.vm.runBackfill()
    expect(apiMocks.backfillElectricDeposit).toHaveBeenCalledTimes(1)
  })

  it('非管理员看不到补开入口', async () => {
    storeMocks.user.isAdmin = false
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.tab = 'config'
    await flushPromises()
    expect(wrapper.find('.backfill-card').exists()).toBe(false)
    storeMocks.user.isAdmin = true
  })
})

describe('System 导入说明（D1 / D8）', () => {
  it('合同导入说明注明只支持月付、不再支持固定费用', async () => {
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.tab = 'imports'
    await flushPromises()
    const card = wrapper.findAll('.import-card').find((node) => node.text().includes('导入合同'))
    expect(card.text()).toContain('只支持月付')
    expect(card.text()).toContain('不再支持固定费用')
  })
})

describe('System 页签、参数快照、日志与停用撤销', () => {
  it('页签跟地址栏走：?tab=integrity 直接打开自检页，切页签写回地址栏', async () => {
    routerMocks.route.query = { tab: 'integrity' }
    try {
      const wrapper = mountView()
      await flushPromises()
      expect(wrapper.vm.tab).toBe('integrity')
      wrapper.vm.tab = 'logs'
      await flushPromises()
      expect(routerMocks.replace).toHaveBeenLastCalledWith({ query: { tab: 'logs' } })
    } finally { routerMocks.route.query = {} }
  })

  it('参数改了没保存：摘要卡仍显示已保存的值，切走页签和离开页面都先问', async () => {
    apiMocks.getConfig.mockResolvedValue(fullConfig())
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.vm.configDirty).toBe(false)
    wrapper.vm.tab = 'config'
    await flushPromises()
    const saved = wrapper.vm.savedConfig.reminder_days
    wrapper.vm.configForm.reminder_days = saved + 5
    await flushPromises()
    expect(wrapper.vm.configDirty).toBe(true)
    expect(wrapper.vm.savedConfig.reminder_days).toBe(saved)

    feedback.confirmAction.mockResolvedValueOnce(false)
    wrapper.vm.tab = 'users'
    await flushPromises()
    expect(wrapper.vm.tab).toBe('config')
    feedback.confirmAction.mockResolvedValueOnce(false)
    expect(await routerMocks.leaveGuard()).toBe(false)

    wrapper.vm.discardConfig()
    await flushPromises()
    expect(wrapper.vm.configDirty).toBe(false)
    expect(await routerMocks.leaveGuard()).toBe(true)
  })

  it('日志详情显示后端翻好的中文；有筛选时空态说范围内没有', async () => {
    apiMocks.listLogs.mockResolvedValue({ items: [{ id: 1, user_name: '房东', module: '报修', action: '更新工单', detail: { from: 'pending' }, detail_text: '工单：BX1 · 原状态：待受理', created_at: '2026-10-02T09:00:00' }], total: 1 })
    const wrapper = mountView()
    await flushPromises()
    wrapper.vm.tab = 'logs'
    await flushPromises()
    expect(wrapper.text()).toContain('工单：BX1 · 原状态：待受理')
    expect(wrapper.text()).not.toContain('"from"')

    apiMocks.listLogs.mockResolvedValue({ items: [], total: 0 })
    wrapper.vm.onLogModuleChange('报修')
    await flushPromises()
    expect(wrapper.text()).toContain('这个范围内没有日志')
    wrapper.vm.clearLogFilters()
    await flushPromises()
    expect(wrapper.text()).toContain('还没有操作日志')
  })

  it('停用账号不先问，提示上给撤销', async () => {
    const row = { id: 2, username: 'staff01', real_name: '小王', role: 'staff', status: 1, locked: false, deletable: false }
    apiMocks.listUsers.mockResolvedValue([row])
    apiMocks.updateUser.mockResolvedValue({})
    const wrapper = mountView()
    await flushPromises()
    feedback.confirmAction.mockClear()
    await wrapper.vm.toggleUser(row)
    expect(feedback.confirmAction).not.toHaveBeenCalled()
    expect(apiMocks.updateUser).toHaveBeenLastCalledWith(2, { status: 0 })
    const [, options] = feedback.notify.success.mock.calls.at(-1)
    await options.undo()
    expect(apiMocks.updateUser).toHaveBeenLastCalledWith(2, { status: 1 })
  })
})
