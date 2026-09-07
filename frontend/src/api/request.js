import axios from 'axios'
import { ElMessage } from 'element-plus'

const request = axios.create({ baseURL: '/api/v1', timeout: 30000 })

const clearAuth = () => {
  localStorage.removeItem('token')
  localStorage.removeItem('refresh_token')
  localStorage.removeItem('user')
}

const toLogin = () => {
  clearAuth()
  if (!location.pathname.startsWith('/login')) location.href = '/login'
}

// access token 只有 12 小时，过期直接踢回登录页等于每天重登一次。
// 这里用 refresh token 静默续期：并发请求共用同一次刷新，避免刷新风暴。
let refreshing = null
const refreshAccessToken = () => {
  if (refreshing) return refreshing
  const refreshToken = localStorage.getItem('refresh_token')
  if (!refreshToken) return Promise.reject(new Error('no refresh token'))
  refreshing = axios
    .post('/api/v1/auth/refresh', { refresh_token: refreshToken })
    .then((res) => {
      const body = res.data
      if (!body || body.code !== 0) throw new Error('refresh failed')
      localStorage.setItem('token', body.data.access_token)
      if (body.data.user) localStorage.setItem('user', JSON.stringify(body.data.user))
      return body.data.access_token
    })
    .finally(() => {
      refreshing = null
    })
  return refreshing
}

request.interceptors.request.use((config) => {
  const token = localStorage.getItem('token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

request.interceptors.response.use(
  (response) => {
    const body = response.data
    if (body && typeof body === 'object' && 'code' in body) {
      if (body.code === 0) return body.data
      ElMessage.error(body.message || '请求失败')
      return Promise.reject(body)
    }
    return body
  },
  async (error) => {
    const status = error.response?.status
    const config = error.config || {}
    const message = error.response?.data?.message || error.message || '网络异常'

    if (status === 401 && !config.__retried && !config.url?.includes('/auth/')) {
      config.__retried = true
      try {
        const token = await refreshAccessToken()
        config.headers = { ...(config.headers || {}), Authorization: `Bearer ${token}` }
        return request(config)
      } catch {
        toLogin()
        return Promise.reject(error)
      }
    }
    if (status === 401) {
      toLogin()
    } else if (status === 403 && error.response?.data?.message?.includes('初始密码')) {
      // 强制改密由 MainLayout 的弹窗接管，这里不重复弹提示
      window.dispatchEvent(new CustomEvent('app:force-password'))
    } else {
      ElMessage.error(message)
    }
    return Promise.reject(error)
  }
)

/** 受保护的上传文件在 <img>/<a> 里没法带请求头，用 token 查询参数访问。 */
export const fileUrl = (url) => {
  if (!url) return ''
  if (!url.startsWith('/api/')) return url
  const token = localStorage.getItem('token')
  return token ? `${url}${url.includes('?') ? '&' : '?'}token=${encodeURIComponent(token)}` : url
}

export default request
