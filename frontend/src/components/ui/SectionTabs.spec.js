import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import SectionTabs from './SectionTabs.vue'

const items = [
  { value: 'bills', label: '账单' },
  { value: 'files', label: '附件' },
]

describe('SectionTabs', () => {
  it('当前选中项带 active 与 data-indicator-target', () => {
    const wrapper = mount(SectionTabs, { props: { modelValue: 'bills', items, label: '合同分区' } })
    const buttons = wrapper.findAll('button')
    expect(buttons[0].classes()).toContain('active')
    expect(buttons[0].attributes('data-indicator-target')).toBe('true')
    expect(buttons[1].attributes('data-indicator-target')).toBeUndefined()
  })

  it('点击切换并抛出 update:modelValue', async () => {
    const wrapper = mount(SectionTabs, { props: { modelValue: 'bills', items, label: '合同分区' } })
    await wrapper.findAll('button')[1].trigger('click')
    expect(wrapper.emitted('update:modelValue')[0]).toEqual(['files'])
  })

  it('指示层是装饰性的，不进无障碍树', () => {
    const wrapper = mount(SectionTabs, { props: { modelValue: 'bills', items, label: '合同分区' } })
    expect(wrapper.find('.section-tabs-indicator').attributes('aria-hidden')).toBe('true')
  })

  it('测不到位置时保留按钮自身的选中样式（降级路径）', () => {
    const wrapper = mount(SectionTabs, { props: { modelValue: 'bills', items, label: '合同分区' } })
    expect(wrapper.find('.section-tabs').classes()).not.toContain('has-indicator')
    expect(wrapper.findAll('button')[0].classes()).toContain('active')
  })
})
