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
  save: (accessToken, user) => {
    localStorage.setItem('token', accessToken)
    if (user) localStorage.setItem('user', JSON.stringify(user))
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
      tokens.save(body.data.access_token, body.data.user)
      return body.data.access_token
    })
    .finally(() => {
      refreshing = null
    })
  return refreshing
}

request.interceptors.request.use((config) => {
  const token = tokens.get()
  if (token) config.headers.Authorization = `Bearer ${token}`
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
      try {
        const token = await refreshAccessToken()
        config.headers = { ...(config.headers || {}), Authorization: `Bearer ${token}` }
        return request(config)
      } catch {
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

/** 受保护的上传文件在 <img>/<a> 里没法带请求头，用 token 查询参数访问。 */
export const fileUrl = (url) => {
  if (!url) return ''
  if (!url.startsWith('/api/')) return url
  const token = tokens.get()
  return token ? `${url}${url.includes('?') ? '&' : '?'}token=${encodeURIComponent(token)}` : url
}

export default request
