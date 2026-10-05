import { beforeEach, describe, expect, it, vi } from 'vitest'

// Element Plus 的 toast 在测试环境没有必要真的渲染
const messages = []
vi.mock('../services/feedback', () => ({
  notify: { error: (msg) => messages.push(msg) },
}))

const { default: request, useTokenStore, handleAuthLost, handlePasswordGate, signFileUrl, handledByRequestLayer } = await import('./request')

/** 直接拿到 axios 拦截器里的那两个回调，绕开真实网络。 */
const responseHandlers = request.interceptors.response.handlers[0]
const requestHandler = request.interceptors.request.handlers[0]

const httpError = (status, data, config = {}) => ({
  response: { status, data },
  // __usedToken 模拟请求拦截器记下的「发出时用的令牌」；401 分支据此判断令牌是否已被换新
  config: { url: '/bills', headers: {}, __usedToken: 'access-1', ...config },
  message: 'Request failed',
})

let tokens
beforeEach(() => {
  messages.length = 0
  tokens = {
    access: 'access-1',
    refresh: 'refresh-1',
    saved: [],
    cleared: 0,
  }
  useTokenStore({
    get: () => tokens.access,
    getRefresh: () => tokens.refresh,
    save: (t, u, r) => {
      tokens.access = t
      tokens.saved.push([t, u, r])
      // refresh 轮换：续期响应会带新 refresh token，存取器要落第三参
      if (r) tokens.refresh = r
    },
    clear: () => {
      tokens.access = null
      tokens.cleared += 1
    },
  })
  handleAuthLost(() => {})
  handlePasswordGate(() => {})
})

describe('响应拆包', () => {
  it('code=0 时直接给 data', () => {
    expect(responseHandlers.fulfilled({ data: { code: 0, data: { id: 1 } } })).toEqual({ id: 1 })
  })

  it('业务错误弹提示并 reject', async () => {
    await expect(
      responseHandlers.fulfilled({ data: { code: 400, message: '金额必须大于 0' }, config: {} })
    ).rejects.toMatchObject({ code: 400 })
    expect(messages).toEqual(['金额必须大于 0'])
  })

  it('silent 时调用方自己接管错误', async () => {
    await expect(
      responseHandlers.fulfilled({ data: { code: 400, message: '不弹' }, config: { silent: true } })
    ).rejects.toBeTruthy()
    expect(messages).toEqual([])
  })
})

describe('错误只提示一次', () => {
  it('弹过提示的业务错误与 HTTP 错误都打上标记，全局兜底据此不再重复提示', async () => {
    const body = await responseHandlers.fulfilled({ data: { code: 400, message: '金额必须大于 0' }, config: {} }).catch((e) => e)
    expect(handledByRequestLayer(body)).toBe(true)
    const error = await responseHandlers.rejected(httpError(400, { message: '房间已出租' })).catch((e) => e)
    expect(error.__notified).toBe(true)
    expect(handledByRequestLayer(error)).toBe(true)
    expect(messages).toEqual(['金额必须大于 0', '房间已出租'])
  })

  it('axios 错误即使静默也算请求层负责；普通运行时错误不算', () => {
    expect(handledByRequestLayer({ isAxiosError: true, message: 'Request failed with status code 400' })).toBe(true)
    expect(handledByRequestLayer(new TypeError('x is undefined'))).toBe(false)
    expect(handledByRequestLayer(null)).toBe(false)
  })

  it('后端没给中文 message 时不把 axios 英文原文抛给用户', async () => {
    await responseHandlers.rejected(httpError(500, {})).catch(() => {})
    await responseHandlers.rejected({ config: { url: '/bills', headers: {} }, message: 'Network Error' }).catch(() => {})
    expect(messages).toEqual(['请求失败（500）', '网络异常，请检查网络后重试'])
  })

  it('blob 导出出错时读出后端 JSON 的中文 message', async () => {
    const blob = new Blob([JSON.stringify({ code: 400, error: 'bad_period', message: '账期格式应为 YYYY-MM' })], { type: 'application/json' })
    await expect(responseHandlers.rejected(httpError(400, blob, { responseType: 'blob' }))).rejects.toBeTruthy()
    expect(messages).toEqual(['账期格式应为 YYYY-MM'])
  })

  it('blob 内容不是 JSON 时回落到中文兜底', async () => {
    const blob = new Blob(['<html>bad gateway</html>'], { type: 'text/html' })
    await responseHandlers.rejected(httpError(502, blob, { responseType: 'blob' })).catch(() => {})
    expect(messages).toEqual(['请求失败（502）'])
  })
})

