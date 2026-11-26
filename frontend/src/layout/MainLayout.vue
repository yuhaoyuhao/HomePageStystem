<template>
  <div class="application-shell">
    <a class="skip-link" href="#main-content">跳到页面内容</a>

    <!-- 侧栏是这套设计的壳：品牌、搜索、分组导航、底部行动卡与用户行都在这里。
         主区只留面包屑与工具，标题回到内容区做真正的 h1。 -->
    <aside class="app-sidebar" aria-label="主导航">
      <div class="sidebar-brand">
        <BrandLogo :name="companyName" compact />
      </div>

      <button class="sidebar-search" type="button" aria-label="找房间、租客、账单" @click="palette?.open()">
        <UIcon name="i-lucide-search" />
        <span>找房间、租客、账单</span>
        <kbd>{{ isMac ? '⌘' : 'Ctrl' }} K</kbd>
      </button>

      <nav class="sidebar-nav" aria-label="页面">
        <template v-for="group in navGroups" :key="group.key">
          <p class="sidebar-group">{{ group.name }}</p>
          <RouterLink
            v-for="page in group.pages"
            :key="page.path"
            :to="page.path"
            class="sidebar-item"
            :class="{ active: activeMenu === page.path }"
            :aria-current="activeMenu === page.path ? 'page' : undefined"
          >
            <UIcon :name="page.icon" class="sidebar-icon" />
            <span>{{ page.title }}</span>
            <span v-if="page.path === '/repairs' && openRepairs" class="sidebar-count" :aria-label="`${openRepairs} 项报修没办完`">{{ openRepairs }}</span>
          </RouterLink>
        </template>
      </nav>

      <div class="sidebar-foot">
        <section v-if="activeMenu !== '/monthly'" class="sidebar-promo">
          <p class="sidebar-promo-title">本月要做的事</p>
          <p class="sidebar-promo-copy">按抄表 → 出账 → 收租的顺序，把这个月走完。</p>
          <RouterLink to="/monthly" class="sidebar-promo-btn">看本月进度</RouterLink>
        </section>

        <UDropdownMenu :items="userMenu">
          <button class="sidebar-account" type="button" :aria-label="'账号菜单，' + (userStore.user?.real_name || '用户')">
            <span class="user-avatar">{{ avatarText }}</span>
            <span class="sidebar-account-text">
              <span class="sidebar-account-name">{{ userStore.user?.real_name || '用户' }}</span>
              <span class="sidebar-account-role">{{ roleLabel }}</span>
            </span>
            <UIcon name="i-lucide-chevron-right" class="sidebar-account-caret" />
          </button>
        </UDropdownMenu>
      </div>
    </aside>

    <div class="application-main">
      <header class="app-topbar">
        <button type="button" class="topbar-menu-trigger" aria-label="打开导航菜单" @click="mobileNavOpen = true">
          <UIcon name="i-lucide-menu" />
        </button>
        <nav class="breadcrumbs" aria-label="当前位置">
          <span class="breadcrumb-group">{{ currentGroup }}</span>
          <UIcon name="i-lucide-chevron-right" />
          <span>{{ route.meta.title }}</span>
        </nav>
        <div class="topbar-tools">
          <!-- 搜索入口：窄屏侧栏收起，命令面板就只剩键盘快捷键了，
               手机上没有 ⌘K 可按。桌面侧栏已有搜索框，这个按钮只在窄屏出现。 -->
          <button type="button" class="topbar-search-trigger" aria-label="找房间、租客、账单" @click="palette?.open()">
            <UIcon name="i-lucide-search" />
          </button>
          <UButton color="neutral" variant="ghost" :icon="isDark ? 'i-lucide-sun' : 'i-lucide-moon'" :aria-label="isDark ? '换成浅色' : '换成暗色'" @click="toggleTheme"><template v-if="appStore.simpleHome">{{ isDark ? '换成浅色' : '换成暗色' }}</template></UButton>
          <!-- 字号是一个菜单，列出四档并勾上当前档：以前点一下循环一档，从「最大」一下跳到最小 -->
          <UDropdownMenu :items="fontMenu">
            <UButton color="neutral" variant="ghost" trailing-icon="i-lucide-chevron-down" :aria-label="'字号，现在是' + appStore.label" data-test="font-menu"><span><span class="wide-only">字号 · </span>{{ appStore.label }}</span></UButton>
          </UDropdownMenu>
          <UButton color="neutral" variant="outline" :aria-pressed="appStore.simpleHome" data-test="simple-mode-toggle" @click="toggleSimple"><span><span class="wide-only">{{ appStore.simpleHome ? '回到' : '切到' }}</span>{{ appStore.simpleHome ? '完整模式' : '简洁模式' }}</span></UButton>
        </div>
      </header>

      <nav v-if="appStore.simpleHome && !userStore.mustChangePassword" class="simple-shortcuts" aria-label="常用操作">
        <RouterLink to="/dashboard">回首页</RouterLink>
        <RouterLink to="/meters">抄表</RouterLink>
        <!-- 收房租去「本月要做的事」：那里每户一个「收款」，点了就收；看板是找房间用的 -->
        <RouterLink to="/monthly">收房租</RouterLink>
        <RouterLink to="/board">找房间</RouterLink>
      </nav>

      <main id="main-content" ref="mainEl" class="application-content" tabindex="-1">
        <div v-if="forcePwd || userStore.mustChangePassword" class="application-header">
          <nav class="breadcrumbs" aria-label="当前位置"><span class="breadcrumb-group">{{ currentGroup }}</span><UIcon name="i-lucide-chevron-right" /><span>{{ route.meta.title }}</span></nav>
        </div>
        <RouterView v-else />
      </main>
    </div>

    <CommandPalette ref="palette" />
    <DialogPanel v-model="mobileNavOpen" title="导航" drawer side="left" width="19rem" description="选择一个页面">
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
            <span v-if="page.path === '/repairs' && openRepairs" class="sidebar-count" :aria-label="`${openRepairs} 项报修没办完`">{{ openRepairs }}</span>
          </button>
        </template>
      </nav>
      <!-- 账号操作跟着导航一起进抽屉：侧栏在窄屏是收起的，
           账号菜单挂在侧栏底部，窄屏就完全够不着（没有第二个登出入口）。 -->
      <div class="mobile-nav-account">
        <UDropdownMenu :items="userMenu">
          <button class="mobile-nav-account-btn" type="button">
            <span class="user-avatar">{{ avatarText }}</span>
            <span class="mobile-nav-account-text">
              <span class="mobile-nav-account-name">{{ userStore.user?.real_name || '用户' }}</span>
              <span class="mobile-nav-account-role">{{ roleLabel }}</span>
            </span>
          </button>
        </UDropdownMenu>
      </div>
    </DialogPanel>
    <DialogPanel v-model="pwdVisible" :title="forcePwd ? '请先修改初始密码' : '修改密码'" :closable="!forcePwd" :busy="pwdLoading" width="32rem">
      <p v-if="forcePwd" class="force-pwd-note">为了账号安全，初始密码要换成你自己的密码，换好就能用了。</p>
      <form id="pwd-form" class="detail-list" @submit.prevent="submitPassword">
        <UFormField :label="forcePwd ? '初始密码（刚才登录用的那个）' : '原密码'" name="old_password" :error="pwdErrors.old_password || undefined"><UInput v-model="pwdForm.old_password" name="old_password" type="password" autocomplete="current-password" class="w-full" /></UFormField>
        <UFormField label="新密码" name="new_password" :error="pwdErrors.new_password || undefined" :hint="pwdErrors.new_password ? undefined : '至少 8 位'"><UInput v-model="pwdForm.new_password" name="new_password" type="password" autocomplete="new-password" class="w-full" /></UFormField>
        <UFormField label="再输一遍新密码" name="confirm" :error="pwdErrors.confirm || undefined"><UInput v-model="pwdForm.confirm" name="confirm" type="password" autocomplete="new-password" class="w-full" /></UFormField>
        <!-- 表单里有了提交按钮，在任一密码框按回车就能保存 -->
        <button type="submit" hidden aria-hidden="true" tabindex="-1" />
      </form>
      <template #footer><UButton color="neutral" variant="outline" :disabled="pwdLoading" @click="forcePwd ? onCommand('logout') : pwdVisible = false">{{ forcePwd ? '退出登录' : '取消' }}</UButton><UButton type="submit" form="pwd-form" :loading="pwdLoading">保存密码</UButton></template>
    </DialogPanel>
  </div>
