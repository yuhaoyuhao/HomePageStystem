import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LoadState from './LoadState.vue'
import { nuxtUIStubs } from '../../test/nuxtUIStubs'

describe('LoadState 请求结果文案', () => {
  it('失败优先于空数据，重试成功后只显示空态说明', async () => {
    const wrapper = mount(LoadState, {
      props: { error: new Error('offline'), empty: true, errorDescription: '合同加载失败，请重试', emptyDescription: '暂无合同' },
      global: { stubs: nuxtUIStubs() },
    })
    expect(wrapper.get('[role="alert"]').text()).toContain('合同加载失败，请重试')
    expect(wrapper.text()).not.toContain('暂无合同')
    await wrapper.get('button').trigger('click')
    expect(wrapper.emitted('retry')).toHaveLength(1)
    await wrapper.setProps({ error: null })
    expect(wrapper.text()).toBe('暂无合同')
    expect(wrapper.find('button').exists()).toBe(false)
  })

  it('加载期间不会提前显示空态', () => {
    const wrapper = mount(LoadState, { props: { loading: true, empty: true }, global: { stubs: nuxtUIStubs() } })
    expect(wrapper.get('[role="status"]').attributes('aria-label')).toBe('正在加载')
    expect(wrapper.text()).not.toContain('暂无记录')
  })

  it('骨架形状跟着内容走：stats 带数据条，table 只有行，默认仍是通用四行', () => {
    const skeleton = (props) => mount(LoadState, { props: { loading: true, ...props }, global: { stubs: nuxtUIStubs() } })
    // USkeleton 在测试里是空桩，这里只断言骨架的结构（数据条、行），不数骨架块
    const lines = skeleton({})
    expect(lines.get('.loading-skeleton').classes()).toContain('is-lines')
    expect(lines.find('.skeleton-strip').exists()).toBe(false)
    expect(lines.find('.skeleton-row').exists()).toBe(false)
    const stats = skeleton({ shape: 'stats' })
    expect(stats.get('.loading-skeleton').classes()).toContain('is-stats')
    expect(stats.find('.skeleton-strip').exists()).toBe(true)
    expect(stats.findAll('.skeleton-row')).toHaveLength(5)
    const table = skeleton({ shape: 'table' })
    expect(table.find('.skeleton-strip').exists()).toBe(false)
    expect(table.findAll('.skeleton-row')).toHaveLength(5)
    // 形状只换占位，读屏听到的仍是同一句「正在加载」
    expect(table.get('[role="status"]').attributes('aria-label')).toBe('正在加载')
  })
})

const mountWith = (error) => mount(LoadState, { props: { error, errorDescription: '合同详情加载失败，请检查网络后重试' }, global: { stubs: nuxtUIStubs() } })

describe('LoadState 失败态', () => {
  it.each([[403, '没有查看权限'], [404, '记录不存在']])('没有服务端说明时按 HTTP %i 提示', (status, message) => {
    const wrapper = mountWith({ userMessage: `请求失败（${status}）`, status })
    expect(wrapper.text()).toContain(message)
    expect(wrapper.text()).not.toContain('检查网络')
  })
  it('网络类失败：页面的说明 + 原因，给「重新加载」', () => {
    const wrapper = mountWith({ userMessage: '服务暂时不可用', status: 503 })
    expect(wrapper.text()).toContain('合同详情加载失败')
    expect(wrapper.find('[data-test="load-reason"]').text()).toBe('服务暂时不可用')
    expect(wrapper.text()).toContain('重新加载')
  })

  it('不存在 / 没权限：直接说原因，不说「检查网络」，不给没用的重试', () => {
    const wrapper = mountWith({ userMessage: '合同不存在', status: 404 })
    expect(wrapper.text()).toContain('合同不存在')
    expect(wrapper.text()).not.toContain('检查网络')
    expect(wrapper.text()).not.toContain('重新加载')
    expect(wrapper.text()).toContain('返回上一页')
  })
})
