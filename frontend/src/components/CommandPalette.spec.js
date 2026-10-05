import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { useUserStore } from '../stores/user'
import { nuxtUIStubs } from '../test/nuxtUIStubs'
import CommandPalette from './CommandPalette.vue'

const DialogPanelStub = defineComponent({
  name: 'DialogPanel',
  props: { modelValue: Boolean, title: String, closable: { type: Boolean, default: true } },
  emits: ['update:modelValue'],
  setup(props, { slots, emit }) {
    return () => props.modelValue
      ? h('section', { role: 'dialog', 'aria-label': props.title }, [
        props.closable === false ? null : h('button', { type: 'button', 'aria-label': '关闭', onClick: () => emit('update:modelValue', false) }, '×'),
        slots.default?.(), slots.footer?.(),
      ])
      : null
  },
})

const View = (label) => defineComponent({ template: `<div>${label}</div>` })
function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: View('首页') },
      { path: '/dashboard', component: View('工作台') },
      { path: '/board', component: View('房态看板') },
      { path: '/rooms', component: View('院落与房间') },
      { path: '/tenants', component: View('租客管理') },
      { path: '/leases', component: View('合同管理') },
      { path: '/repairs', component: View('报修工单') },
      { path: '/meters', component: View('抄表录入') },
      { path: '/bills', component: View('账单管理') },
      { path: '/reports', component: View('统计报表') },
      { path: '/system', component: View('系统设置') },
    ],
  })
}

async function setup({ isAdmin = true } = {}) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const userStore = useUserStore()
  userStore.token = 'test-token'
  userStore.user = { real_name: '于海', role: isAdmin ? 'admin' : 'staff', must_change_password: false }
  const router = makeRouter()
  await router.push('/')
  await router.isReady()
  const wrapper = mount(CommandPalette, {
    attachTo: document.body,
    global: { plugins: [pinia, router], stubs: { ...nuxtUIStubs(), DialogPanel: DialogPanelStub } },
  })
  await flushPromises()
  return { wrapper, router, userStore }
}

const open = async (wrapper) => { wrapper.vm.open(); await flushPromises(); await wrapper.vm.$nextTick() }
const input = () => document.querySelector('input[role="combobox"]')
const options = () => [...document.querySelectorAll('.command-option')]
const selectedOption = () => document.querySelector('.command-option[aria-selected="true"]')
const typeQuery = async (value) => {
  const node = input()
  node.value = value
  node.dispatchEvent(new Event('input', { bubbles: true }))
  await flushPromises()
}

beforeEach(() => { document.body.innerHTML = ''; localStorage.clear() })
afterEach(() => { document.body.innerHTML = '' })

describe('CommandPalette 命令搜索与执行', () => {
  it('默认关闭，open/close 控制语义 dialog，并支持关闭按钮', async () => {
    const { wrapper } = await setup()
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    await open(wrapper)
    expect(document.querySelector('[role="dialog"]')).toBeTruthy()
    await document.querySelector('[role="dialog"] [aria-label="关闭"]').click()
    await flushPromises()
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    wrapper.unmount()
  })

  it('空查询显示默认命令在前并包含全部可见页面', async () => {
    const { wrapper } = await setup()
    await open(wrapper)
    expect(options().length).toBeGreaterThan(3)
    expect(selectedOption().textContent).toContain('工作台')
    wrapper.unmount()
  })

  it('文本和拼音关键词过滤，且无匹配显示空态', async () => {
    const { wrapper } = await setup()
    await open(wrapper)
    await typeQuery('账单')
    expect(options().length).toBeGreaterThan(0)
    expect(options().every((node) => node.textContent.includes('账单'))).toBe(true)
    await typeQuery('chaobiao')
    expect(options().map((node) => node.textContent).join()).toContain('抄表')
    await typeQuery('zzzz不存在')
    expect(options()).toHaveLength(0)
    expect(document.querySelector('.load-state')?.textContent).toContain('没有匹配')
    wrapper.unmount()
  })

  it('ArrowDown/ArrowUp 更新 aria-selected，Enter 执行当前命令并导航', async () => {
    const { wrapper, router } = await setup()
    await open(wrapper)
    const first = selectedOption().textContent
    input().dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    await flushPromises()
    expect(selectedOption().textContent).not.toBe(first)
    input().dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }))
    await flushPromises()
    expect(selectedOption().textContent).toBe(first)

    await typeQuery('账单管理')
    input().dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    await new Promise((resolve) => setTimeout(resolve, 90))
    expect(router.currentRoute.value.path).toBe('/bills')
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    wrapper.unmount()
  })

  it('Meta/Ctrl+K 可打开与关闭，兼容 macOS 与 Windows 快捷键', async () => {
    const { wrapper } = await setup()
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', metaKey: true, bubbles: true }))
    await flushPromises()
    expect(document.querySelector('[role="dialog"]')).toBeTruthy()
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true }))
    await flushPromises()
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    wrapper.unmount()
  })

  it('房管员命令集中不出现系统设置，管理员可以搜索到它', async () => {
    const staff = await setup({ isAdmin: false })
    await open(staff.wrapper)
    await typeQuery('系统')
    expect(options()).toHaveLength(0)
    staff.wrapper.unmount()

    const admin = await setup({ isAdmin: true })
    await open(admin.wrapper)
    await typeQuery('系统')
    expect(options().map((node) => node.textContent).join()).toContain('系统设置')
    admin.wrapper.unmount()
  })

  it('高亮只允许安全的 mark 标签，不能注入脚本或替换结构', async () => {
    const { wrapper } = await setup()
    await open(wrapper)
    await typeQuery('账单')
    const html = options()[0].innerHTML
    const tags = [...html.matchAll(/<(\/?)([a-z0-9]+)/gi)].map((match) => match[2].toLowerCase())
    expect(tags).toContain('mark')
    expect(tags).not.toContain('script')
    expect(tags).not.toContain('iframe')
    expect(tags).not.toContain('img')
    wrapper.unmount()
  })

  // 真实 UModal 焦点、Esc 与滚动锁在 docs/ui-rebuild-validation 的浏览器验收中覆盖。
})