</template>
<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useUserStore } from '../stores/user'
import { useAppStore } from '../stores/app'
import { useMetaStore } from '../stores/meta'
import { changePassword, listRepairs } from '../api'
import { applyThemeColor } from '../utils/theme'
import { changeAppearance } from '../utils/motion'
import { NAV_GROUPS, PAGES } from '../utils/commands'
import { confirmAction, notify } from '../services/feedback'
import BrandLogo from '../components/ui/BrandLogo.vue'
import DialogPanel from '../components/ui/DialogPanel.vue'
import CommandPalette from '../components/CommandPalette.vue'
const route = useRoute(), router = useRouter(), userStore = useUserStore(), appStore = useAppStore(), meta = useMetaStore()
const palette = ref(null)
// 换页时主区重放一次入场（样式在 index.css 的 .route-enter）。只看命中的路由记录：
// 筛选、翻页改的是查询参数，同一页换一条记录改的是路径参数（记录仍是 /rooms/:id），
// 都不算换页，不该闪一下。首次进入不放——首屏有自己的入场节奏。
const mainEl = ref(null)
watch(() => route.matched[route.matched.length - 1]?.path, () => {
  const el = mainEl.value
  if (!el) return
  el.classList.remove('route-enter')
  void el.offsetWidth // 读一次布局，浏览器才会把「移除再加回」当成两次变化，动画才会重放
  el.classList.add('route-enter')
}, { flush: 'post' })
const isMac = /Mac|iPhone|iPad/.test(navigator.platform)
const visiblePages = computed(() => PAGES.filter(page => !page.adminOnly || userStore.isAdmin))
const activeMenu = computed(() => '/' + route.path.split('/')[1])
// 分组导航的唯一所有者：侧栏与窄屏抽屉用同一份数据，
// 否则两处各算一遍，改分组时必有一处漏掉（ADR-0008：规则只有一个所有者）。
const navGroups = computed(() => NAV_GROUPS.map((group) => ({
  key: group.key,
  name: group.name,
  pages: visiblePages.value.filter((page) => page.group === group.key),
})).filter((group) => group.pages.length))
// 只写角色：以前写死「· 平房一院」，几个院的房东会以为自己只能管一院
const roleLabel = computed(() => (userStore.isAdmin ? '管理员' : '房管员'))
// 手机侧的滑出菜单：全部页面按分组列出，一个入口都不藏（数据同 navGroups）
const mobileNavOpen = ref(false)
const mobileNavGroups = computed(() => navGroups.value)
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
const pwdErrors = reactive({ old_password: '', new_password: '', confirm: '' })
const resetPwd = () => {
  Object.assign(pwdForm, { old_password: '', new_password: '', confirm: '' })
  Object.assign(pwdErrors, { old_password: '', new_password: '', confirm: '' })
}
// 改哪一格就清掉哪一格的错误提示
watch(() => ({ ...pwdForm }), (now, before) => {
  for (const key of Object.keys(pwdErrors)) if (now[key] !== before?.[key]) pwdErrors[key] = ''
})
const fontMenu = computed(() => [appStore.tiers.map((tier) => ({
  label: appStore.labels[tier], type: 'checkbox', checked: appStore.font === tier,
  onSelect: () => changeAppearance(() => appStore.set(tier)),
}))])
const isDark = ref(document.documentElement.classList.contains('dark'))
// 主题、字号、简洁模式都是「整页换外观」：交叉淡化过去（utils/motion 的 changeAppearance）
function toggleTheme() {
  changeAppearance(() => {
    const dark = document.documentElement.classList.toggle('dark'); isDark.value = dark
    localStorage.setItem('theme', dark ? 'dark' : 'light'); applyThemeColor(dark)
    window.dispatchEvent(new CustomEvent('app:theme'))
  })
}
const toggleSimple = () => changeAppearance(() => appStore.setSimpleHome(!appStore.simpleHome))
function openForcePassword() { forcePwd.value = true; resetPwd(); pwdVisible.value = true }
async function onCommand(command) {
  if (command === 'password') { forcePwd.value = userStore.mustChangePassword; resetPwd(); pwdVisible.value = true }
  // 后端登出会让这个账号在所有设备上一起失效（auth.logout），先说清楚，别让另一台电脑上的人莫名被踢
  if (command === 'logout' && await confirmAction('退出后，这个账号在其他手机、电脑上也会一起退出，需要重新登录。', { title: '退出登录', confirmLabel: '退出登录', cancelLabel: '不退出' })) { userStore.logout(); meta.reset(); router.push('/login') }
}
// 错误写在对应的框下面，焦点落过去（与登录页同一种做法），不再弹一条提示让人自己找是哪一格
async function failPwd(field, message) {
  pwdErrors[field] = message
  await nextTick()
  document.querySelector(`#pwd-form input[name="${field}"]`)?.focus()
}
async function submitPassword() {
  if (pwdLoading.value) return
  if (!pwdForm.old_password) return failPwd('old_password', forcePwd.value ? '请输入刚才登录用的初始密码' : '请输入原密码')
  if (pwdForm.new_password.length < 8) return failPwd('new_password', '新密码至少 8 位')
  if (pwdForm.new_password === pwdForm.old_password) return failPwd('new_password', '新密码不能和原来的一样')
  if (pwdForm.new_password !== pwdForm.confirm) return failPwd('confirm', '两次输入的新密码不一样')
  pwdLoading.value = true
  try {
    const data = await changePassword({ old_password: pwdForm.old_password, new_password: pwdForm.new_password }, { silent: true })
    userStore.setAuth(data.access_token, userStore.user, data.refresh_token); userStore.passwordChanged()
    pwdVisible.value = false; forcePwd.value = false; notify.success('密码已修改'); meta.ensure(); loadRepairBadge()
  } catch (error) {
    // 原密码不对是最常见的失败，写在原密码框下；其余原因也写在那里，不弹常驻红条
    failPwd('old_password', error?.userMessage || '修改失败，请重试')
  } finally { pwdLoading.value = false }
}
// 手机上把页面放在后台，第二天再打开：报修角标跟着更新（页面没有重新挂载）
let lastBadgeAt = Date.now()
function onVisible() {
  if (document.visibilityState !== 'visible' || Date.now() - lastBadgeAt < 5 * 60 * 1000) return
  lastBadgeAt = Date.now()
  loadRepairBadge()
}
onMounted(() => {
  if (userStore.mustChangePassword) openForcePassword()
  else { meta.ensure(); loadRepairBadge() }
  window.addEventListener('app:force-password', openForcePassword)
  window.addEventListener('app:repairs-changed', loadRepairBadge)
  document.addEventListener('visibilitychange', onVisible)
})
onBeforeUnmount(() => { disposed = true; ++badgeVersion; window.removeEventListener('app:force-password', openForcePassword); window.removeEventListener('app:repairs-changed', loadRepairBadge); document.removeEventListener('visibilitychange', onVisible) })
</script>
<style scoped>
.force-pwd-note { margin-bottom: var(--sp-2); padding: var(--sp-1) var(--sp-15); border: 1px solid var(--warning-border); border-radius: var(--radius-control); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-sm); line-height: 1.5; }
.mobile-nav-item .sidebar-count { margin-inline-start: auto; }
.skip-link { position: fixed; inset-block-start: var(--sp-2); inset-inline-start: var(--sp-2); z-index: var(--z-toast); padding: var(--sp-1) var(--sp-2); border-radius: var(--radius-control); background: var(--card); box-shadow: var(--shadow-hover); transform: translateY(calc(-100% - var(--sp-4))); }
.skip-link:focus { transform: translateY(0); }

