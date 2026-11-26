import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { deferred } from '../test/nuxtUIStubs'
import { nuxtUIStubs } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({ getSystemInvariants: vi.fn() }))
const userMock = vi.hoisted(() => ({ isAdmin: false }))

vi.mock('../api', () => apiMocks)
vi.mock('../stores/user', () => ({ useUserStore: () => userMock }))

const { default: IntegrityAlert } = await import('./IntegrityAlert.vue')

const issue = (key, title, violations, samples = ['东院 101 · 2026-09 · 账单 ZD20260901001 · 应收 ¥100.00，行项目 ¥80.00']) => ({
  key,
  label: title,
  title,
  violations,
  samples,
  advice: '请重新核对费用行后联系管理员处理。',
})

const brokenIntegrity = () => ({
  ok: false,
  checked_at: '2026-09-30 10:00:00',
  issues: [
    issue('bill_due', '账单应收金额异常', 2),
    issue('received_sum', '收付款流水不一致', 21, ['西院 202 · 2026-09 · 单据 SK20260901002 · 已收 ¥50.00，流水 ¥40.00']),
  ],
})

const detail = (key, violations = 21, samples = Array.from({ length: 20 }, (_, index) => `东院 10${index + 1} · 2026-09 · 单据 ZD${index + 1} · 金额 ¥${index + 1}.00`)) => ({
  ok: false,
  checked_at: '2026-09-30 10:01:00',
  checks: [{ ...issue(key, key === 'bill_due' ? '账单应收金额异常' : '收付款流水不一致', violations, samples), has_more: violations > samples.length }],
})

const mountView = (integrity = brokenIntegrity()) => mount(IntegrityAlert, {
  props: { integrity },
  global: { stubs: nuxtUIStubs() },
})

const expand = (wrapper) => wrapper.findAll('button').find((b) => /样本与建议/.test(b.text())).trigger('click')

beforeEach(() => {
  vi.clearAllMocks()
  userMock.isAdmin = false
})

