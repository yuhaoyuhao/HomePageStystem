import { describe, it, expect, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import FilterTabs from './FilterTabs.vue'

const items = [
  { value: 'all', label: '全部' },
  { value: 'open', label: '未结', count: 3 },
  { value: 'done', label: '已结', count: 0 },
]

/** 记录 ResizeObserver 观察了哪些节点 */
const withObservedTargets = async (run) => {
  const observed = []
  const original = globalThis.ResizeObserver
  globalThis.ResizeObserver = class {
    constructor(callback) { this.callback = callback }
    observe(node) { observed.push(node) }
    unobserve() {}
    disconnect() {}
  }
  try {
    await run(observed)
  } finally {
    globalThis.ResizeObserver = original
  }
}

describe('FilterTabs', () => {
  it('当前选中项带 active 与 data-indicator-target', () => {
    const wrapper = mount(FilterTabs, { props: { modelValue: 'all', items, label: '筛选状态' } })
    const buttons = wrapper.findAll('button')
    expect(buttons[0].classes()).toContain('active')
    expect(buttons[0].attributes('data-indicator-target')).toBe('true')
    expect(buttons[1].attributes('data-indicator-target')).toBeUndefined()
  })

  it('点击切换并抛出 update:modelValue', async () => {
    const wrapper = mount(FilterTabs, { props: { modelValue: 'all', items, label: '筛选状态' } })
    await wrapper.findAll('button')[1].trigger('click')
    expect(wrapper.emitted('update:modelValue')[0]).toEqual(['open'])
  })

  it('计数没加载时不画徽标，0 照常显示', () => {
    const wrapper = mount(FilterTabs, { props: {
      modelValue: 'all',
      items: [{ value: 'a', label: '甲' }, { value: 'b', label: '乙', count: 0 }, { value: 'c', label: '丙', count: '' }],
      label: '筛选状态',
    } })
    const counts = wrapper.findAll('.filter-count')
    expect(counts.length).toBe(1)
    expect(counts[0].text()).toBe('0')
  })

  it('指示层是装饰性的，不进无障碍树', () => {
    const wrapper = mount(FilterTabs, { props: { modelValue: 'all', items, label: '筛选状态' } })
    expect(wrapper.find('.filter-tabs-indicator').attributes('aria-hidden')).toBe('true')
  })

  it('测不到位置时保留按钮自身的选中样式（降级路径）', () => {
    const wrapper = mount(FilterTabs, { props: { modelValue: 'all', items, label: '筛选状态' } })
    expect(wrapper.find('.filter-tabs').classes()).not.toContain('has-indicator')
    expect(wrapper.findAll('button')[0].classes()).toContain('active')
  })

  it('同时观察容器与选中按钮：按钮尺寸变了才量得准', async () => {
    await withObservedTargets(async (observed) => {
      const wrapper = mount(FilterTabs, { props: { modelValue: 'all', items, label: '筛选状态' } })
      await flushPromises()
      expect(observed).toContain(wrapper.element)
      expect(observed).toContain(wrapper.findAll('button')[0].element)
    })
  })

  it('切换选中后，新按钮也被观察', async () => {
    await withObservedTargets(async (observed) => {
      const wrapper = mount(FilterTabs, { props: { modelValue: 'all', items, label: '筛选状态' } })
      await flushPromises()
      await wrapper.setProps({ modelValue: 'open' })
      await flushPromises()
      // 指示层要等两轮 nextTick（先等 DOM 挪标记，再开过渡），这里补一轮
      await new Promise(resolve => setTimeout(resolve, 0))
      expect(observed).toContain(wrapper.findAll('button')[1].element)
    })
  })
})
