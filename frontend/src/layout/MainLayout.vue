<template>
  <div class="application-shell" :class="{ 'sidebar-collapsed': appStore.sidebarCollapsed }">
    <a class="skip-link" href="#main-content">跳到页面内容</a>
    <aside class="application-sidebar">
      <BrandLogo :name="companyName" :compact="appStore.sidebarCollapsed" />
      <button class="sidebar-toggle" type="button" :aria-label="appStore.sidebarCollapsed ? '展开左侧导航' : '收起左侧导航'" :title="appStore.sidebarCollapsed ? '展开左侧导航' : '收起左侧导航'" :aria-expanded="!appStore.sidebarCollapsed" @click="appStore.toggleSidebar()">
        <UIcon :name="appStore.sidebarCollapsed ? 'i-lucide-panel-left-open' : 'i-lucide-panel-left-close'" />
        <span v-if="!appStore.sidebarCollapsed">收起导航</span>
      </button>
      <USelect v-if="!appStore.sidebarCollapsed" :model-value="courtyardSelection" :items="courtyardItems" class="courtyard-nav" aria-label="选择院落查看房源" @update:model-value="goCourtyard" />
      <UButton v-else class="courtyard-shortcut" color="neutral" variant="ghost" icon="i-lucide-house" aria-label="查看全部房源" title="查看全部房源" @click="goCourtyard(0)" />
      <nav aria-label="主导航">
        <section v-for="group in navGroups" :key="group.key" class="navigation-group">
          <p v-if="!appStore.sidebarCollapsed">{{ group.name }}</p>
          <RouterLink v-for="page in groupedPages[group.key] || []" :key="page.path" :to="page.path" class="navigation-item" :class="{ active: activeMenu === page.path }" :aria-label="appStore.sidebarCollapsed ? navLabel(page) : undefined" :title="appStore.sidebarCollapsed ? navLabel(page) : undefined" :aria-current="activeMenu === page.path ? 'page' : undefined">
            <UIcon :name="page.icon" /><span v-if="!appStore.sidebarCollapsed">{{ page.title }}</span><span v-if="!appStore.sidebarCollapsed && page.path === '/repairs' && openRepairs" class="nav-count">{{ openRepairs }}</span>
          </RouterLink>
        </section>
      </nav>
      <UDropdownMenu :items="userMenu">
        <button class="sidebar-user" type="button" :aria-label="'账号菜单，' + (userStore.user?.real_name || '用户')"><span class="user-avatar">{{ avatarText }}</span><span v-if="!appStore.sidebarCollapsed">{{ userStore.user?.real_name || '用户' }}<small>{{ userStore.isAdmin ? '管理员' : '房管员' }}</small></span><UIcon v-if="!appStore.sidebarCollapsed" name="i-lucide-chevron-right" /></button>
      </UDropdownMenu>
    </aside>
    <div class="application-body">
      <main id="main-content" class="application-content" tabindex="-1">
        <!-- 浮层面板把工具条、页头和页面内容收成一块。面板在场外时，页头是悬在页面背景上的
             第二层横条，和浮板各说各话；收进来之后整屏只有一个视觉块。改密流程不套面板，
             否则 RouterView 不渲染时会剩一块空白底板。 -->
        <div v-if="forcePwd || userStore.mustChangePassword" class="application-header"><div class="header-navigation"><nav class="breadcrumbs" aria-label="当前位置"><span class="breadcrumb-group">{{ currentGroup }}</span><UIcon name="i-lucide-chevron-right" /><span>{{ route.meta.title }}</span></nav></div></div>
        <div v-else class="app-panel">
          <header class="application-header">
            <UButton class="mobile-menu-button" color="neutral" variant="ghost" icon="i-lucide-menu" aria-label="打开导航" @click="mobileOpen = true" />
            <div class="header-navigation">
              <nav class="breadcrumbs" aria-label="当前位置"><span class="breadcrumb-group">{{ currentGroup }}</span><UIcon name="i-lucide-chevron-right" /><span>{{ route.meta.title }}</span></nav>
            </div>
            <div class="header-tools">
              <button class="command-trigger" type="button" aria-label="搜索页面与命令" @click="palette?.open()"><UIcon name="i-lucide-search" /><span>搜索页面与命令</span><kbd>{{ isMac ? '⌘' : 'Ctrl' }} K</kbd></button>
              <UButton color="neutral" variant="ghost" :icon="isDark ? 'i-lucide-sun' : 'i-lucide-moon'" :aria-label="isDark ? '切换浅色模式' : '切换暗色模式'" @click="toggleTheme" />
              <UButton color="neutral" variant="ghost" :aria-label="'切换字号，当前'+appStore.label" @click="appStore.cycle()">{{ appStore.label }}</UButton>
              <span class="header-date num">{{ todayText }}</span>
            </div>
          </header>
          <RouterView />
        </div>
      </main>
    </div>
    <DialogPanel v-model="mobileOpen" drawer title="页面导航" width="20rem">
      <BrandLogo :name="companyName" />
      <!-- 手机导航与桌面侧栏一致：院落快捷选择、报修数量角标（D-23） -->
      <div class="mobile-courtyard-nav">
        <USelect :model-value="courtyardSelection" :items="courtyardItems" class="w-full" aria-label="选择院落查看房源" @update:model-value="id => { mobileOpen = false; goCourtyard(id) }" />
      </div>
      <nav class="mobile-navigation" aria-label="移动端导航">
        <RouterLink v-for="page in visiblePages" :key="page.path" :to="page.path" class="navigation-item" :class="{ active: activeMenu === page.path }" @click="mobileOpen = false"><UIcon :name="page.icon" />{{ page.title }}<span v-if="page.path === '/repairs' && openRepairs" class="nav-count">{{ openRepairs }}</span></RouterLink>
      </nav>
      <template #footer><UButton color="neutral" variant="outline" @click="openMobilePassword">修改密码</UButton><UButton color="neutral" variant="outline" @click="onCommand('logout')">退出登录</UButton></template>
    </DialogPanel>
    <CommandPalette ref="palette" />
    <DialogPanel v-model="pwdVisible" :title="forcePwd ? '请先修改初始密码' : '修改密码'" :closable="!forcePwd" :busy="pwdLoading" width="32rem">
      <UAlert v-if="forcePwd" color="warning" variant="soft" title="首次登录需先修改密码" description="修改完成后即可使用系统。" class="force-pwd-alert" />
      <form class="detail-list" @submit.prevent="submitPassword">
        <UFormField label="原密码" name="old_password"><UInput v-model="pwdForm.old_password" type="password" autocomplete="current-password" class="w-full" /></UFormField>
        <UFormField label="新密码" name="new_password"><UInput v-model="pwdForm.new_password" type="password" autocomplete="new-password" class="w-full" placeholder="至少8位" /></UFormField>
        <UFormField label="确认新密码" name="confirm"><UInput v-model="pwdForm.confirm" type="password" autocomplete="new-password" class="w-full" /></UFormField>
      </form>
      <template #footer><UButton color="neutral" variant="outline" :disabled="pwdLoading" @click="forcePwd ? onCommand('logout') : pwdVisible = false">{{ forcePwd ? '退出登录' : '取消' }}</UButton><UButton :loading="pwdLoading" @click="submitPassword">保存密码</UButton></template>
    </DialogPanel>
  </div>
