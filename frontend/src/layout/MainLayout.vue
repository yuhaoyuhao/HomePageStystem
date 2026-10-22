<template>
  <div class="application-shell">
    <a class="skip-link" href="#main-content">跳到页面内容</a>
    <!-- 顶栏是这套设计唯一的「壳」：品牌、文字导航、搜索、操作都在一行里。
         没有侧栏——省下的 248px 全部给数据，页面标题也就能回到内容区做真正的 h1。 -->
    <header class="application-topbar">
      <div class="brand-lockup-wrap">
        <BrandLogo :name="companyName" compact />
      </div>
      <nav class="topbar-nav" aria-label="主导航">
        <RouterLink
          v-for="page in primaryNav"
          :key="page.path"
          :to="page.path"
          class="topbar-nav-item"
          :class="{ active: activeMenu === page.path }"
          :aria-current="activeMenu === page.path ? 'page' : undefined"
        >
          {{ page.title }}
        </RouterLink>
        <UDropdownMenu v-if="overflowNav.length" :items="overflowMenu">
          <button
            type="button"
            class="topbar-nav-item topbar-more"
            :class="{ active: overflowNav.some((page) => page.path === activeMenu) }"
            aria-label="更多页面"
          >
            更多<span v-if="openRepairs" class="nav-count">{{ openRepairs }}</span>
            <UIcon name="i-lucide-chevron-down" />
          </button>
        </UDropdownMenu>
      </nav>
      <!-- 手机：10 个入口在 390px 宽里怎么排都要折三行，把首屏压掉一小块，
           排出来还像一堵字墙。改成顶栏一行 + 侧滑菜单，入口一个不少。 -->
      <button type="button" class="topbar-menu-trigger" aria-label="打开导航菜单" @click="mobileNavOpen = true">
        <UIcon name="i-lucide-menu" />
      </button>
      <div class="topbar-tools">
        <button class="command-trigger" type="button" aria-label="搜索页面与命令" @click="palette?.open()">
          <UIcon name="i-lucide-search" /><span>搜索页面与命令</span><kbd>{{ isMac ? '⌘' : 'Ctrl' }} K</kbd>
        </button>
        <UButton color="neutral" variant="ghost" :icon="isDark ? 'i-lucide-sun' : 'i-lucide-moon'" :aria-label="isDark ? '切换浅色模式' : '切换暗色模式'" @click="toggleTheme" />
        <UButton color="neutral" variant="ghost" :aria-label="'切换字号，当前' + appStore.label" @click="appStore.cycle()">{{ appStore.label }}</UButton>
        <UDropdownMenu :items="userMenu">
          <button class="topbar-user" type="button" :aria-label="'账号菜单，' + (userStore.user?.real_name || '用户')">
            <span class="user-avatar">{{ avatarText }}</span>
          </button>
        </UDropdownMenu>
      </div>
    </header>
    <div class="application-body">
      <main id="main-content" class="application-content" tabindex="-1">
        <div v-if="forcePwd || userStore.mustChangePassword" class="application-header">
          <nav class="breadcrumbs" aria-label="当前位置"><span class="breadcrumb-group">{{ currentGroup }}</span><UIcon name="i-lucide-chevron-right" /><span>{{ route.meta.title }}</span></nav>
        </div>
        <RouterView v-else />
      </main>
    </div>
    <CommandPalette ref="palette" />
    <DialogPanel v-model="mobileNavOpen" title="导航" drawer width="19rem" description="选择一个页面">
      <nav class="mobile-nav" aria-label="全部页面">
        <template v-for="group in mobileNavGroups" :key="group.key">
          <p class="mobile-nav-group">{{ group.name }}</p>
          <button
            v-for="page in group.pages"
            :key="page.path"
            type="button"
            class="mobile-nav-item"
            :class="{ active: activeMenu === page.path }"
            :aria-current="activeMenu === page.path ? 'page' : undefined"
            @click="goMobile(page.path)"
          >
            <UIcon :name="page.icon" />
            <span>{{ page.title }}</span>
          </button>
        </template>
      </nav>
    </DialogPanel>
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
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useUserStore } from '../stores/user'
import { useAppStore } from '../stores/app'
import { useMetaStore } from '../stores/meta'
import { changePassword, listRepairs } from '../api'
import { applyThemeColor } from '../utils/theme'
import { NAV_GROUPS, PAGES } from '../utils/commands'
import { confirmAction, notify } from '../services/feedback'
import BrandLogo from '../components/ui/BrandLogo.vue'
import DialogPanel from '../components/ui/DialogPanel.vue'
import CommandPalette from '../components/CommandPalette.vue'
const route = useRoute(), router = useRouter(), userStore = useUserStore(), appStore = useAppStore(), meta = useMetaStore()
const palette = ref(null)
const isMac = /Mac|iPhone|iPad/.test(navigator.platform)
const visiblePages = computed(() => PAGES.filter(page => !page.adminOnly || userStore.isAdmin))
// 常驻顶栏的入口：每天都会点的那几个。其余（报修/报表/设置）进「更多」，
// 顶栏才能在 1280 宽度下保持单行 60px —— 换行会把内容区顶下去，裁字会让人找不到入口。
const PRIMARY_PATHS = ['/dashboard', '/monthly', '/board', '/rooms', '/tenants', '/leases', '/bills', '/meters', '/repairs']
// 「更多」只留看全局与低频的两项；其余是每天要走的路，不该藏进二级菜单。
const primaryNav = computed(() => visiblePages.value.filter((page) => PRIMARY_PATHS.includes(page.path)))
const overflowNav = computed(() => visiblePages.value.filter((page) => !PRIMARY_PATHS.includes(page.path)))
const overflowMenu = computed(() => [overflowNav.value.map((page) => ({
  label: page.title,
  icon: page.icon,
  onSelect: () => router.push(page.path),
}))])
const activeMenu = computed(() => '/' + route.path.split('/')[1])
// 手机侧的滑出菜单：全部页面按分组列出，一个入口都不藏
const mobileNavOpen = ref(false)
const mobileNavGroups = computed(() => NAV_GROUPS
  .map((group) => ({ key: group.key, name: group.name, pages: visiblePages.value.filter((page) => page.group === group.key) }))
  .filter((group) => group.pages.length))
