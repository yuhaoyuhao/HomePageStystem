import { beforeEach, describe, expect, it, vi } from 'vitest'

const userMock = vi.hoisted(() => ({ isLoggedIn: false, isAdmin: false }))

vi.mock('../stores/user', () => ({ useUserStore: () => userMock }))

const { authGuard } = await import('./index')

const to = (overrides = {}) => ({ path: '/bills', fullPath: '/bills', name: 'bills', meta: {}, ...overrides })

beforeEach(() => {
  userMock.isLoggedIn = false
  userMock.isAdmin = false
})

describe('router 登录守卫', () => {
  it('未登录访问业务路由时跳登录页，并带上完整来源路径', () => {
    const target = to({ path: '/bills', fullPath: '/bills?status=overdue&keyword=张三' })
    expect(authGuard(target)).toEqual({ name: 'login', query: { redirect: '/bills?status=overdue&keyword=张三' } })
  })

  it('未登录深链到合同详情同样带来源', () => {
    const target = to({ path: '/leases/12', fullPath: '/leases/12', name: 'leaseDetail' })
    expect(authGuard(target)).toEqual({ name: 'login', query: { redirect: '/leases/12' } })
  })

  it('已登录时放行（不重定向）', () => {
    userMock.isLoggedIn = true
    expect(authGuard(to())).toBeUndefined()
  })

  it('已登录访问登录页回工作台，不把 redirect 循环带下去', () => {
    userMock.isLoggedIn = true
    const target = to({ path: '/login', fullPath: '/login?redirect=%2Fbills', name: 'login' })
    expect(authGuard(target)).toEqual({ name: 'dashboard' })
  })

  it('收据页免登录', () => {
    expect(authGuard(to({ path: '/receipt/ABC', fullPath: '/receipt/ABC', name: 'receipt' }))).toBe(true)
  })

  it('非管理员访问系统设置回工作台', () => {
    userMock.isLoggedIn = true
    const target = to({ path: '/system', fullPath: '/system', name: 'system', meta: { adminOnly: true } })
    expect(authGuard(target)).toEqual({ name: 'dashboard' })

    userMock.isAdmin = true
    expect(authGuard(target)).toBeUndefined()
  })
})