describe('请求头', () => {
  it('带上 store 里的 token', () => {
    const config = requestHandler.fulfilled({ headers: {} })
    expect(config.headers.Authorization).toBe('Bearer access-1')
  })

  it('没登录时不带 Authorization', () => {
    tokens.access = null
    expect(requestHandler.fulfilled({ headers: {} }).headers.Authorization).toBeUndefined()
  })

  it('显式 Authorization 优先，记录实际使用的旧 token', () => {
    tokens.access = 'access-new'
    const config = requestHandler.fulfilled({
      headers: { Authorization: 'Bearer access-old' },
      skipSessionHandling: true,
    })
    expect(config.headers.Authorization).toBe('Bearer access-old')
    expect(config.__usedToken).toBe('access-old')
  })

  it('skipAuth 公开请求不注入管理端 Authorization', () => {
    const config = requestHandler.fulfilled({ headers: {}, skipAuth: true })
    expect(config.headers.Authorization).toBeUndefined()
    expect(config.__usedToken).toBeUndefined()
  })
})

describe('403 强制改密', () => {
  it('认后端的机器码，不认中文文案', async () => {
    // 改造前这里是 message.includes('初始密码')，改一句后端文案弹窗就静默失效
    const gate = vi.fn()
    handlePasswordGate(gate)
    await expect(
      responseHandlers.rejected(
        httpError(403, { error: 'password_change_required', message: '随便换一句提示' })
      )
    ).rejects.toBeTruthy()
    expect(gate).toHaveBeenCalledOnce()
    expect(messages).toEqual([], '强制改密由弹窗接管，不再重复弹红字')
  })

  it('普通 403 照常提示，不误触发弹窗', async () => {
    const gate = vi.fn()
    handlePasswordGate(gate)
    await expect(
      responseHandlers.rejected(httpError(403, { message: '需要管理员权限' }))
    ).rejects.toBeTruthy()
    expect(gate).not.toHaveBeenCalled()
    expect(messages).toEqual(['需要管理员权限'])
  })
})