function goMobile(path) { mobileNavOpen.value = false; router.push(path) }
const currentGroup = computed(() => NAV_GROUPS.find(group => group.key === PAGES.find(page => page.path === activeMenu.value)?.group)?.name || '总览')
const avatarText = computed(() => (userStore.user?.real_name || '用').slice(0,1))
const userMenu = computed(() => [[
  { label: '修改密码', icon: 'i-lucide-key-round', onSelect: () => onCommand('password') },
  { label: '退出登录', icon: 'i-lucide-log-out', onSelect: () => onCommand('logout') },
]])
const companyName = computed(() => !meta.companyName || meta.companyName === '平房租房管理系统' ? '平房账房' : meta.companyName)
const openRepairs = ref(0)
let badgeVersion = 0, disposed = false
async function loadRepairBadge() {
  if (userStore.mustChangePassword) return
  const version = ++badgeVersion
  try { const data = await listRepairs({ status: 'open', page: 1, page_size: 1 }, { silent: true }); if (!disposed && version === badgeVersion) openRepairs.value = data.total || 0 } catch {}
}
const pwdVisible = ref(false), pwdLoading = ref(false), forcePwd = ref(false)
const pwdForm = reactive({ old_password: '', new_password: '', confirm: '' })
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
function openForcePassword() { forcePwd.value = true; Object.assign(pwdForm, { old_password: '', new_password: '', confirm: '' }); pwdVisible.value = true }
async function onCommand(command) {
  if (command === 'password') { forcePwd.value = userStore.mustChangePassword; Object.assign(pwdForm, { old_password: '', new_password: '', confirm: '' }); pwdVisible.value = true }
  if (command === 'logout' && await confirmAction('确定退出登录吗？', { title: '退出登录' })) { userStore.logout(); meta.reset(); router.push('/login') }
}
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
.application-shell { min-height: 100dvh; }

/* 顶栏：60px，白底，一条发丝下边线，吸顶 */
.application-topbar {
  position: sticky; inset-block-start: var(--sp-0); z-index: 9;
  display: flex; flex-wrap: nowrap; align-items: center; gap: var(--sp-4);
  height: 60px; padding: var(--sp-0) var(--sp-5);
  background: var(--card); border-bottom: 1px solid var(--border);
}
.brand-lockup-wrap { flex-shrink: 0; display: flex; align-items: center; }
/* 导航放不下时整排换行，不靠裁切：被裁掉的导航项等于入口消失，
   而 overflow:clip 还会把贴着边的焦点环切掉半截（环外扩 5px，clip-margin 只有 4px）。
   flex-wrap 让空间不足时换行，overflow:visible 让焦点环完整。 */
