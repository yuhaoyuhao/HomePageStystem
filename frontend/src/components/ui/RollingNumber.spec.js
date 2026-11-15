import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import RollingNumber from './RollingNumber.vue'

describe('RollingNumber 逐位滚动的数字', () => {
  it('文字与直接输出完全一样：竖排的 0–9 是伪元素，不能混进文字里', () => {
    const wrapper = mount(RollingNumber, { props: { text: '¥32,200.00' } })
    expect(wrapper.text()).toBe('¥32,200.00')
    // 只有数字进格子；¥ , . 是普通文字
    const digits = wrapper.findAll('.rolling-digit')
    expect(digits.map((d) => d.text()).join('')).toBe('3220000')
    expect(digits.map((d) => d.element.style.getPropertyValue('--d'))).toEqual(['3', '2', '2', '0', '0', '0', '0'])
  })

  it('金额多出一位时，原有的每一位还是同一个节点：换了节点就滚不起来', async () => {
    const wrapper = mount(RollingNumber, { props: { text: '¥9,800.00' } })
    const before = wrapper.findAll('.rolling-digit').map((d) => d.element)
    await wrapper.setProps({ text: '¥10,200.00' })
    expect(wrapper.text()).toBe('¥10,200.00')
    const after = wrapper.findAll('.rolling-digit').map((d) => d.element)
    // 右起对齐：原来的 6 位数字是新值的后 6 位，同一批节点
    expect(before).toHaveLength(6)
    expect(after).toHaveLength(7)
    after.slice(-6).forEach((el, index) => expect(el).toBe(before[index]))
    expect(after.map((el) => el.style.getPropertyValue('--d')).join('')).toBe('1020000')
  })

  it('错峰序号从个位起算：个位先动，高位后动', () => {
    const wrapper = mount(RollingNumber, { props: { text: '70.19%' } })
    const order = wrapper.findAll('.rolling-digit').map((d) => d.element.style.getPropertyValue('--i'))
    expect(order).toEqual(['5', '4', '2', '1'])
  })

  it('不是数字的内容原样输出', () => {
    expect(mount(RollingNumber, { props: { text: '—' } }).text()).toBe('—')
    expect(mount(RollingNumber, { props: { text: '<0.01%' } }).text()).toBe('<0.01%')
    expect(mount(RollingNumber, { props: { text: 7 } }).text()).toBe('7')
  })
})
