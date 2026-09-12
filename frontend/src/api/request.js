import axios from 'axios'
import { ElMessage } from 'element-plus'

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

// 改密竞态的宽限窗口：旧令牌 401 之后等多久，给「改密响应落地新令牌对」一个机会
const AUTH_LOSS_GRACE_MS = 300

// access token 只有 12 小时，过期直接踢回登录页等于每天重登一次。
// 这里用 refresh token 静默续期：并发请求共用同一次刷新，避免刷新风暴。
let refreshing = null
const refreshAccessToken = () => {
  if (refreshing) return refreshing
  const refreshToken = tokens.getRefresh()
  if (!refreshToken) return Promise.reject(new Error('no refresh token'))
  refreshing = axios
    .post('/api/v1/auth/refresh', { refresh_token: refreshToken })
    .then((res) => {
      const body = res.data
      if (!body || body.code !== 0) throw new Error('refresh failed')
      tokens.save(body.data.access_token, body.data.user, body.data.refresh_token)
      return body.data.access_token
    })
    .finally(() => {
      refreshing = null
    })
  return refreshing
}

request.interceptors.request.use((config) => {
  const token = tokens.get()
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
    // 记下这次请求用的是哪枚令牌：401 时据此判断令牌是否已被别处换新（改密/续期）
    config.__usedToken = token
  }
  return config
})

// 账号被停用/删除时续期也救不回来，别浪费一次往返
const UNRECOVERABLE = new Set(['account_unavailable', 'not_authenticated'])

request.interceptors.response.use(
  (response) => {
    const body = response.data
    if (body && typeof body === 'object' && 'code' in body) {
      if (body.code === 0) return body.data
      if (!response.config?.silent) ElMessage.error(body.message || '请求失败')
      return Promise.reject(body)
    }
    return body
  },
  async (error) => {
    const status = error.response?.status
    const payload = error.response?.data || {}
    const code = payload.error
    const config = error.config || {}
    const message = payload.message || error.message || '网络异常'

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
        const token = await refreshAccessToken()
        config.headers = { ...(config.headers || {}), Authorization: `Bearer ${token}` }
        return request(config)
      } catch {
        // 改密竞态：改密会同时作废新旧令牌对，而改密响应（带新令牌对）可能还在路上。
        // 宽限一拍再确认——期间出现了不同的新令牌就放弃登出，让调用方拿着它重试；
        // 真过期则令牌不会变化，照常清态回登录页。
        await new Promise((resolve) => setTimeout(resolve, AUTH_LOSS_GRACE_MS))
        const revived = tokens.get()
        if (revived && revived !== config.__usedToken) {
          config.headers = { ...(config.headers || {}), Authorization: `Bearer ${revived}` }
          return request(config)
        }
        tokens.clear()
        onAuthLost()
        return Promise.reject(error)
      }
    }
    if (status === 401) {
      tokens.clear()
      onAuthLost()
    } else if (status === 403 && code === 'password_change_required') {
      // 强制改密由布局层的弹窗接管，这里不再重复弹一条红字提示
      onPasswordGate()
    } else if (!config.silent) {
      ElMessage.error(message)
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