.topbar-nav { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-05); min-width: 0; flex: 1 1 auto; overflow: visible; }
.topbar-nav-item { display: inline-flex; align-items: center; gap: var(--sp-05); flex-shrink: 0; padding: var(--sp-1) var(--sp-15); border-radius: var(--radius-control); color: var(--text-muted); font-size: var(--fs-md); white-space: nowrap; line-height: 1.2; }
.topbar-nav-item:hover { background: var(--fill); color: var(--text-body); text-decoration: none; }
/* 选中项是墨绿实底白字：这是全站唯一「整块上色」的导航元素，位置固定所以不会到处抢注意力 */
.topbar-nav-item.active { background: var(--primary); color: var(--on-primary); font-weight: 600; }
.topbar-nav-item.active .nav-count { color: var(--on-primary); opacity: .8; }
.topbar-more { gap: var(--sp-05); }
.topbar-more :deep(svg) { width: 14px; height: 14px; opacity: .6; }
.nav-count { color: var(--warning); font-size: var(--fs-xs); font-variant-numeric: tabular-nums; }
.topbar-tools { display: flex; align-items: center; gap: var(--sp-1); flex: 0 0 auto; }
.command-trigger { display: flex; align-items: center; gap: var(--sp-1); height: var(--control-height); padding: var(--sp-0) var(--sp-15); border: 1px solid var(--border); border-radius: var(--radius-control); background: var(--fill); color: var(--text-muted); font-size: var(--fs-md); flex-shrink: 0; white-space: nowrap; }
.command-trigger kbd { margin-inline-start: var(--sp-2); padding: var(--sp-0) var(--sp-05); border: 1px solid var(--border); border-radius: var(--radius-xs); background: var(--card); color: var(--text-muted); font-size: var(--fs-2xs); white-space: nowrap; }
.topbar-user { display: grid; place-items: center; border: 0; background: transparent; padding: var(--sp-0); }
.user-avatar { display: grid; place-items: center; width: var(--control-height); height: var(--control-height); border-radius: 50%; background: var(--primary); color: var(--on-primary); font-size: var(--fs-sm); font-weight: 600; }

.application-body { min-width: 0; }
.application-content { padding: var(--sp-3) var(--sp-5) var(--sp-6); max-width: var(--content-max-width); margin: var(--sp-0) auto; }
.application-header { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); padding: var(--sp-0) var(--sp-0) var(--sp-2); }
.breadcrumbs { display: flex; align-items: center; gap: var(--sp-1); min-width: 0; font-size: var(--fs-md); white-space: nowrap; }
.breadcrumbs .breadcrumb-group { color: var(--text-muted); }
.breadcrumbs > :last-child { color: var(--text-title); font-weight: 600; min-width: 0; overflow: hidden; text-overflow: ellipsis; }

@media (max-width: 1400px) {
  .command-trigger > span, .command-trigger kbd { display: none; }
  .command-trigger { padding: var(--sp-0); width: var(--control-height); justify-content: center; }
  .topbar-nav-item { padding: var(--sp-1) var(--sp-1); }
  .application-topbar { gap: var(--sp-2); padding: var(--sp-0) var(--sp-3); }
}
@media (max-width: 1100px) {
  /* 9 个入口在窄屏无论如何放不进一行：让顶栏变成「品牌+工具一行、导航一行」，
     导航自己再折行。被裁掉的入口等于入口消失，这一点不能让。 */
  .application-topbar { height: auto; min-height: 60px; flex-wrap: wrap; gap: var(--sp-1) var(--sp-2); padding: var(--sp-1) var(--sp-3); }
  .topbar-nav { order: 3; flex: 1 1 100%; flex-wrap: wrap; row-gap: var(--sp-05); overflow: visible; }
  .topbar-tools { margin-inline-start: auto; }
}
/* 菜单按钮只在手机出现；桌面上顶栏就是导航本身，不需要第二个入口。
   （这条基础规则必须在下面的媒体查询之前——同特异性下后出现者生效，
   写反了按钮在手机上也不会显示。） */
.topbar-menu-trigger { display: none; align-items: center; justify-content: center; width: var(--control-height); height: var(--control-height); border-radius: var(--radius-control); color: var(--text-secondary); }
.topbar-menu-trigger:hover { background: var(--fill-hover); color: var(--text-title); }
/* 滑出菜单：分组标题 + 图标入口，和命令面板是同一套页面来源（utils/commands.js 的 PAGES） */
.mobile-nav { display: grid; gap: var(--sp-05); }
.mobile-nav-group { margin: var(--sp-1) 0 var(--sp-05); font-size: var(--fs-xs); color: var(--text-muted); }
.mobile-nav-group:first-child { margin-top: 0; }
.mobile-nav-item { display: flex; align-items: center; gap: var(--sp-1); width: 100%; padding: var(--sp-1); border-radius: var(--radius-control); font-size: var(--fs-md); color: var(--text-body); text-align: start; }
.mobile-nav-item:hover { background: var(--fill-hover); }
.mobile-nav-item.active { background: var(--primary-soft); color: var(--primary-ink); font-weight: 600; }
@media (max-width: 767px) {
  .application-topbar { padding: var(--sp-1) var(--sp-2); }
  /* 10 个入口在 390px 里怎么排都要折三行：折行之后排出来像一堵字墙，
     还把首屏压掉一小块。手机上改成顶栏一行 + 侧滑菜单，入口一个不少。 */
  .topbar-nav { display: none; }
  .topbar-menu-trigger { display: inline-flex; }
  .topbar-tools { gap: var(--sp-05); }
  .application-content { padding: var(--sp-2) var(--sp-2) var(--sp-5); }
}
</style>
