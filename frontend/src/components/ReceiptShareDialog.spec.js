import { describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { mount } from '@vue/test-utils'
import { nuxtUIStubs } from '../test/nuxtUIStubs'

vi.mock('../services/feedback', () => ({ notify: { success: vi.fn(), warning: vi.fn() } }))
const { default: ReceiptShareDialog } = await import('./ReceiptShareDialog.vue')

const DialogPanelStub = defineComponent({
  name: 'DialogPanel',
  props: { modelValue: Boolean },
  setup(props, { slots }) { return () => (props.modelValue ? h('div', [slots.default?.(), slots.footer?.()]) : null) },
})
const open = (props) => mount(ReceiptShareDialog, {
  props: { modelValue: true, code: 'rcpt-abc', ...props },
  global: { stubs: { ...nuxtUIStubs(), DialogPanel: DialogPanelStub } },
})

describe('ReceiptShareDialog 上的撤销入口', () => {
  it('能撤销时摆一个按钮，点了只发事件：怎么撤由收款弹窗决定', async () => {
    const wrapper = open({ undoable: true })
    await wrapper.get('[data-test="undo-payment"]').trigger('click')
    expect(wrapper.emitted('undo')).toHaveLength(1)
  })

  it('不能撤销但有话要说时只显示那句话，不摆一个点了会被拒的按钮', () => {
    const wrapper = open({ undoHint: '收错了？请让管理员在「账单管理」里登记退款。' })
    expect(wrapper.find('[data-test="undo-payment"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="share-undo"]').text()).toContain('请让管理员')
  })

  it('两样都没有时不占位：其他地方复用这个弹窗时和以前一样', () => {
    expect(open({}).find('[data-test="share-undo"]').exists()).toBe(false)
  })
})
