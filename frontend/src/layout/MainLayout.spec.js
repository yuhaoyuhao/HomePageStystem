import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, nextTick } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { useUserStore } from '../stores/user'
import { NAV_GROUPS, PAGES } from '../utils/commands'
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

const navLinks = (wrapper) => wrapper.findAll('a.navigation-item')

describe('MainLayout 新导航与权限', () => {
  it('左侧导航可收起、记住偏好，收起后链接仍可导航并能展开', async () => {
    const { wrapper, router } = await mountLayout()
    await wrapper.find('.application-sidebar [aria-label="收起左侧导航"]').trigger('click')
    expect(wrapper.classes()).toContain('sidebar-collapsed')
    expect(localStorage.getItem('sidebar-collapsed')).toBe('true')
    const roomsLink = wrapper.find('a.navigation-item[aria-label="院落与房间"]')
    expect(roomsLink.attributes('title')).toBe('院落与房间')
    await roomsLink.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/rooms')
    wrapper.unmount()

    const restored = await mountLayout()
    expect(restored.wrapper.classes()).toContain('sidebar-collapsed')
    await restored.wrapper.find('.application-sidebar [aria-label="展开左侧导航"]').trigger('click')
    expect(restored.wrapper.classes()).not.toContain('sidebar-collapsed')
    expect(localStorage.getItem('sidebar-collapsed')).toBe('false')
    restored.wrapper.unmount()
  })

  it('房管员只看到 PAGES 中的非管理员入口，管理员能看到系统设置', async () => {
    const staff = await mountLayout()
    const staffPaths = navLinks(staff.wrapper).map((link) => link.attributes('href'))
    expect(staffPaths).toEqual(expect.arrayContaining(PAGES.filter((page) => !page.adminOnly).map((page) => page.path)))
    expect(staffPaths).not.toContain('/system')
    staff.wrapper.unmount()

    const admin = await mountLayout({ isAdmin: true })
    expect(navLinks(admin.wrapper).map((link) => link.attributes('href'))).toContain('/system')
    expect(admin.wrapper.findAll('.navigation-group > p').map((node) => node.text())).toEqual(NAV_GROUPS.map((group) => group.name))
    admin.wrapper.unmount()
  })

  it('侧栏链接使用真实 MemoryRouter，并能把院落选择导航到带 query 的房间页', async () => {
    const { wrapper, router } = await mountLayout()
    const roomsLink = navLinks(wrapper).find((link) => link.attributes('href') === '/rooms')
    await roomsLink.trigger('click')
    await router.isReady()
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/rooms')

    expect(typeof wrapper.vm.goCourtyard).toBe('function')
    await wrapper.vm.goCourtyard(2)
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/rooms')
    expect(router.currentRoute.value.query).toEqual({ courtyard_id: '2' })
    wrapper.unmount()
  })

  it('报修角标读取接口结果，并保留顶栏命令面板入口', async () => {
    apiMocks.listRepairs.mockResolvedValue({ total: 3 })
    const { wrapper } = await mountLayout()
    await flushPromises()
    expect(wrapper.find('.nav-count').text()).toBe('3')
    expect(wrapper.find('.command-trigger').text()).toContain('Ctrl K')
    // 命令面板只能搜页面与命令，入口文案不能承诺搜房间/租客/账单
    expect(wrapper.find('.command-trigger').text()).toContain('搜索页面与命令')
    expect(wrapper.find('.command-trigger').attributes('aria-label')).toBe('搜索页面与命令')
    expect(wrapper.find('.command-trigger').text()).not.toMatch(/租客|账单/)
    await wrapper.find('.command-trigger').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('移动端导航先关闭导航再打开修改密码弹窗', async () => {
    const { wrapper } = await mountLayout()
    await wrapper.find('.mobile-menu-button').trigger('click')
    expect(wrapper.find('[role="dialog"][aria-label="页面导航"]').exists()).toBe(true)

    const passwordButton = wrapper.find('[role="dialog"][aria-label="页面导航"]').findAll('button').find((button) => button.text() === '修改密码')
    await passwordButton.trigger('click')
    await flushPromises()

    expect(wrapper.find('[role="dialog"][aria-label="页面导航"]').exists()).toBe(false)
    expect(wrapper.find('[role="dialog"][aria-label="修改密码"]').exists()).toBe(true)
    expect(wrapper.findAll('[role="dialog"]')).toHaveLength(1)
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