/* 壳：左侧栏 300px + 主区。侧栏常驻，不折叠成图标条——
   这套产品的导航只有 11 项，收起来省下的宽度换不回一次误点。 */
.application-shell { display: flex; min-height: 100dvh; background: var(--bg); }

.app-sidebar {
  width: var(--sidebar-width); flex: none;
  position: sticky; inset-block-start: var(--sp-0); height: 100dvh;
  display: flex; flex-direction: column;
  padding: var(--sp-2) var(--sp-2) var(--sp-15);
  background: var(--card); border-inline-end: 1px solid var(--line);
}

.sidebar-brand { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-1); padding: var(--sp-0) var(--sp-05); }

.sidebar-search { display: flex; align-items: center; gap: var(--sp-1); height: 40px; margin-top: var(--sp-25); padding: var(--sp-0) var(--sp-15); background: var(--card); border: 1px solid var(--border); border-radius: var(--radius-control); color: var(--text-muted); font-size: var(--fs-sm); text-align: start; }
.sidebar-search:hover { border-color: var(--primary-soft); }
.sidebar-search span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sidebar-search kbd { flex: none; padding: var(--sp-0) var(--sp-05); border: 1px solid var(--line); border-radius: var(--radius-xs); background: var(--fill); color: var(--text-muted); font-size: var(--fs-2xs); }

