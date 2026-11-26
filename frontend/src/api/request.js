import axios from 'axios'
import { notify } from '../services/feedback'

/**
 * HTTP 客户端。
 *
 * 它确实该是个深模块——401 静默续期、单飞去重、原请求重放这些复杂度值得藏起来。
 * 但改造前它藏的还有一堆**副作用**：自己弹 toast、自己 `location.href` 硬跳转绕过
 * vue-router、自己读写 localStorage 里的三个登录态 key（stores/user.js 也在写同样三个），
 * 而且靠匹配后端的中文文案 `message.includes('初始密码')` 来触发强制改密弹窗——
 * 改一句提示文案，弹窗就静默失效。这些都不出现在任何形参里，调用点也关不掉。
 *
 * 现在：副作用通过下面三个注册函数交给调用方，登录态由 store 一处持有，
 * 错误分支认后端给的 `error` 机器码而不是中文。
 */

// ---- 可注入的登录态存取（默认落 localStorage，main.js 会换成 pinia 的 user store）----
let tokens = {
  get: () => localStorage.getItem('token'),
  getRefresh: () => localStorage.getItem('refresh_token'),
  save: (accessToken, user, refreshToken) => {
    localStorage.setItem('token', accessToken)
    if (user) localStorage.setItem('user', JSON.stringify(user))
    // refresh 轮换：每次续期后端会发一个新 refresh token，旧的可能已被记录待失效
    if (refreshToken) localStorage.setItem('refresh_token', refreshToken)
  },
  clear: () => {
    localStorage.removeItem('token')
    localStorage.removeItem('refresh_token')
    localStorage.removeItem('user')
  },
}

/** 把登录态的所有权交给 store，request 自己不再碰 localStorage。 */
export const useTokenStore = (store) => {
  tokens = store
}

// Pinia 的 user store 提供 sessionVersion；保留可选接口，方便 request.js 在
// 登录页或单测里使用轻量 token store。没有版本时以 access token 变化作为退化判断。
const sessionVersion = () => {
  if (typeof tokens.getVersion !== 'function') return undefined
  return tokens.getVersion()
}

const sameSession = (expected) => expected === undefined || sessionVersion() === expected

const staleSessionError = () => {
  const error = new Error('stale auth session')
  error.staleSession = true
  return error
}

// ---- 副作用出口：调用方决定登录失效怎么跳、强制改密怎么弹 ----
let onAuthLost = () => {}
let onPasswordGate = () => {}

/** 登录态彻底失效（refresh 也救不回来）时怎么办。默认什么都不做。 */
export const handleAuthLost = (fn) => {
  onAuthLost = fn
}

/** 后端要求先改初始密码时怎么办。 */
export const handlePasswordGate = (fn) => {
  onPasswordGate = fn
}

const request = axios.create({ baseURL: '/api/v1', timeout: 30000 })

/**
 * 请求层是错误提示的唯一出口：弹过提示的错误打上标记，全局 errorHandler 与调用点
 * 据此不再重复弹（否则会出现「中文提示 + Request failed with status code 400」两条）。
 * 未弹提示的请求错误（silent、401 跳登录、强制改密、会话切换）同样由请求层或调用方
 * 负责，全局兜底也不该再把 axios 的英文 message 抛给用户。
 */
const markNotified = (error) => {
  if (error && typeof error === 'object') error.__notified = true
  return error
}
export const handledByRequestLayer = (error) =>
  Boolean(error && (error.__notified || error.staleSession || axios.isAxiosError(error)))

/** 导出等 blob 请求出错时，后端的 JSON 错误体也被包成了 Blob，要先读出来才拿得到中文 message。 */
const readErrorPayload = async (data) => {
  if (typeof Blob === 'undefined' || !(data instanceof Blob)) return data || {}
  try {
    const parsed = JSON.parse(await data.text())
    return parsed && typeof parsed === 'object' ? parsed : {}
  } catch {
    return {}
  }
}

// 改密竞态的宽限窗口：旧令牌 401 之后等多久，给「改密响应落地新令牌对」一个机会
const AUTH_LOSS_GRACE_MS = 300

