import { describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'

// 真的 Modal 靠 reka-ui 的焦点与遮罩，这里只要一个能发出「请求关闭」的替身
const overlay = (name) => defineComponent({
  name, props: { open: Boolean }, emits: ['update:open'],
  setup: (props, { slots }) => () => (props.open ? h('section', { role: 'dialog' }, slots.body?.()) : null),
})
vi.mock('@nuxt/ui/components/Modal.vue', () => ({ default: overlay('UModal') }))
vi.mock('@nuxt/ui/components/Slideover.vue', () => ({ default: overlay('USlideover') }))
const feedback = vi.hoisted(() => ({ confirmAction: vi.fn() }))
vi.mock('../../services/feedback', () => feedback)

const { default: DialogPanel } = await import('./DialogPanel.vue')
const requestClose = async (wrapper) => {
  wrapper.findComponent({ name: 'UModal' }).vm.$emit('update:open', false)
  await flushPromises()
}

describe('DialogPanel 关闭前的确认', () => {
  it('表单没改过：点遮罩 / Esc 直接关，不多问', async () => {
    const wrapper = mount(DialogPanel, { props: { modelValue: true, title: '新增租客' } })
    await requestClose(wrapper)
    expect(feedback.confirmAction).not.toHaveBeenCalled()
    expect(wrapper.emitted('update:modelValue')).toEqual([[false]])
  })

  it('改过没保存：先问一句，选「继续填写」就不关', async () => {
    feedback.confirmAction.mockResolvedValueOnce(false)
    const wrapper = mount(DialogPanel, { props: { modelValue: true, title: '新增租客', dirty: true } })
    await requestClose(wrapper)
    expect(feedback.confirmAction).toHaveBeenCalledWith('填写的内容还没保存，关掉就没了。', expect.objectContaining({ confirmLabel: '不保存，关掉', cancelLabel: '继续填写' }))
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()

    feedback.confirmAction.mockResolvedValueOnce(true)
    await requestClose(wrapper)
    expect(wrapper.emitted('update:modelValue')).toEqual([[false]])
  })

  it('提交中（busy）不响应关闭', async () => {
    const wrapper = mount(DialogPanel, { props: { modelValue: true, title: '登记收款', busy: true, dirty: true } })
    await requestClose(wrapper)
    expect(feedback.confirmAction).not.toHaveBeenCalled()
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  })
})
