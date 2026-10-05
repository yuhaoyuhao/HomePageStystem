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
})