// access token 只有 12 小时，过期直接踢回登录页等于每天重登一次。
// 这里用 refresh token 静默续期：同一会话的并发请求共用一次刷新；会话切换后
// 使用不同 key，旧会话的请求不会拿到新会话的 refresh Promise。
const refreshing = new Map()
const refreshAccessToken = (expectedVersion, expectedAccessToken) => {
  const refreshToken = tokens.getRefresh()
  if (!refreshToken) return Promise.reject(new Error('no refresh token'))

  // 在没有 getVersion 的兼容 token store 中，refresh 开始前 access token 也必须仍
  // 是触发这次 401 的那枚；否则通常意味着已经退出或切换了账号。
  if (!sameSession(expectedVersion) || (expectedVersion === undefined && tokens.get() !== expectedAccessToken)) {
    return Promise.reject(staleSessionError())
  }

  const key = expectedVersion === undefined
    ? `token:${expectedAccessToken || ''}:${refreshToken}`
    : `session:${String(expectedVersion)}:${refreshToken}`
  const existing = refreshing.get(key)
  if (existing) return existing

  const accessTokenAtStart = tokens.get()
  const refreshPromise = axios
    .post('/api/v1/auth/refresh', { refresh_token: refreshToken }, { timeout: 30000 })
    .then((res) => {
      const body = res.data
      if (!body || body.code !== 0) throw new Error('refresh failed')
      // 续期响应可能在登录/登出/改密之后才回来。旧响应只能被丢弃，不能覆盖新会话。
      if (!sameSession(expectedVersion) || (expectedVersion === undefined && tokens.get() !== accessTokenAtStart)) {
        throw staleSessionError()
      }
      tokens.save(body.data.access_token, body.data.user, body.data.refresh_token)
      return body.data.access_token
    })
  refreshing.set(key, refreshPromise)
  // 不把 finally 返回的 rejected Promise 丢在外面，避免刷新失败时产生 unhandled rejection。
  refreshPromise.then(
    () => { if (refreshing.get(key) === refreshPromise) refreshing.delete(key) },
    () => { if (refreshing.get(key) === refreshPromise) refreshing.delete(key) },
  )
  return refreshPromise
}

request.interceptors.request.use((config) => {
  config.__sessionVersion = sessionVersion()
  const headers = config.headers || {}
  const explicitAuthorization = headers.Authorization ?? headers.authorization ?? headers.get?.('Authorization')
  if (explicitAuthorization) {
    // 登出等请求会显式携带调用方保存的旧 token。必须保留它，不能被拦截器
    // 在异步发送前读到的新账号 token 覆盖；同时记录真正发出的 token。
    config.__usedToken = typeof explicitAuthorization === 'string' && explicitAuthorization.startsWith('Bearer ')
      ? explicitAuthorization.slice(7)
      : explicitAuthorization
    return config
  }
  const token = tokens.get()
  if (token && !config.skipAuth) {
    config.headers = headers
    config.headers.Authorization = `Bearer ${token}`
    // 记下这次请求用的是哪枚令牌：401 时据此判断令牌是否已被别处换新（改密/续期）
    config.__usedToken = token
  }
  return config
})

// 账号被停用/删除时续期也救不回来，别浪费一次往返
const UNRECOVERABLE = new Set(['account_unavailable', 'not_authenticated'])
const isPublicReceiptRequest = (config) => /(?:^|\/)public\/receipts(?:\/|$)/.test(config?.url || '')

