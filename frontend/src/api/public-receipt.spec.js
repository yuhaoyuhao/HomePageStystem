import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { getPublicReceipt } from './index'
import request, { useTokenStore } from './request'
import { useUserStore } from '../stores/user'

describe('公开收据请求的认证边界', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('真实 user store 有登录态时，公开收据仍跳过 Authorization，受保护请求继续带 token', async () => {
    const user = useUserStore()
    user.setAuth('access-1', { id: 1, role: 'admin' }, 'refresh-1')
    useTokenStore(user.asTokenStore())

    const seen = []
    const originalAdapter = request.defaults.adapter
    request.defaults.adapter = async (config) => {
      seen.push(config)
      return { data: { code: 0, data: { ok: true } }, status: 200, config, headers: {} }
    }
    try {
      await expect(getPublicReceipt('receipt-1')).resolves.toEqual({ ok: true })
      await expect(request.get('/bills')).resolves.toEqual({ ok: true })
      expect(seen[0].headers.Authorization).toBeUndefined()
      expect(seen[1].headers.Authorization).toBe('Bearer access-1')
    } finally {
      request.defaults.adapter = originalAdapter
    }
  })
})