.sidebar-nav { flex: 1; min-height: 0; overflow-y: auto; margin-top: var(--sp-1); padding-bottom: var(--sp-1); }
.sidebar-group { margin: var(--sp-25) var(--sp-15) var(--sp-1); font-size: var(--fs-2xs); font-weight: 500; letter-spacing: .04em; color: var(--text-muted); }
.sidebar-group:first-child { margin-top: var(--sp-1); }
.sidebar-item { display: flex; align-items: center; gap: var(--sp-15); height: 42px; margin-bottom: var(--sp-0); padding: var(--sp-0) var(--sp-15); border: 1px solid transparent; border-radius: var(--radius-control); color: var(--text-body); font-size: var(--fs-md); }
.sidebar-item:hover { background: var(--fill); color: var(--text-title); text-decoration: none; }
/* 选中项是浅色底 + 一条边线。侧栏本身是白的，所以边线要够得着：
   --border 在白底上只有 1.24:1，选中与否基本读不出来。改用 --text-muted 的边
   （白底 5.36:1）配浅灰底，既符合「颜色只表示状态」——选中不是状态色——
   又能让「我在哪个页面」达到 WCAG 1.4.11 对非文字元素要求的 3:1。 */
.sidebar-item.active { background: var(--fill); border-color: var(--text-muted); color: var(--text-title); font-weight: 650; }
.sidebar-icon { width: 18px; height: 18px; flex: none; color: var(--text-muted); }
.sidebar-item.active .sidebar-icon { color: var(--text-title); }
.sidebar-count { margin-inline-start: auto; padding: var(--sp-0) var(--sp-05); border-radius: var(--radius-xs); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-2xs); font-variant-numeric: tabular-nums; }

