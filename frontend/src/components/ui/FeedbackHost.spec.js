import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { expect, it, vi } from 'vitest'
import { notify } from '../../services/feedback'
import { useUserStore } from '../../stores/user'
import FeedbackHost from './FeedbackHost.vue'

const toast = vi.hoisted(() => ({ add: vi.fn(), clear: vi.fn() }))
vi.mock('@nuxt/ui/composables', () => ({ useToast: () => toast }))

it('登出时立即清除仍带撤销操作的通知', () => {
  setActivePinia(createPinia())
  const wrapper = mount(FeedbackHost, { global: { stubs: { DialogPanel: true } } })
  try {
    const undo = vi.fn()
    notify.success('已更新', { undo })
    const action = toast.add.mock.lastCall[0].actions[0]
    useUserStore().clearLocal()
    expect(toast.clear).toHaveBeenCalledOnce()
    action.onClick()
    expect(undo).not.toHaveBeenCalled()
  } finally {
    wrapper.unmount()
  }
})
