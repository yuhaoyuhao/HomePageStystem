import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const logoutApi = vi.fn(() => Promise.resolve())
vi.mock('../api', () => ({ logout: logoutApi }))

const { hasStoredAccessToken, useUserStore } = await import('./user')

describe('useUserStore 会话版本', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('登录和改密 setAuth 推进版本，静默 refresh 保存不推进', () => {
    const store = useUserStore()
    expect(store.sessionVersion).toBe(0)

    store.setAuth('access-1', { id: 1 }, 'refresh-1')
    expect(store.sessionVersion).toBe(1)
    const tokenStore = store.asTokenStore()
    tokenStore.save('access-2', { id: 1 }, 'refresh-2')
    expect(store.sessionVersion).toBe(1)

    store.setAuth('access-3', { id: 1 }, 'refresh-3')
    expect(store.sessionVersion).toBe(2)
    expect(tokenStore.getVersion()).toBe(2)
  })

  it('clearLocal 推进版本，使旧请求可被识别为过期会话', () => {
    const store = useUserStore()
    store.setAuth('access-1', { id: 1 }, 'refresh-1')
    const tokenStore = store.asTokenStore()
    store.clearLocal()
    expect(tokenStore.getVersion()).toBe(2)
    expect(tokenStore.get()).toBeNull()
  })

  it('请求适配器以内存 access token 为准，避免旧存储值覆盖当前会话', () => {
    const store = useUserStore()
    store.setAuth('access-1', { id: 1 }, 'refresh-1')
    const tokenStore = store.asTokenStore()
    localStorage.setItem('token', 'stale-access')

    expect(tokenStore.get()).toBe('access-1')
  })

  it('内存 access token 为空时读取存储值，保留多标签页可观察性', () => {
    const store = useUserStore()
    const tokenStore = store.asTokenStore()
    localStorage.setItem('token', 'other-tab-access')

    expect(tokenStore.get()).toBe('other-tab-access')
  })

  it('存储不可用时收据页判断安全降级为未登录', () => {
    const getItem = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('storage unavailable') })
    try {
      expect(hasStoredAccessToken()).toBe(false)
    } finally {
      getItem.mockRestore()
    }
  })
})