.sidebar-foot { margin-top: auto; padding-top: var(--sp-15); }
.sidebar-promo { padding: var(--sp-2) var(--sp-2) var(--sp-15); border-radius: var(--radius); background: var(--primary); color: var(--on-primary); }
.sidebar-promo-title { font-size: var(--fs-md); font-weight: 650; letter-spacing: -.01em; }
.sidebar-promo-copy { margin-top: var(--sp-05); font-size: var(--fs-2xs); line-height: 1.65; opacity: .9; }
.sidebar-promo-btn { display: block; margin-top: var(--sp-15); height: 34px; line-height: 34px; text-align: center; border-radius: var(--radius-sm); background: var(--card); color: var(--primary-ink); font-size: var(--fs-sm); font-weight: 650; }
.sidebar-promo-btn:hover { text-decoration: none; background: var(--fill); }

.sidebar-account { display: flex; align-items: center; gap: var(--sp-1); width: 100%; margin-top: var(--sp-1); padding: var(--sp-1) var(--sp-05); border: 0; border-radius: var(--radius-control); background: transparent; text-align: start; }
.sidebar-account:hover { background: var(--fill); }
.user-avatar { display: grid; place-items: center; width: 36px; height: 36px; flex: none; border-radius: 50%; background: var(--success-soft); color: var(--primary-ink); font-size: var(--fs-sm); font-weight: 650; }
.sidebar-account-text { min-width: 0; flex: 1; }
.sidebar-account-name { display: block; font-size: var(--fs-sm); font-weight: 650; color: var(--text-title); }
.sidebar-account-role { display: block; font-size: var(--fs-2xs); color: var(--text-muted); }
.sidebar-account-caret { color: var(--text-muted); flex: none; }

/* 主区：面包屑条 + 内容 */
.application-main { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.app-topbar { position: sticky; inset-block-start: var(--sp-0); z-index: 9; display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); height: 56px; padding: var(--sp-0) var(--sp-4); background: var(--bg); border-bottom: 1px solid var(--line); }
.topbar-tools { display: flex; align-items: center; gap: var(--sp-05); flex: 0 0 auto; }
/* 顶栏的搜索入口只在窄屏出现：桌面侧栏已经有搜索框，两个入口重复反而多一个图标 */
.topbar-search-trigger { display: none; align-items: center; justify-content: center; width: var(--control-height); height: var(--control-height); border-radius: var(--radius-control); color: var(--text-secondary); }
.topbar-search-trigger:hover { background: var(--fill-hover); color: var(--text-title); }
.breadcrumbs { display: flex; align-items: center; gap: var(--sp-05); min-width: 0; font-size: var(--fs-sm); white-space: nowrap; }
.breadcrumbs .breadcrumb-group { color: var(--text-muted); }
.breadcrumbs > :last-child { color: var(--text-title); font-weight: 600; min-width: 0; overflow: hidden; text-overflow: ellipsis; }