describe('IntegrityAlert', () => {
  it('默认收起样本与建议，只留每类标题和数量', async () => {
    const wrapper = mountView()
    expect(wrapper.find('[title="发现23项数据异常"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('账单应收金额异常')
    expect(wrapper.text()).toContain('21 项')
    expect(wrapper.find('.integrity-samples').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('请重新核对费用行后联系管理员处理')
    await expand(wrapper)
    expect(wrapper.find('.integrity-samples').exists()).toBe(true)
    await expand(wrapper)
    expect(wrapper.find('.integrity-samples').exists()).toBe(false)
  })

  it('展开后显示异常数量、位置金额样本和处理建议', async () => {
    const wrapper = mountView()
    await expand(wrapper)
    const text = wrapper.text()
    expect(wrapper.find('[title="发现23项数据异常"]').exists()).toBe(true)
    expect(text).toContain('东院 101')
    expect(text).toContain('账单 ZD20260901001')
    expect(text).toContain('¥100.00')
    expect(text).toContain('请重新核对费用行后联系管理员处理')
  })

  it('概览每类最多显示3条样本，并提示剩余异常可查看明细', async () => {
    userMock.isAdmin = true
    const samples = Array.from({ length: 5 }, (_, index) => `东院 10${index + 1} · 2026-09 · 单据 ZD${index + 1} · 金额 ¥${index + 1}.00`)
    const wrapper = mountView({ ok: false, checked_at: '2026-09-30 10:00:00', issues: [issue('bill_due', '账单应收金额异常', 5, samples)] })
    await expand(wrapper)
    expect(wrapper.findAll('.integrity-samples li')).toHaveLength(3)
    expect(wrapper.text()).toContain('另外 2 项异常')
    expect(wrapper.text()).toContain('查看异常明细')
  })

  it('管理员可按类别和分页请求明细，展示20条后进入下一页', async () => {
    userMock.isAdmin = true
    apiMocks.getSystemInvariants.mockResolvedValueOnce(detail('bill_due'))
    const wrapper = mountView()

    await wrapper.vm.openDetails(wrapper.vm.issues[0])
    await flushPromises()
    expect(apiMocks.getSystemInvariants).toHaveBeenCalledWith({ check_key: 'bill_due', page: 1, page_size: 20 })
    expect(wrapper.vm.detailCheck.samples).toHaveLength(20)
    expect(wrapper.text()).toContain('检查时间：2026-09-30 10:01:00')

    apiMocks.getSystemInvariants.mockResolvedValueOnce(detail('bill_due', 21, ['西院 202 · 2026-09 · 单据 ZD20260901022 · 金额 ¥22.00']))
    await wrapper.vm.onPageChange(2)
    await flushPromises()
    expect(apiMocks.getSystemInvariants).toHaveBeenLastCalledWith({ check_key: 'bill_due', page: 2, page_size: 20 })
    expect(wrapper.text()).toContain('ZD20260901022')

    apiMocks.getSystemInvariants.mockResolvedValueOnce(detail('received_sum', 1, ['南院 301 · 2026-09 · 单据 SK1 · 金额 ¥40.00']))
    await wrapper.vm.onCategoryChange('received_sum')
    await flushPromises()
    expect(apiMocks.getSystemInvariants).toHaveBeenLastCalledWith({ check_key: 'received_sum', page: 1, page_size: 20 })
  })

  it('房管员可阅读概览但没有管理员明细/重检入口', async () => {
    const wrapper = mountView()
    await expand(wrapper)
    expect(wrapper.text()).toContain('联系管理员')
    expect(wrapper.text()).not.toContain('查看异常明细')
    expect(wrapper.text()).not.toContain('重新检查')
    expect(apiMocks.getSystemInvariants).not.toHaveBeenCalled()
  })

  it('类别快速切换丢弃旧响应，明细失败可重试', async () => {
    userMock.isAdmin = true
    const first = deferred()
    const second = deferred()
    apiMocks.getSystemInvariants.mockImplementation(({ check_key: key }) => key === 'bill_due' ? first.promise : second.promise)
    const wrapper = mountView()

    wrapper.vm.openDetails(wrapper.vm.issues[0])
    await Promise.resolve()
    wrapper.vm.onCategoryChange('received_sum')
    second.resolve(detail('received_sum', 1, ['西院 202 · 2026-09 · 单据 SK2 · 金额 ¥40.00']))
    await flushPromises()
    expect(wrapper.vm.detailCheck.key).toBe('received_sum')

    first.resolve(detail('bill_due'))
    await flushPromises()
    expect(wrapper.vm.detailCheck.key).toBe('received_sum')

    apiMocks.getSystemInvariants.mockReset()
    apiMocks.getSystemInvariants.mockRejectedValueOnce(new Error('网络失败'))
    await wrapper.vm.onCategoryChange('bill_due')
    await flushPromises()
    expect(wrapper.vm.detailError).toBeTruthy()

    apiMocks.getSystemInvariants.mockResolvedValueOnce(detail('bill_due', 1, ['东院 101 · 2026-09 · 单据 ZD1 · 金额 ¥80.00']))
    await wrapper.vm.retryDetail()
    await flushPromises()
    expect(wrapper.vm.detailError).toBeNull()
    expect(wrapper.vm.detailCheck.key).toBe('bill_due')
  })

  it('关闭后快速重开不会被旧的 closed 回调清掉新请求', async () => {
    userMock.isAdmin = true
    const first = deferred()
    const second = deferred()
    apiMocks.getSystemInvariants.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
    const wrapper = mountView()

    wrapper.vm.openDetails(wrapper.vm.issues[0])
    wrapper.vm.drawerVisible = false
    wrapper.vm.openDetails(wrapper.vm.issues[1])
    wrapper.vm.onDrawerClosed()
    second.resolve(detail('received_sum', 1, ['西院 202 · 2026-09 · 单据 SK2 · 金额 ¥40.00']))
    await flushPromises()

    expect(wrapper.vm.detailCheck.key).toBe('received_sum')
    first.resolve(detail('bill_due'))
    await flushPromises()
    expect(wrapper.vm.detailCheck.key).toBe('received_sum')
  })

  it('单类明细返回 ok 时明确提示该类别已恢复', async () => {
    userMock.isAdmin = true
    apiMocks.getSystemInvariants.mockResolvedValueOnce({
      ok: true,
      checked_at: '2026-09-30 10:03:00',
      checks: [{ key: 'bill_due', label: '账单应收金额异常', title: '账单应收金额异常', ok: true, violations: 0, samples: [], advice: '无需处理。' }],
    })
    const wrapper = mountView()
    wrapper.vm.openDetails(wrapper.vm.issues[0])
    await flushPromises()
    expect(wrapper.find('[title="该类别已恢复"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('本次检查未发现该类别的数据异常')
  })

  it('原异常消除后明确提示已恢复', async () => {
    const wrapper = mountView()
    await wrapper.setProps({ integrity: { ok: true, checked_at: '2026-09-30 10:02:00', issues: [] } })
    expect(wrapper.find('.integrity-recovered').attributes('title')).toBe('数据已恢复')
    expect(wrapper.text()).toContain('本次检查未发现数据异常')
  })

  it('管理员重新检查失败显示内联重试，成功后向工作台提交新结论', async () => {
    userMock.isAdmin = true
    apiMocks.getSystemInvariants.mockRejectedValueOnce(new Error('检查接口失败'))
    const wrapper = mountView()
    await wrapper.vm.recheck()
    expect(wrapper.vm.checkError).toBeTruthy()
    expect(wrapper.text()).toContain('检查接口失败')

    apiMocks.getSystemInvariants.mockResolvedValueOnce({ ok: true, checked_at: '2026-09-30 10:04:00', checks: [] })
    await wrapper.vm.recheck()
    expect(wrapper.emitted('checked')[0][0]).toMatchObject({ ok: true, checked_at: '2026-09-30 10:04:00', issues: [] })
  })
})

describe('IntegrityAlert 跳转', () => {
  it('每条样本按后端给的目标放「查看…」按钮；管理员另有「去数据自检处理」；没有改账入口', async () => {
    userMock.isAdmin = true
    const integrity = brokenIntegrity()
    integrity.issues[0].targets = [{ type: 'bill', bill_no: 'ZD20260901001' }]
    const wrapper = mountView(integrity)
    await expand(wrapper)
    const links = wrapper.findAll('[data-test="issue-link"]')
    expect(links).toHaveLength(1)
    expect(links[0].text()).toBe('查看账单')
    expect(wrapper.find('[data-test="integrity-page-link"]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('重算')
  })

  it('房管员看得到样本的跳转，看不到自检页入口', async () => {
    const integrity = brokenIntegrity()
    integrity.issues[0].targets = [{ type: 'room', room_id: 7 }]
    const wrapper = mountView(integrity)
    await expand(wrapper)
    expect(wrapper.find('[data-test="issue-link"]').text()).toBe('查看房间')
    expect(wrapper.find('[data-test="integrity-page-link"]').exists()).toBe(false)
  })
})
