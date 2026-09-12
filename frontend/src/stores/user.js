import { defineStore } from 'pinia'
import { logout as logoutApi } from '../api'

const KEYS = { access: 'token', refresh: 'refresh_token', user: 'user' }

/**
 * 登录态的唯一所有者。
 *
 * 改造前 request.js 也对同样这三个 localStorage key 有完整读写权，两个 module
 * 无协调地写同一份状态。现在 request 通过 useTokenStore 拿到下面的存取器，自己不碰。
 */
export const useUserStore = defineStore('user', {
  state: () => ({
    token: localStorage.getItem(KEYS.access) || '',
    user: JSON.parse(localStorage.getItem(KEYS.user) || 'null'),
  }),
  getters: {
    isLoggedIn: (s) => !!s.token,
    isAdmin: (s) => s.user?.role === 'admin',
    // 初始密码/管理员重置后的密码必须先改掉，后端也会拦截其它接口
    mustChangePassword: (s) => !!s.user?.must_change_password,
  },
  actions: {
    setAuth(token, user, refreshToken) {
      this.token = token
      this.user = user
      localStorage.setItem(KEYS.access, token)
      localStorage.setItem(KEYS.user, JSON.stringify(user))
      if (refreshToken) localStorage.setItem(KEYS.refresh, refreshToken)
    },
    setUser(user) {
      this.user = user
      localStorage.setItem(KEYS.user, JSON.stringify(user))
    },
    passwordChanged() {
      if (this.user) this.setUser({ ...this.user, must_change_password: false })
    },
    logout() {
      // 先摘下令牌再清本地：吊销请求必须带着这枚即将作废的令牌，否则后端拿不到
      // 身份直接 401，「登出即吊销」从未生效（质量审计 P1）。清完先跳转，不被网络拖住。
      const token = this.token
      this.clearLocal()
      if (token) logoutApi(token).catch(() => {})
    },
    clearLocal() {
      this.token = ''
      this.user = null
      localStorage.removeItem(KEYS.access)
      localStorage.removeItem(KEYS.refresh)
      localStorage.removeItem(KEYS.user)
    },

    /** 交给 request.js 的存取器：让它续期时也走 store，不再自己写 localStorage。 */
    asTokenStore() {
      return {
        get: () => this.token || localStorage.getItem(KEYS.access),
        getRefresh: () => localStorage.getItem(KEYS.refresh),
        save: (accessToken, user, refreshToken) => {
          this.token = accessToken
          localStorage.setItem(KEYS.access, accessToken)
          // refresh 轮换：续期响应里带新 refresh token，覆盖旧的
          if (refreshToken) localStorage.setItem(KEYS.refresh, refreshToken)
          if (user) this.setUser(user)
        },
        // 401 兜底路径：只清本地，不发登出请求（令牌已经救不回来了）
        clear: () => this.clearLocal(),
      }
    },
  },
})