describe('401 处理', () => {
  it('账号停用时不浪费一次续期，直接失效', async () => {
    const lost = vi.fn()
    handleAuthLost(lost)
    await expect(
      responseHandlers.rejected(httpError(401, { error: 'account_unavailable', message: '账号不可用' }))
    ).rejects.toBeTruthy()
    expect(tokens.cleared).toBe(1)
    expect(lost).toHaveBeenCalledOnce()
  })

  it('没有 refresh token 时清登录态并跳转', async () => {
    tokens.refresh = null
    const lost = vi.fn()
    handleAuthLost(lost)
    await expect(
      responseHandlers.rejected(httpError(401, { error: 'token_expired', message: '登录已过期' }))
    ).rejects.toBeTruthy()
    expect(tokens.cleared).toBe(1)
    expect(lost).toHaveBeenCalledOnce()
  })

  it('auth 接口自己的 401 不触发续期', async () => {
    const lost = vi.fn()
    handleAuthLost(lost)
    await expect(
      responseHandlers.rejected(httpError(401, { message: '刷新令牌无效' }, { url: '/auth/refresh' }))
    ).rejects.toBeTruthy()
    expect(lost).toHaveBeenCalledOnce()
  })

  it('重试过的请求不会再重试（防死循环）', async () => {
    const lost = vi.fn()
    handleAuthLost(lost)
    await expect(
      responseHandlers.rejected(httpError(401, { error: 'token_expired' }, { __retried: true }))
    ).rejects.toBeTruthy()
    expect(lost).toHaveBeenCalledOnce()
  })

  it('令牌已被换新时直接用新令牌重试，不拿旧 refresh 去撞必然失败的续期', async () => {
    // 模拟改密刚落地：store 里的令牌已不是请求发出时的那枚
    const retried = []
    request.defaults.adapter = async (config) => {
      retried.push(config.url)
      return { data: { code: 0, data: 'ok' }, status: 200, config }
    }
    try {
      tokens.access = 'token-new'
      const out = await responseHandlers.rejected(
        httpError(401, { error: 'token_expired' }, { __usedToken: 'token-old' })
      )
      expect(out).toBe('ok')
      expect(retried).toEqual(['/bills'])
    } finally {
      delete request.defaults.adapter
    }
  })

  it('续期失败后宽限期内出现新令牌，放弃登出并用新令牌重试', async () => {
    const lost = vi.fn()
    handleAuthLost(lost)
    const retried = []
    request.defaults.adapter = async (config) => {
      retried.push(config.url)
      return { data: { code: 0, data: 'ok' }, status: 200, config }
    }
    try {
      // refresh token 已随改密作废；宽限窗口内 setAuth 落地了新 access
      tokens.refresh = null
      tokens.access = 'token-new'
      const out = await responseHandlers.rejected(
        httpError(401, { error: 'token_expired' }, { __usedToken: 'token-old' })
      )
      expect(out).toBe('ok')
      expect(retried).toEqual(['/bills'])
      expect(lost).not.toHaveBeenCalled()
      expect(tokens.cleared).toBe(0)
    } finally {
      delete request.defaults.adapter
    }
  })

  it('续期失败且没有新令牌时照常登出（宽限只是多等一拍）', async () => {
    const lost = vi.fn()
    handleAuthLost(lost)
    tokens.refresh = null
    await expect(
      responseHandlers.rejected(httpError(401, { error: 'token_expired', message: '登录已过期' }))
    ).rejects.toBeTruthy()
    expect(tokens.cleared).toBe(1)
    expect(lost).toHaveBeenCalledOnce()
  })

  it('续期成功后轮换保存新 refresh token 并重放原请求', async () => {
    const axios = (await import('axios')).default
    const post = vi.spyOn(axios, 'post').mockResolvedValue({
      data: { code: 0, data: { access_token: 'access-2', refresh_token: 'refresh-2', user: { id: 1 } } },
    })
    const retried = []
    request.defaults.adapter = async (config) => {
      retried.push(config.url)
      return { data: { code: 0, data: 'ok' }, status: 200, config }
    }
    try {
      const out = await responseHandlers.rejected(httpError(401, { error: 'token_expired' }))
      expect(out).toBe('ok')
      expect(post).toHaveBeenCalledWith(
        '/api/v1/auth/refresh',
        { refresh_token: 'refresh-1' },
        { timeout: 30000 },
      )
      expect(tokens.refresh).toBe('refresh-2')
      expect(tokens.saved.at(-1)).toEqual(['access-2', { id: 1 }, 'refresh-2'])
      expect(retried).toEqual(['/bills'])
    } finally {
      post.mockRestore()
      delete request.defaults.adapter
    }
  })

  it('旧会话的续期成功响应不会覆盖新登录态', async () => {
    const lost = vi.fn()
    handleAuthLost(lost)
    tokens.version = 1
    tokens.getVersion = () => tokens.version
    const deferred = {}
    deferred.promise = new Promise((resolve, reject) => {
      deferred.resolve = resolve
      deferred.reject = reject
    })
    const axios = (await import('axios')).default
    const post = vi.spyOn(axios, 'post').mockReturnValue(deferred.promise)
    const pending = responseHandlers.rejected(
      httpError(401, { error: 'token_expired' }, { __sessionVersion: 1 })
    )
    await Promise.resolve()

    // 旧 refresh 尚未回来时，用户已经重新登录。
    tokens.version = 2
    tokens.access = 'access-new'
    tokens.refresh = 'refresh-new'
    deferred.resolve({
      data: { code: 0, data: { access_token: 'access-old', refresh_token: 'refresh-old', user: { id: 1 } } },
    })

    await expect(pending).rejects.toBeTruthy()
    expect(tokens.access).toBe('access-new')
    expect(tokens.refresh).toBe('refresh-new')
    expect(tokens.saved).toEqual([])
    expect(tokens.cleared).toBe(0)
    expect(lost).not.toHaveBeenCalled()
    post.mockRestore()
  })

  it('旧会话的续期失败不会清掉新会话', async () => {
    const lost = vi.fn()
    handleAuthLost(lost)
    tokens.version = 1
    tokens.getVersion = () => tokens.version
    const deferred = {}
    deferred.promise = new Promise((resolve, reject) => {
      deferred.resolve = resolve
      deferred.reject = reject
    })
    const axios = (await import('axios')).default
    const post = vi.spyOn(axios, 'post').mockReturnValue(deferred.promise)
    const pending = responseHandlers.rejected(
      httpError(401, { error: 'token_expired' }, { __sessionVersion: 1 })
    )
    await Promise.resolve()

    tokens.version = 2
    tokens.access = 'access-new'
    tokens.refresh = 'refresh-new'
    // 用无效的业务响应制造失败，避免把尚未接管的原始 Promise rejection 留在测试运行器里。
    deferred.resolve({ data: { code: 500, message: 'refresh failed' } })

    await expect(pending).rejects.toBeTruthy()
    expect(tokens.access).toBe('access-new')
    expect(tokens.cleared).toBe(0)
    expect(lost).not.toHaveBeenCalled()
    post.mockRestore()
  })

  it('公开收据 401 不清理管理端登录态', async () => {
    const lost = vi.fn()
    handleAuthLost(lost)
    await expect(
      responseHandlers.rejected({
        response: { status: 401, data: { error: 'receipt_not_found', message: '收据不存在' } },
        config: { url: '/public/receipts/abc', headers: {} },
        message: 'Request failed',
      })
    ).rejects.toBeTruthy()
    expect(tokens.cleared).toBe(0)
    expect(lost).not.toHaveBeenCalled()
    expect(messages).toEqual(['收据不存在'])
  })

  it('旧 token 的登出 401 不清理新会话', async () => {
    const lost = vi.fn()
    handleAuthLost(lost)
    await expect(
      responseHandlers.rejected({
        response: { status: 401, data: { error: 'token_expired', message: '旧 token 已失效' } },
        config: {
          url: '/auth/logout',
          headers: { Authorization: 'Bearer access-old' },
          skipSessionHandling: true,
        },
        message: 'Request failed',
      })
    ).rejects.toBeTruthy()
    expect(tokens.cleared).toBe(0)
    expect(lost).not.toHaveBeenCalled()
  })

  it('旧会话的强制改密 403 不打开新用户的改密弹窗', async () => {
    const gate = vi.fn()
    handlePasswordGate(gate)
    tokens.version = 2
    tokens.getVersion = () => tokens.version
    await expect(
      responseHandlers.rejected({
        response: { status: 403, data: { error: 'password_change_required', message: '需要改密' } },
        config: { url: '/bills', headers: {}, __sessionVersion: 1 },
        message: 'Request failed',
      })
    ).rejects.toBeTruthy()
    expect(gate).not.toHaveBeenCalled()
  })
})