</template>
<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useUserStore } from '../stores/user'
import { useAppStore } from '../stores/app'
import { useMetaStore } from '../stores/meta'
import { changePassword, listRepairs } from '../api'
import { applyThemeColor } from '../utils/theme'
import { businessNow } from '../utils/format'
import { NAV_GROUPS, PAGES } from '../utils/commands'
import { confirmAction, notify } from '../services/feedback'
import BrandLogo from '../components/ui/BrandLogo.vue'
import DialogPanel from '../components/ui/DialogPanel.vue'
import CommandPalette from '../components/CommandPalette.vue'
const route = useRoute(), router = useRouter(), userStore = useUserStore(), appStore = useAppStore(), meta = useMetaStore()
const palette = ref(null), mobileOpen = ref(false)
const isMac = /Mac|iPhone|iPad/.test(navigator.platform)
const navGroups = NAV_GROUPS
const visiblePages = computed(() => PAGES.filter(page => !page.adminOnly || userStore.isAdmin))
const groupedPages = computed(() => Object.fromEntries(NAV_GROUPS.map(group => [group.key, visiblePages.value.filter(page => page.group === group.key)])))
const activeMenu = computed(() => '/' + route.path.split('/')[1])
const currentGroup = computed(() => NAV_GROUPS.find(group => group.key === PAGES.find(page => page.path === activeMenu.value)?.group)?.name || '总览')
const avatarText = computed(() => (userStore.user?.real_name || '用').slice(0,1))
const userMenu = computed(() => [[
  { label: '修改密码', icon: 'i-lucide-key-round', onSelect: () => onCommand('password') },
  { label: '退出登录', icon: 'i-lucide-log-out', onSelect: () => onCommand('logout') },
]])
const companyName = computed(() => !meta.companyName || meta.companyName === '平房租房管理系统' ? '院落经营台' : meta.companyName)
const courtyardItems = computed(() => [{ label: '全部院落', value: 0 }, ...meta.courtyards.map(c => ({ label: c.name, value: c.id }))])
const courtyardSelection = computed(() => route.path === '/rooms' ? Number(route.query.courtyard_id) || 0 : 0)
function goCourtyard(id) { router.push(id ? { path: '/rooms', query: { courtyard_id: id } } : '/board') }
// 顶栏日期按业务时钟算，每分钟刷新：以前只在挂载时算一次，收银电脑开着过夜会一直显示昨天（D-23 / C-17）。
// 依赖 meta.config：业务时钟在拿到 GET /config 的 `_now` 后才校准
const clockTick = ref(0)
const todayText = computed(() => (clockTick.value, meta.config, businessNow().toLocaleDateString('zh-CN', { year: 'numeric', month: 'long', day: 'numeric' })))
const clockTimer = setInterval(() => { clockTick.value += 1 }, 60_000)
onBeforeUnmount(() => clearInterval(clockTimer))
const isDark = ref(document.documentElement.classList.contains('dark'))
function toggleTheme() {
  const transitionStyle = document.createElement('style')
  transitionStyle.textContent = '*,*::before,*::after{transition:none!important}'
  document.head.append(transitionStyle)
  const dark = document.documentElement.classList.toggle('dark'); isDark.value = dark
  localStorage.setItem('theme', dark ? 'dark' : 'light'); applyThemeColor(dark)
  document.body.getBoundingClientRect()
  if (window.requestAnimationFrame) window.requestAnimationFrame(() => window.requestAnimationFrame(() => transitionStyle.remove()))
  else setTimeout(() => transitionStyle.remove(), 0)
  window.dispatchEvent(new CustomEvent('app:theme'))
}
const openRepairs = ref(0)
// 收起侧栏时只剩图标，aria-label 要带上数量；展开时不设 aria-label，读屏直接读到「报修工单 3」
const navLabel = (page) => page.path === '/repairs' && openRepairs.value ? `${page.title}，${openRepairs.value} 项未处理` : page.title
let badgeVersion = 0, disposed = false
async function loadRepairBadge() {
  if (userStore.mustChangePassword) return
  const version = ++badgeVersion
  try { const data = await listRepairs({ status: 'open', page: 1, page_size: 1 }, { silent: true }); if (!disposed && version === badgeVersion) openRepairs.value = data.total || 0 } catch {}
}
const pwdVisible = ref(false), pwdLoading = ref(false), forcePwd = ref(false)
const pwdForm = reactive({ old_password: '', new_password: '', confirm: '' })
function openForcePassword() { forcePwd.value = true; Object.assign(pwdForm, { old_password: '', new_password: '', confirm: '' }); pwdVisible.value = true }
async function onCommand(command) {
  if (command === 'password') { forcePwd.value = userStore.mustChangePassword; Object.assign(pwdForm, { old_password: '', new_password: '', confirm: '' }); pwdVisible.value = true }
  if (command === 'logout' && await confirmAction('确定退出登录吗？', { title: '退出登录' })) { mobileOpen.value = false; userStore.logout(); meta.reset(); router.push('/login') }
}
async function openMobilePassword() { mobileOpen.value = false; await nextTick(); await onCommand('password') }
async function submitPassword() {
  if (pwdLoading.value) return
  if (!pwdForm.old_password) return notify.warning('请输入原密码')
  if (pwdForm.new_password.length < 8) return notify.warning('新密码至少8位')
  if (pwdForm.new_password === pwdForm.old_password) return notify.warning('新密码不能与原密码相同')
  if (pwdForm.new_password !== pwdForm.confirm) return notify.warning('两次输入的新密码不一致')
  pwdLoading.value = true
  try {
    const data = await changePassword({ old_password: pwdForm.old_password, new_password: pwdForm.new_password })
    userStore.setAuth(data.access_token, userStore.user, data.refresh_token); userStore.passwordChanged()
    pwdVisible.value = false; forcePwd.value = false; notify.success('密码已修改'); meta.ensure(); loadRepairBadge()
  } catch {} finally { pwdLoading.value = false }
}
onMounted(() => {
  if (userStore.mustChangePassword) openForcePassword()
  else { meta.ensure(); loadRepairBadge() }
  window.addEventListener('app:force-password', openForcePassword)
  window.addEventListener('app:repairs-changed', loadRepairBadge)
})
onBeforeUnmount(() => { disposed = true; ++badgeVersion; window.removeEventListener('app:force-password', openForcePassword); window.removeEventListener('app:repairs-changed', loadRepairBadge) })
</script>
<style scoped>
.force-pwd-alert { margin-bottom: var(--sp-2); }
.skip-link { position: fixed; inset-block-start: var(--sp-2); inset-inline-start: var(--sp-2); z-index: var(--z-toast); padding: var(--sp-1) var(--sp-2); border-radius: var(--radius-control); background: var(--card); box-shadow: var(--shadow-hover); transform: translateY(calc(-100% - var(--sp-4))); }
.skip-link:focus { transform: translateY(0); }
.application-shell { display: flex; min-height: 100dvh; }
.sidebar-collapsed { --sidebar-width: var(--sidebar-collapsed-width); }
.sidebar-collapsed .application-sidebar { padding-inline: var(--sp-1); }
.sidebar-collapsed .application-sidebar > .brand-lockup { align-self: center; }
.sidebar-collapsed .courtyard-shortcut { width: 100%; justify-content: center; }
.sidebar-collapsed .navigation-item { justify-content: center; }
.sidebar-collapsed .sidebar-user { justify-content: center; }
.sidebar-collapsed .sidebar-user > :last-child { margin-left: 0; }
.header-navigation { display: flex; align-items: center; gap: var(--sp-1); min-width: 0; }
.sidebar-toggle { display: flex; align-items: center; justify-content: center; gap: var(--sp-1); min-height: var(--control-height); width: 100%; margin-bottom: var(--sp-15); padding: var(--sp-1); border: 1px solid var(--border); border-radius: var(--radius-control); background: var(--fill); color: var(--text-secondary); font-size: var(--fs-sm); cursor: pointer; }
.sidebar-toggle:hover { background: var(--primary-light); color: var(--primary-ink); }
.application-sidebar { width: var(--sidebar-width); background: var(--rail-bg); border-right: 1px solid var(--line-soft); padding: var(--sp-2); display: flex; flex-direction: column; position: fixed; inset: var(--sp-0) auto var(--sp-0) var(--sp-0); }
/* 侧边栏不设 z-index：弹窗、下拉框都 portal 到 body 末尾且 z-index 为 auto，侧边栏一旦有
   z-index（原来是 20）就会盖住它们——窗口 800 宽时退租弹窗左侧被遮住。桌面端主内容区本来
   就让出了侧边栏宽度，两者不重叠，不需要层级。 */
