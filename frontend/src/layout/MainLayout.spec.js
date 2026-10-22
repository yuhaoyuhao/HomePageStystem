import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { useUserStore } from '../stores/user'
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

const navLinks = (wrapper) => wrapper.findAll('a.topbar-nav-item')
// 「更多」里的入口不在 <a> 上，是下拉项。权限断言要连它们一起看，
// 否则「某个页面从顶栏挪进更多」会被误判成「入口丢了」。
// 直接读计算属性：它是这份导航数据的所有者，DOM 结构（下拉项渲染在 portal 里）不该被测试依赖
const overflowLabels = (wrapper) => wrapper.vm.overflowNav.map((page) => page.title)

describe('MainLayout 顶栏导航与权限', () => {
  it('顶栏承载全部可见入口，并高亮当前页', async () => {
    const { wrapper } = await mountLayout({ path: '/bills' })
    const active = wrapper.findAll('a.topbar-nav-item.active')
    expect(active).toHaveLength(1)
    expect(active[0].text()).toBe('账单管理')
    expect(active[0].attributes('aria-current')).toBe('page')
    // 其余入口不带 aria-current，读屏才不会把整排导航都念成「当前页」
    expect(wrapper.findAll('a.topbar-nav-item[aria-current="page"]')).toHaveLength(1)
    wrapper.unmount()
  })

  it('房管员看到的入口 = 常驻项 + 更多，且不含管理员专属页', async () => {
    const staff = await mountLayout()
    const staffPaths = navLinks(staff.wrapper).map((link) => link.attributes('href'))
    const staffOverflow = overflowLabels(staff.wrapper)
    const staffAll = [...navLinks(staff.wrapper).map((link) => link.text()), ...staffOverflow]
    const expected = PAGES.filter((page) => !page.adminOnly).map((page) => page.title)
    // 每个非管理员页面都必须可达：要么在顶栏，要么在「更多」里
    expect(staffAll).toEqual(expect.arrayContaining(expected))
    expect(staffPaths).not.toContain('/system')
    expect(staffOverflow).not.toContain('系统设置')
    staff.wrapper.unmount()

    const admin = await mountLayout({ isAdmin: true })
    expect(overflowLabels(admin.wrapper)).toContain('系统设置')
    admin.wrapper.unmount()
  })

  it('顶栏链接走真实 MemoryRouter 完成导航', async () => {
    const { wrapper, router } = await mountLayout()
    const roomsLink = navLinks(wrapper).find((link) => link.attributes('href') === '/rooms')
    await roomsLink.trigger('click')
    await router.isReady()
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/rooms')
    expect(wrapper.find('a.topbar-nav-item.active').text()).toBe('院落与房间')
    wrapper.unmount()
  })

  it('报修角标读取接口结果，命令面板入口只承诺搜页面与命令', async () => {
    apiMocks.listRepairs.mockResolvedValue({ total: 3 })
    const { wrapper } = await mountLayout()
    await flushPromises()
    expect(wrapper.find('.nav-count').text()).toBe('3')
    expect(wrapper.find('.command-trigger').text()).toContain('Ctrl K')
    expect(wrapper.find('.command-trigger').text()).toContain('搜索页面与命令')
    expect(wrapper.find('.command-trigger').attributes('aria-label')).toBe('搜索页面与命令')
    // 命令面板只能搜页面与命令，入口文案不能承诺搜房间/租客/账单
    expect(wrapper.find('.command-trigger').text()).not.toMatch(/租客|账单|单据/)
    await wrapper.find('.command-trigger').trigger('click')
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
    const save = wrapper.findAll('button').find((button) => button.text() === '保存密码')
    await save.trigger('click')
    await flushPromises()
    expect(apiMocks.changePassword).toHaveBeenCalled()
    expect(userStore.mustChangePassword).toBe(false)
    expect(wrapper.find('#main-content .business-view').exists()).toBe(true)
    wrapper.unmount()
  })

  // 真实弹层焦点、Esc 与滚动锁在 docs/ui-rebuild-validation 的浏览器验收中覆盖。
})
