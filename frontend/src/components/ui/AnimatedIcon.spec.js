import { describe, it, expect } from 'vitest'
import { defineComponent, h } from 'vue'
import { mount } from '@vue/test-utils'
import AnimatedIcon from './AnimatedIcon.vue'

// 测试替身里的 UIcon 不带真实图标数据，这里换一个会渲染出 <path> 的替身
const iconStub = defineComponent({
  name: 'Icon',
  props: { name: { type: String, default: '' }, mode: { type: String, default: null } },
  setup: () => () => h('svg', [h('path', { d: 'M1 1 L2 2' })]),
})

const mountIcon = (stubs = { Icon: iconStub }) => mount(AnimatedIcon, {
  props: { name: 'i-lucide-check' },
  global: { stubs },
})

describe('AnimatedIcon', () => {
  it('必须用 SVG 模式：CSS mask 模式只画一个背景，没有路径可描', () => {
    // 真实渲染（不带替身）：svg 模式会渲染出 <svg>，css 模式是 <span class="iconify">
    const wrapper = mount(AnimatedIcon, { props: { name: 'i-lucide-check' } })
    expect(wrapper.find('svg').exists()).toBe(true)
  })

  it('把路径长度归一化成 1，所有图标共用同一组描边参数', () => {
    const wrapper = mountIcon()
    expect(wrapper.get('path').element.getAttribute('pathLength')).toBe('1')
  })

  it('图标晚于组件挂载到达时也能补上归一化', async () => {
    const emptyStub = defineComponent({
      name: 'Icon',
      props: { name: { type: String, default: '' }, mode: { type: String, default: null } },
      setup: () => () => h('svg'),
    })
    const wrapper = mountIcon({ Icon: emptyStub })
    expect(wrapper.find('path').exists()).toBe(false)
    // 模拟图标数据到位后 path 被插进来
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path')
    path.setAttribute('d', 'M1 1')
    wrapper.get('svg').element.appendChild(path)
    await new Promise(resolve => setTimeout(resolve, 0))
    expect(wrapper.get('path').element.getAttribute('pathLength')).toBe('1')
  })
})
