import { defineStore } from 'pinia'
import { logout as logoutApi } from '../api'
import { readStorage } from './storage'

const KEYS = { access: 'token', refresh: 'refresh_token', user: 'user' }

/** 读取持久化 access token，供无需 Pinia 实例的公开页面做轻量登录态判断。 */
export const hasStoredAccessToken = () => Boolean(readStorage(KEYS.access))

/**
 * 登录态的唯一所有者。
 *
 * 改造前 request.js 也对同样这三个 localStorage key 有完整读写权，两个 module
 * 无协调地写同一份状态。现在 request 通过 useTokenStore 拿到下面的存取器，自己不碰。
 */
export const useUserStore = defineStore('user', {
  state: () => {
    const storedUser = readStorage(KEYS.user)
    let user = null
    try { user = JSON.parse(storedUser || 'null') } catch {}
    return {
      token: readStorage(KEYS.access) || '',
      user,
      // 只在当前页面进程内使用。登录、登出或改密都会推进版本，
      // 让 request.js 能识别已经过期的刷新/401 响应，避免旧会话写回新会话。
      sessionVersion: 0,
    }
  },
  getters: {
    isLoggedIn: (s) => !!s.token,
    isAdmin: (s) => s.user?.role === 'admin',
    // 初始密码/管理员重置后的密码必须先改掉，后端也会拦截其它接口
    mustChangePassword: (s) => !!s.user?.must_change_password,
  },
  actions: {
    setAuth(token, user, refreshToken) {
      // 登录和改密都建立一套新的令牌对；静默 refresh 走 asTokenStore.save，不能推进版本。
      this.sessionVersion += 1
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
      this.sessionVersion += 1
      this.token = ''
      this.user = null
      localStorage.removeItem(KEYS.access)
      localStorage.removeItem(KEYS.refresh)
      localStorage.removeItem(KEYS.user)
    },

    /** 交给 request.js 的存取器：让它续期时也走 store，不再自己写 localStorage。 */
    asTokenStore() {
      return {
        // state 初始化时已从 localStorage 恢复 access token；内存有值时优先使用。
        // 内存为空时保留存储兜底，让多标签页登录后的请求仍能观察到新令牌。
        get: () => this.token || readStorage(KEYS.access),
        getRefresh: () => readStorage(KEYS.refresh),
        getVersion: () => this.sessionVersion,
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