request.interceptors.response.use(
  (response) => {
    const body = response.data
    if (body && typeof body === 'object' && 'code' in body) {
      if (body.code === 0) return body.data
      if (!response.config?.silent) {
        notify.error(body.message || '请求失败')
        markNotified(body)
      }
      if (body.message && !body.userMessage) body.userMessage = body.message
      return Promise.reject(body)
    }
    return body
  },
  async (error) => {
    const status = error.response?.status
    const payload = await readErrorPayload(error.response?.data)
    const code = payload.error
    const config = error.config || {}
    // axios 自带的 message 是英文（Request failed with status code 400），只在后端没给中文时兜底
    const message = payload.message || (error.response ? `请求失败（${status}）` : '网络异常，请检查网络后重试')
    // 页面自己的加载失败态（LoadState）要说出真正的原因，而不是一律「检查网络」：
    // 合同被删了、没有权限，点「重新加载」是没用的
    error.userMessage = message
    error.status = status

    // 登出是带着旧 token 的尽力而为请求。它的失败不能清理当前会话，也不能
    // 触发强制改密弹窗；尤其要覆盖「退出后很快登录了另一个账号」的竞态。
    if (config.skipSessionHandling) return Promise.reject(error)

    // 收据链接是免登录的公开页面。即使它返回 401/失效，也不能清掉当前管理端
    // 的登录态，更不能拿管理端 refresh token 去重试。
    if (status === 401 && isPublicReceiptRequest(config)) {
      if (!config.silent) {
        notify.error(message)
        markNotified(error)
      }
      return Promise.reject(error)
    }

    // 请求发出后会话已经切换，旧响应只交还调用方；尤其不能清除新会话。
    if (status === 401 && config.__sessionVersion !== undefined && !sameSession(config.__sessionVersion)) {
      return Promise.reject(error)
    }

    if (status === 401 && !config.__retried && !config.url?.includes('/auth/') && !UNRECOVERABLE.has(code)) {
      config.__retried = true
      // 快路径：请求发出后令牌已被换新（改密/另一处续期刚落地），直接用新令牌重试，
      // 不再拿已经作废的旧 refresh 去撞一次必然失败的续期
      const current = tokens.get()
      if (current && current !== config.__usedToken) {
        config.headers = { ...(config.headers || {}), Authorization: `Bearer ${current}` }
        return request(config)
      }
      try {
        const token = await refreshAccessToken(config.__sessionVersion, config.__usedToken)
        if (config.__sessionVersion !== undefined && !sameSession(config.__sessionVersion)) {
          return Promise.reject(error)
        }
        config.headers = { ...(config.headers || {}), Authorization: `Bearer ${token}` }
        return request(config)
      } catch (refreshError) {
        // 旧会话的 refresh 成功/失败都不能影响当前会话。没有 getVersion 的兼容
        // store 则用 token 变化识别登录/退出；同会话真正过期仍走原有清态流程。
        if (!sameSession(config.__sessionVersion)) return Promise.reject(error)
        const current = tokens.get()
        if (refreshError?.staleSession) {
          if (current && current !== config.__usedToken) {
            config.headers = { ...(config.headers || {}), Authorization: `Bearer ${current}` }
            return request(config)
          }
          return Promise.reject(error)
        }
        if (config.__sessionVersion === undefined && current && current !== config.__usedToken) {
          config.headers = { ...(config.headers || {}), Authorization: `Bearer ${current}` }
          return request(config)
        }
        // 改密竞态：改密会同时作废新旧令牌对，而改密响应（带新令牌对）可能还在路上。
        // 宽限一拍再确认——期间出现了不同的新令牌就放弃登出，让调用方拿着它重试；
        // 真过期则令牌不会变化，照常清态回登录页。
        await new Promise((resolve) => setTimeout(resolve, AUTH_LOSS_GRACE_MS))
        if (!sameSession(config.__sessionVersion)) return Promise.reject(error)
        const revived = tokens.get()
        if (revived && revived !== config.__usedToken) {
          config.headers = { ...(config.headers || {}), Authorization: `Bearer ${revived}` }
          return request(config)
        }
        // clear 与版本核对必须在同一段同步代码内完成，避免把旧 401 的清态
        // 操作落到已经登录的新会话上。
        if (config.__sessionVersion !== undefined && !sameSession(config.__sessionVersion)) {
          return Promise.reject(error)
        }
        tokens.clear()
        onAuthLost()
        return Promise.reject(error)
      }
    }
    if (status === 401) {
      if (config.__sessionVersion !== undefined && !sameSession(config.__sessionVersion)) {
        return Promise.reject(error)
      }
      tokens.clear()
      onAuthLost()
    } else if (status === 403 && code === 'password_change_required') {
      if (config.__sessionVersion !== undefined && !sameSession(config.__sessionVersion)) {
        return Promise.reject(error)
      }
      // 强制改密由布局层的弹窗接管，这里不再重复弹一条红字提示
      onPasswordGate()
    } else if (!config.silent) {
      notify.error(message)
      markNotified(error)
    }
    return Promise.reject(error)
  }
)

/** 受保护文件（合同扫描件）在 <img>/<a> 里带不了请求头：向后端换一张短期签名直链。
 *  以前这里把长效 access token 拼进 ?token=，会落进 nginx 日志与浏览器历史；
 *  现在只暴露一个 10 分钟后过期的 HMAC 签名，泄露面小得多。 */
export const signFileUrl = async (url) => {
  if (!url || !url.startsWith('/api/')) return url
  const data = await request.post('/uploads/sign', { url }, { silent: true })
  return data.url
}

export default request
