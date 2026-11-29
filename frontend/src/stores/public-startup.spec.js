import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useAppStore } from './app'
import { useUserStore } from './user'

describe('公开收据启动边界', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('localStorage 完全不可用时 user 与 app store 仍能初始化内存默认值', () => {
    const getItem = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('storage unavailable') })
    try {
      const user = useUserStore()
      const app = useAppStore()
      expect(user.token).toBe('')
      expect(user.user).toBeNull()
      expect(app.font).toBe('lg')
      expect(app.simpleHome).toBe(false)
      expect(app.sidebarCollapsed).toBe(false)
    } finally {
      getItem.mockRestore()
    }
  })

  it('localStorage 访问器本身抛错时公开入口仍能启动', () => {
    const storage = vi.spyOn(window, 'localStorage', 'get').mockImplementation(() => { throw new Error('storage blocked') })
    try {
      expect(() => useUserStore()).not.toThrow()
      expect(() => useAppStore()).not.toThrow()
    } finally {
      storage.mockRestore()
    }
  })
})
