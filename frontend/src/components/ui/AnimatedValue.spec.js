import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import AnimatedValue from './AnimatedValue.vue'

/** 显式声明系统是否要求减少动效，每个用例自说自话 */
const setMotion = (reduced) => {
  vi.spyOn(window, 'matchMedia').mockImplementation(query => ({
    matches: reduced && /prefers-reduced-motion:\s*reduce/.test(query),
    media: query, addEventListener() {}, removeEventListener() {},
  }))
}

describe('AnimatedValue', () => {
  it('首次渲染直接是终值，不从 0 滚上来', () => {
    setMotion(false)
    const wrapper = mount(AnimatedValue, { props: { value: 900 } })
    expect(wrapper.text()).toBe('¥900.00')
  })

  it('缺失值显示占位符而不是 0', () => {
    setMotion(false)
    expect(mount(AnimatedValue, { props: { value: null } }).text()).toBe('—')
    expect(mount(AnimatedValue, { props: { value: undefined } }).text()).toBe('—')
  })

  it('格式由 format 决定，且与 utils/format.js 一致', () => {
    setMotion(false)
    expect(mount(AnimatedValue, { props: { value: 99.985, format: 'rate' } }).text()).toBe('99.98%')
    expect(mount(AnimatedValue, { props: { value: 87, format: 'percent' } }).text()).toBe('87.0%')
    expect(mount(AnimatedValue, { props: { value: -642.86, format: 'money' } }).text()).toBe('−¥642.86')
  })

  it('值变化时平滑过渡，最终落在新值上', async () => {
    setMotion(false)
    const wrapper = mount(AnimatedValue, { props: { value: 100 } })
    await wrapper.setProps({ value: 200 })
    // 动画刚起步，还显示旧值
    expect(wrapper.text()).toBe('¥100.00')
    await new Promise(resolve => setTimeout(resolve, 400))
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toBe('¥200.00')
  })

  it('系统要求减少动效时直接跳到终值', async () => {
    setMotion(true)
    const wrapper = mount(AnimatedValue, { props: { value: 100 } })
    await wrapper.setProps({ value: 200 })
    expect(wrapper.text()).toBe('¥200.00')
  })

  it('数值从有到无时立刻回到占位符', async () => {
    setMotion(false)
    const wrapper = mount(AnimatedValue, { props: { value: 100 } })
    await wrapper.setProps({ value: null })
    expect(wrapper.text()).toBe('—')
  })
})