describe('signFileUrl', () => {
  it('向后端换短期签名直链', async () => {
    const post = vi.spyOn(request, 'post').mockResolvedValue({ url: '/api/v1/uploads/202609/abc.png?exp=123&sig=abc' })
    const out = await signFileUrl('/api/v1/uploads/202609/abc.png')
    expect(post).toHaveBeenCalledWith('/uploads/sign', { url: '/api/v1/uploads/202609/abc.png' }, { silent: true })
    expect(out).toBe('/api/v1/uploads/202609/abc.png?exp=123&sig=abc')
    post.mockRestore()
  })

  it('签名失败时向外抛错，由调用方（LeaseDetail 的 allSettled）兜底禁用链接', async () => {
    const post = vi.spyOn(request, 'post').mockRejectedValue(new Error('boom'))
    await expect(signFileUrl('/api/v1/uploads/a.png')).rejects.toThrow('boom')
    post.mockRestore()
  })

  it('外部链接与空值原样返回，不发起请求', async () => {
    const post = vi.spyOn(request, 'post')
    expect(await signFileUrl('')).toBe('')
    expect(await signFileUrl('https://example.com/a.png')).toBe('https://example.com/a.png')
    expect(post).not.toHaveBeenCalled()
    post.mockRestore()
  })
})
