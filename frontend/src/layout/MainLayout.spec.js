import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { useUserStore } from '../stores/user'
import { useAppStore } from '../stores/app'
import { PAGES } from '../utils/commands'
import { nuxtUIStubs } from '../test/nuxtUIStubs'
import MainLayout from './MainLayout.vue'

const apiMocks = vi.hoisted(() => ({
  listRepairs: vi.fn(),
  changePassword: vi.fn(),
  logout: vi.fn(),
}))
const metaMocks = vi.hoisted(() => ({
  companyName: '平房账房',
  courtyards: [{ id: 1, name: '东院' }, { id: 2, name: '西院' }],
  ensure: vi.fn(),
  reset: vi.fn(),
}))
const feedbackMocks = vi.hoisted(() => ({
  notify: { success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() },
  confirmAction: vi.fn().mockResolvedValue(true),
  promptAction: vi.fn(),
}))

vi.mock('../api', () => apiMocks)
vi.mock('../stores/meta', () => ({ useMetaStore: () => metaMocks }))
vi.mock('../services/feedback', () => feedbackMocks)

const DialogPanelStub = defineComponent({
  name: 'DialogPanel',
  props: { modelValue: Boolean, title: String, closable: { type: Boolean, default: true } },
  emits: ['update:modelValue'],
  setup(props, { slots, emit }) {
    return () => props.modelValue
      ? h('section', { role: 'dialog', 'aria-label': props.title, 'data-dialog-title': props.title }, [
        props.closable === false ? null : h('button', { type: 'button', 'aria-label': '关闭', onClick: () => emit('update:modelValue', false) }, '×'),
        slots.default?.(), slots.footer?.(),
      ])
      : null
  },
})

const DropdownMenuStub = defineComponent({
  name: 'UDropdownMenu',
  props: { items: { type: Array, default: () => [] } },
  setup(props, { slots }) {
    return () => h('div', { class: 'dropdown-menu-stub' }, [
      slots.default?.(),
      ...props.items.flat().map((item) => h('button', { key: item.label, type: 'button', onClick: item.onSelect }, item.label)),
    ])
  },
})

const View = (label) => defineComponent({ template: `<div class="business-view">${label}</div>` })

function makeRouter() {
  const routes = [
    { path: '/dashboard', component: View('工作台'), meta: { title: '工作台' } },
    { path: '/monthly', component: View('本月要做的事'), meta: { title: '本月要做的事' } },
    { path: '/board', component: View('房态看板'), meta: { title: '房态看板' } },
    { path: '/rooms', component: View('院落与房间'), meta: { title: '院落与房间' } },
    { path: '/tenants', component: View('租客管理'), meta: { title: '租客管理' } },
    { path: '/leases', component: View('合同管理'), meta: { title: '合同管理' } },
    { path: '/repairs', component: View('报修工单'), meta: { title: '报修工单' } },
    { path: '/meters', component: View('抄表录入'), meta: { title: '抄表录入' } },
    { path: '/bills', component: View('账单管理'), meta: { title: '账单管理' } },
    { path: '/reports', component: View('统计报表'), meta: { title: '统计报表' } },
    { path: '/system', component: View('系统设置'), meta: { title: '系统设置' } },
    { path: '/login', component: View('登录'), meta: { title: '登录' } },
  ]
  return createRouter({ history: createMemoryHistory(), routes })
}

async function mountLayout({ isAdmin = false, mustChangePassword = false, path = '/dashboard' } = {}) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const userStore = useUserStore()
  userStore.token = 'test-token'
  userStore.user = { real_name: '于海', role: isAdmin ? 'admin' : 'staff', must_change_password: mustChangePassword }

  const router = makeRouter()
  await router.push(path)
  await router.isReady()
  const wrapper = mount(MainLayout, {
    global: {
      plugins: [pinia, router],
      stubs: { ...nuxtUIStubs(), DialogPanel: DialogPanelStub, UDropdownMenu: DropdownMenuStub },
    },
  })
  await flushPromises()
  return { wrapper, router, pinia, userStore }
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMocks.listRepairs.mockResolvedValue({ total: 0 })
  apiMocks.changePassword.mockResolvedValue({ access_token: 'new-token', refresh_token: 'new-refresh' })
  apiMocks.logout.mockResolvedValue({})
  metaMocks.ensure.mockResolvedValue()
  document.documentElement.classList.remove('dark')
  localStorage.clear()
})