.application-content { padding: var(--sp-3) var(--sp-4) var(--sp-6); max-width: var(--content-max-width); margin: var(--sp-0) auto; width: 100%; }
.application-header { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); padding: var(--sp-0) var(--sp-0) var(--sp-2); }

/* 滑出菜单（窄屏用） */
.mobile-nav { display: grid; gap: var(--sp-05); }
.mobile-nav-group { margin: var(--sp-1) 0 var(--sp-05); font-size: var(--fs-xs); color: var(--text-muted); }
.mobile-nav-group:first-child { margin-top: 0; }
.mobile-nav-item { display: flex; align-items: center; gap: var(--sp-1); width: 100%; padding: var(--sp-1); border-radius: var(--radius-control); font-size: var(--fs-md); color: var(--text-body); text-align: start; }
.mobile-nav-item:hover { background: var(--fill-hover); }
.mobile-nav-item.active { background: var(--primary-soft); color: var(--primary-ink); font-weight: 600; }

/* 抽屉里的账号区：窄屏时侧栏收起，账号菜单挂侧栏底部就够不着了 */
.mobile-nav-account { margin-top: var(--sp-3); padding-top: var(--sp-2); border-top: 1px solid var(--line); }
.mobile-nav-account-btn { display: flex; align-items: center; gap: var(--sp-1); width: 100%; padding: var(--sp-1); border-radius: var(--radius-control); text-align: start; }
.mobile-nav-account-btn:hover { background: var(--fill-hover); }
.mobile-nav-account-text { min-width: 0; }
.mobile-nav-account-name { display: block; font-size: var(--fs-sm); font-weight: 650; color: var(--text-title); }
.mobile-nav-account-role { display: block; font-size: var(--fs-2xs); color: var(--text-muted); }

.topbar-menu-trigger { display: none; align-items: center; justify-content: center; width: var(--control-height); height: var(--control-height); border-radius: var(--radius-control); color: var(--text-secondary); }
.topbar-menu-trigger:hover { background: var(--fill-hover); color: var(--text-title); }

.simple-shortcuts { display: flex; flex-wrap: wrap; gap: var(--sp-1); padding: var(--sp-15) var(--sp-4); border-bottom: 1px solid var(--line); background: var(--card); }
.simple-shortcuts a { display: flex; align-items: center; justify-content: center; min-height: var(--control-height); padding: var(--sp-1) var(--sp-15); border: 1px solid var(--border); border-radius: var(--radius-control); font-weight: 600; }
:global(html.simple-mode .app-topbar) { height: auto; min-height: 56px; flex-wrap: wrap; padding-block: var(--sp-1); }
:global(html.simple-mode .breadcrumbs) { flex: 1; }
:global(html.simple-mode .sidebar-item) { height: auto; min-height: var(--control-height); }
:global(html.simple-mode .sidebar-search) { height: auto; min-height: var(--control-height); }

@media (max-width: 1180px) {
  .app-sidebar { width: 248px; }
}
@media (max-width: 1023px) {
  /* 平板：侧栏收起，导航进抽屉，顶栏出现菜单按钮 */
  .app-sidebar { display: none; }
  .topbar-menu-trigger { display: inline-flex; }
  /* 侧栏的搜索框也一起收起了，命令面板的入口得留在顶栏 */
  .topbar-search-trigger { display: inline-flex; }
  .app-topbar { justify-content: flex-start; gap: var(--sp-1); }
  .topbar-tools { margin-inline-start: auto; }
}
@media (max-width: 767px) {
  /* 手机顶栏放不下整句：只留「大字」「简洁模式」，页面标题不被挤成一个字 */
  .wide-only { display: none; }
  .app-topbar { padding: var(--sp-0) var(--sp-2); }
  .app-topbar .breadcrumbs > :not(:last-child) { display: none; }
  .application-content { padding: var(--sp-2) var(--sp-2) var(--sp-5); }
  .simple-shortcuts { padding-inline: var(--sp-2); }
  :global(html.simple-mode .topbar-tools) { flex-wrap: wrap; flex: 1 1 100%; min-width: 0; justify-content: flex-end; }
  :global(html.simple-mode .simple-shortcuts a) { flex: 1 1 auto; }
}
</style>