.application-sidebar > .brand-lockup { margin-bottom: var(--sp-2); }
.courtyard-nav { width: 100%; margin-bottom: var(--sp-2); }
.mobile-courtyard-nav { display: block; width: 100%; margin: var(--sp-2) var(--sp-0) var(--sp-0); }
.application-sidebar nav { flex: 1; overflow-y: auto; }
.navigation-group { margin-top: var(--sp-15); }
.navigation-group > p { color: var(--group-label); font-size: var(--fs-xs); padding: var(--sp-1); }
.navigation-item { position: relative; display: flex; align-items: center; gap: var(--sp-15); color: var(--menu-text); padding: var(--sp-15) var(--sp-1); border-radius: var(--radius-control); min-height: var(--control-height); font-size: var(--fs-sm); }
.navigation-item > :first-child { color: var(--menu-icon); width: var(--fs-icon); height: var(--fs-icon); flex-shrink: 0; }
/* 选中态：琥珀底 + 左侧 3px 琥珀条。只给条不给色块，颜色留给图标和文字 —— 三样一起上会糊。 */
.navigation-item.active { background: var(--primary-light); color: var(--text-title); font-weight: 600; }
.navigation-item.active > :first-child { color: var(--primary-ink); }
.navigation-item.active::before { content: ''; position: absolute; left: var(--sp-0); top: 50%; transform: translateY(-50%); width: 3px; height: var(--sp-3); border-radius: 0 999px 999px 0; background: var(--primary); }
.navigation-item:hover { background: var(--fill); text-decoration: none; }
.nav-count { margin-left: auto; color: var(--warning); font-size: var(--fs-xs); }
.sidebar-user { display: flex; align-items: center; gap: var(--sp-15); width: 100%; border: 0; background: transparent; color: var(--text-body); text-align: left; padding: var(--sp-2) var(--sp-05) var(--sp-0); border-top: 1px solid var(--line); }
.sidebar-user > :last-child { margin-left: auto; } .sidebar-user small { display: block; color: var(--text-muted); font-size: var(--fs-2xs); }
.user-avatar { display: grid; place-items: center; width: var(--control-height); height: var(--control-height); border-radius: var(--radius-sm); background: var(--fill); color: var(--text-secondary); flex-shrink: 0; font-size: var(--fs-sm); font-weight: 600; }
.application-body { margin-left: var(--sidebar-width); width: calc(100% - var(--sidebar-width)); min-width: 0; }
.application-header { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); padding: var(--sp-0) var(--sp-0) var(--sp-2); }
.breadcrumbs { display: flex; align-items: center; gap: var(--sp-1); min-width: 0; font-size: var(--fs-sm); white-space: nowrap; }
.breadcrumbs .breadcrumb-group { color: var(--text-muted); } .breadcrumbs > :last-child { color: var(--text-title); font-weight: 550; }
.breadcrumbs > :last-child { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.header-tools { display: flex; align-items: center; gap: var(--sp-1); min-width: 0; } .header-date { color: var(--text-secondary); font-size: var(--fs-xs); white-space: nowrap; }
.command-trigger { display: flex; align-items: center; gap: var(--sp-1); background: var(--fill); border: 1px solid var(--line); border-radius: var(--radius-control); padding: var(--sp-1) var(--sp-15); color: var(--text-muted); min-height: var(--control-height); font-size: var(--fs-xs); }
.command-trigger kbd { background: var(--card); border-radius: var(--radius-xs); padding: var(--sp-0) var(--sp-05); color: var(--text-muted); }
.application-content { padding: var(--sp-3) var(--sp-3) var(--sp-5); max-width: 1800px; margin: var(--sp-0) auto; }
.mobile-menu-button { display: none; } .mobile-navigation { display: grid; gap: var(--sp-1); margin-top: var(--sp-3); }
@media (max-width: 1050px) { .header-date, .command-trigger > span { display: none; } }
@media (max-width: 767px) {
  .sidebar-toggle { display: none; }
  .header-navigation { flex: 1; }
  .application-sidebar { display: none; }
  .application-body { margin-left: var(--sp-0); width: 100%; }
  .application-header { flex-wrap: wrap; padding: var(--sp-1) var(--sp-2); height: auto; min-height: 60px; }
  .mobile-menu-button { display: inline-flex; flex: 0 0 auto; }
  .application-content { padding: var(--sp-2); }
  .breadcrumbs { flex: 1 1 0; }
  .breadcrumbs > .breadcrumb-group, .breadcrumbs > [class*="iconify"] { display: none; }
  .header-tools { flex: 1 1 100%; justify-content: flex-end; flex-wrap: wrap; }
  .command-trigger { min-width: var(--control-height); padding-inline: var(--sp-0); justify-content: center; }
  .command-trigger kbd { display: none; }
}
</style>