afterEach(() => {
  document.documentElement.classList.remove('dark')
})

// 侧栏把全部入口平铺出来（不再有「更多」），所以权限断言直接读 DOM 链接即可
const navLinks = (wrapper) => wrapper.findAll('a.sidebar-item')

describe('MainLayout 侧栏导航与权限', () => {
  it('任何业务页都能切换简洁模式，常用入口在跳页后保留', async () => {
    const { wrapper, router } = await mountLayout({ path: '/bills' })
    const toggle = wrapper.find('[data-test="simple-mode-toggle"]')
    await toggle.trigger('click')
    expect(useAppStore().simpleHome).toBe(true)
    expect(toggle.attributes('aria-pressed')).toBe('true')
    expect(wrapper.find('.simple-shortcuts').text()).toContain('回首页')
    await router.push('/leases')
    expect(wrapper.find('.simple-shortcuts').text()).toContain('收房租')
    await toggle.trigger('click')
    expect(wrapper.find('.simple-shortcuts').exists()).toBe(false)
    wrapper.unmount()
  })
  it('侧栏承载全部可见入口，并高亮当前页', async () => {
    const { wrapper } = await mountLayout({ path: '/bills' })
    const active = wrapper.findAll('a.sidebar-item.active')
    expect(active).toHaveLength(1)
    expect(active[0].text()).toBe('账单管理')
    expect(active[0].attributes('aria-current')).toBe('page')
    // 其余入口不带 aria-current，读屏才不会把整排导航都念成「当前页」
    expect(wrapper.findAll('a.sidebar-item[aria-current="page"]')).toHaveLength(1)
    wrapper.unmount()
  })

  it('房管员看到全部非管理员页面，且不含管理员专属页', async () => {
    const staff = await mountLayout()
    const staffPaths = navLinks(staff.wrapper).map((link) => link.attributes('href'))
    const staffAll = navLinks(staff.wrapper).map((link) => link.text())
    const expected = PAGES.filter((page) => !page.adminOnly).map((page) => page.title)
    // 侧栏平铺全部入口，每个非管理员页面都必须出现
    expect(staffAll).toEqual(expect.arrayContaining(expected))
    expect(staffPaths).not.toContain('/system')
    staff.wrapper.unmount()

    const admin = await mountLayout({ isAdmin: true })
    expect(navLinks(admin.wrapper).map((link) => link.attributes('href'))).toContain('/system')
    admin.wrapper.unmount()
  })

  it('侧栏链接走真实 MemoryRouter 完成导航', async () => {
    const { wrapper, router } = await mountLayout()
    const roomsLink = navLinks(wrapper).find((link) => link.attributes('href') === '/rooms')
    await roomsLink.trigger('click')
    await router.isReady()
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/rooms')
    expect(wrapper.find('a.sidebar-item.active').text()).toBe('院落与房间')
    wrapper.unmount()
  })

  it('换页时主区重放入场；首次进入和只改查询参数时不放', async () => {
    const { wrapper, router } = await mountLayout({ path: '/bills' })
    const main = wrapper.get('#main-content')
    expect(main.classes()).not.toContain('route-enter')
    // 筛选、翻页只改查询参数，页面没换，不该闪一下
    await router.push('/bills?status=overdue')
    await flushPromises()
    expect(main.classes()).not.toContain('route-enter')
    await router.push('/leases')
    await flushPromises()
    expect(main.classes()).toContain('route-enter')
    wrapper.unmount()
  })

  it('报修角标读取接口结果，命令面板入口只承诺搜页面与命令', async () => {
    apiMocks.listRepairs.mockResolvedValue({ total: 3 })
    const { wrapper } = await mountLayout()
    await flushPromises()
    expect(wrapper.find('.sidebar-count').text()).toBe('3')
    expect(wrapper.find('.sidebar-search').text()).toContain('Ctrl K')
    expect(wrapper.find('.sidebar-search').text()).toContain('找房间、租客、账单')
    expect(wrapper.find('.sidebar-search').attributes('aria-label')).toBe('找房间、租客、账单')
    // 入口文案说的就是面板真正能找的东西（房间、租客、账单），不写「命令」这种找不到的
    expect(wrapper.find('.sidebar-search').text()).not.toMatch(/命令/)
    await wrapper.find('.sidebar-search').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('强制改密时阻止业务 RouterView，完成改密后解除门禁', async () => {
    const { wrapper, userStore } = await mountLayout({ mustChangePassword: true })
    expect(wrapper.find('#main-content .business-view').exists()).toBe(false)
    expect(wrapper.find('[role="dialog"]').attributes('aria-label')).toBe('请先修改初始密码')

    const inputs = wrapper.findAll('input')
    await inputs[0].setValue('old-password')
    await inputs[1].setValue('new-password')
    await inputs[2].setValue('new-password')
    // 保存按钮是表单的提交按钮（form="pwd-form"），回车和点击走同一个 submit
    const save = wrapper.findAll('button').find((button) => button.text() === '保存密码')
    expect(save.attributes('form')).toBe('pwd-form')
    await wrapper.find('#pwd-form').trigger('submit')
    await flushPromises()
    expect(apiMocks.changePassword).toHaveBeenCalled()
    expect(userStore.mustChangePassword).toBe(false)
    expect(wrapper.find('#main-content .business-view').exists()).toBe(true)
    wrapper.unmount()
  })

  // 真实弹层焦点、Esc 与滚动锁在 docs/ui-rebuild-validation 的浏览器验收中覆盖。

  it('窄屏抽屉里必须有账号入口：侧栏收起后否则没有任何登出路径', async () => {
    const { wrapper } = await mountLayout()
    // 抽屉默认关闭，打开它
    const trigger = wrapper.find('.topbar-menu-trigger')
    expect(trigger.exists()).toBe(true)
    await trigger.trigger('click')
    await flushPromises()

    const dialog = wrapper.find('[role="dialog"]')
    expect(dialog.exists()).toBe(true)
    expect(dialog.attributes('aria-label')).toBe('导航')
    // 抽屉底部有账号区，用户名在里面
    expect(dialog.find('.mobile-nav-account').exists()).toBe(true)
    expect(dialog.find('.mobile-nav-account').text()).toContain('于海')
    wrapper.unmount()
  })

  it('桌面侧栏常驻不折叠，不留一个只会拉出重复导航的折叠按钮', async () => {
    const { wrapper } = await mountLayout()
    // 侧栏常驻，桌面没有任何东西可折叠。折叠按钮整个不存在——
    // 留着它（哪怕 CSS 藏起来）仍会在读屏里多出一个重复入口。
    expect(wrapper.find('.sidebar-collapse').exists()).toBe(false)
    expect(wrapper.findAll('button[aria-label="打开导航菜单"]')).toHaveLength(1)
    // 那个唯一的是顶栏按钮
    expect(wrapper.find('button[aria-label="打开导航菜单"]').classes()).toContain('topbar-menu-trigger')
    wrapper.unmount()
  })

  it('窄屏仍有搜索入口：侧栏收起后命令面板只剩键盘快捷键，手机上没有 ⌘K 可按', async () => {
    const { wrapper } = await mountLayout()
    const trigger = wrapper.find('.topbar-search-trigger')
    expect(trigger.exists()).toBe(true)
    expect(trigger.attributes('aria-label')).toBe('找房间、租客、账单')
    // 点它要能打开命令面板
    await trigger.trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    wrapper.unmount()
  })
})

describe('MainLayout 改密表单', () => {
  it('错误写在对应的框下面，不弹提示；改了那一格错误就消失', async () => {
    const { wrapper } = await mountLayout({ mustChangePassword: true })
    const inputs = wrapper.findAll('#pwd-form input')
    await inputs[0].setValue('old-password')
    await inputs[1].setValue('short')
    await wrapper.find('#pwd-form').trigger('submit')
    await flushPromises()
    expect(wrapper.vm.pwdErrors.new_password).toBe('新密码至少 8 位')
    expect(apiMocks.changePassword).not.toHaveBeenCalled()
    await inputs[1].setValue('long-enough-1')
    await flushPromises()
    expect(wrapper.vm.pwdErrors.new_password).toBe('')
    wrapper.unmount()
  })
})
