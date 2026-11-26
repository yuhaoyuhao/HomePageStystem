import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nuxtUIStubs } from '../test/nuxtUIStubs'

const apiMocks = vi.hoisted(() => ({ login: vi.fn() }))
const routeMock = vi.hoisted(() => ({ query: {} }))
const routerMock = vi.hoisted(() => ({ push: vi.fn() }))
const userMock = vi.hoisted(() => ({ setAuth: vi.fn() }))
const metaMock = vi.hoisted(() => ({ reset: vi.fn() }))
const messages = vi.hoisted(() => ({ success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() }))

vi.mock('../api', () => apiMocks)
vi.mock('vue-router', () => ({ useRoute: () => routeMock, useRouter: () => routerMock }))
vi.mock('../stores/user', () => ({ useUserStore: () => userMock }))
vi.mock('../stores/meta', () => ({ useMetaStore: () => metaMock }))
vi.mock('../services/feedback', () => ({ notify: messages }))

const { default: Login } = await import('./Login.vue')

const mountView = () => mount(Login, { global: { stubs: nuxtUIStubs() } })

const loginAs = async (redirect, password = 'secret-123') => {
  routeMock.query = redirect === undefined ? {} : { redirect }
  apiMocks.login.mockResolvedValue({
    access_token: 'token',
    refresh_token: 'refresh',
    user: { role: 'admin', real_name: '房东', must_change_password: false },
  })
  const wrapper = mountView()
  wrapper.vm.form.username = 'xiaowang'
  wrapper.vm.form.password = password
  await wrapper.vm.submit()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  routeMock.query = {}
  apiMocks.login.mockReset()
  localStorage.clear()
})

describe('Login 登录后去向', () => {
  it('不预填 admin；只记住这台电脑上次登录成功的登录名（C-18）', async () => {
    const fresh = mountView()
    expect(fresh.vm.form.username).toBe('')
    fresh.unmount()
    ;(await loginAs()).unmount()
    const again = mountView()
    expect(again.vm.form.username).toBe('xiaowang')
    again.unmount()
  })

  it('空密码在字段处提示，保留登录名且不发送请求', async () => {
    localStorage.setItem('login:last-username', 'xiaowang')
    const wrapper = mountView()
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(wrapper.vm.errors).toEqual({ username: '', password: '请输入密码' })
    expect(wrapper.vm.form.username).toBe('xiaowang')
    expect(apiMocks.login).not.toHaveBeenCalled()
    expect(routerMock.push).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('没有 redirect 时回工作台', async () => {
    await loginAs()
    expect(routerMock.push).toHaveBeenCalledWith('/dashboard')
  })

  it('带站内 redirect 时回到原来那一页，不丢正在填的内容', async () => {
    await loginAs('/leases/12')
    expect(routerMock.push).toHaveBeenCalledWith('/leases/12')

    routerMock.push.mockClear()
    routeMock.query = { redirect: '/bills?status=overdue&keyword=张三' }
    await loginAs('/bills?status=overdue&keyword=张三')
    expect(routerMock.push).toHaveBeenCalledWith('/bills?status=overdue&keyword=张三')
  })

  it('站外地址与协议相对地址一律退回工作台（开放重定向）', async () => {
    for (const evil of ['https://evil.example.com', '//evil.example.com', '/\\evil.example.com', 'javascript:alert(1)', 'dashboard']) {
      routerMock.push.mockClear()
      await loginAs(evil)
      expect(routerMock.push).toHaveBeenCalledWith('/dashboard')
    }
  })

  it('登录失败不清空输入、不跳转，loading 复位', async () => {
    routeMock.query = { redirect: '/bills' }
    apiMocks.login.mockRejectedValueOnce(new Error('账号或密码错误'))
    const wrapper = mountView()
    wrapper.vm.form.password = 'wrong'
    await expect(wrapper.vm.submit()).resolves.toBeUndefined()
    expect(routerMock.push).not.toHaveBeenCalled()
    expect(userMock.setAuth).not.toHaveBeenCalled()
    expect(wrapper.vm.loading).toBe(false)
    expect(wrapper.vm.form.password).toBe('wrong')
  })

  it('提示语不再宣称 admin123 是初始密码', () => {
    const hint = mountView().find('.login-deploy-hint').text()
    expect(hint).not.toContain('admin123')
    expect(hint).toContain('管理员提供')
  })
})

describe('Login 失败与过期', () => {
  it('密码错时原因写在密码框下，不弹常驻红条；请求静默发出', async () => {
    apiMocks.login.mockRejectedValue(Object.assign(new Error('Request failed'), { userMessage: '用户名或密码错误' }))
    const wrapper = mountView()
    wrapper.vm.form.username = 'xiaowang'
    wrapper.vm.form.password = 'wrong-pass'
    await wrapper.vm.submit()
    await flushPromises()
    expect(apiMocks.login).toHaveBeenCalledWith({ username: 'xiaowang', password: 'wrong-pass' }, { silent: true })
    expect(wrapper.vm.errors.password).toBe('用户名或密码错误')
    expect(wrapper.vm.form.password).toBe('')
    expect(messages.error).not.toHaveBeenCalled()
  })

  it('被送回登录页时说明是登录过期', () => {
    routeMock.query = { reason: 'expired', redirect: '/bills' }
    const wrapper = mountView()
    expect(wrapper.find('[data-test="login-expired"]').text()).toContain('登录已过期')
  })

  it('首次登录不再额外弹「请先修改初始密码」，由改密弹窗说明', async () => {
    apiMocks.login.mockResolvedValue({ access_token: 't', refresh_token: 'r', user: { real_name: '新人', must_change_password: true } })
    const wrapper = mountView()
    wrapper.vm.form.username = 'new'
    wrapper.vm.form.password = 'init-pass-1'
    await wrapper.vm.submit()
    expect(messages.warning).not.toHaveBeenCalled()
    expect(messages.success).not.toHaveBeenCalled()
  })
})
