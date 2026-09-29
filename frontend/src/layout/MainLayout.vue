<template>
  <el-container class="layout">
    <!-- 侧边栏 -->
    <el-aside :width="collapsed ? '64px' : '216px'" class="sidebar">
      <div class="logo" @click="$router.push('/dashboard')">
        <div class="logo-icon"><el-icon :size="18"><House /></el-icon></div>
        <transition name="fade">
          <span v-if="!collapsed" class="logo-text">{{ companyName }}</span>
        </transition>
      </div>

      <el-scrollbar class="menu-scroll">
        <el-menu
          :default-active="activeMenu"
          :collapse="collapsed"
          :collapse-transition="false"
          router
          class="sidebar-menu"
        >
          <div v-if="!collapsed" class="menu-label">总览</div>
          <el-menu-item index="/dashboard">
            <el-icon><Odometer /></el-icon><template #title>工作台</template>
          </el-menu-item>

          <div v-if="!collapsed" class="menu-label">房源与客源</div>
          <el-menu-item index="/board">
            <el-icon><Grid /></el-icon><template #title>房态看板</template>
          </el-menu-item>
          <el-menu-item index="/rooms">
            <el-icon><OfficeBuilding /></el-icon><template #title>院落与房间</template>
          </el-menu-item>
          <el-menu-item index="/tenants">
            <el-icon><User /></el-icon><template #title>租客管理</template>
          </el-menu-item>
          <el-menu-item index="/leases">
            <el-icon><Tickets /></el-icon><template #title>合同管理</template>
          </el-menu-item>
          <el-menu-item index="/repairs">
            <el-icon><Tools /></el-icon>
            <template #title>
              <span class="menu-text">报修工单</span>
              <span v-if="openRepairs" class="menu-badge num">{{ openRepairs }}</span>
            </template>
          </el-menu-item>

          <div v-if="!collapsed" class="menu-label">抄表记账</div>
          <el-menu-item index="/meters">
            <el-icon><Stopwatch /></el-icon><template #title>抄表录入</template>
          </el-menu-item>
          <el-menu-item index="/bills">
            <el-icon><Money /></el-icon><template #title>账单管理</template>
          </el-menu-item>

          <div v-if="!collapsed" class="menu-label">经营</div>
          <el-menu-item index="/reports">
            <el-icon><TrendCharts /></el-icon><template #title>统计报表</template>
          </el-menu-item>
          <el-menu-item v-if="userStore.isAdmin" index="/system">
            <el-icon><Setting /></el-icon><template #title>系统设置</template>
          </el-menu-item>
        </el-menu>
      </el-scrollbar>

      <div class="sidebar-footer" @click="collapsed = !collapsed">
        <el-icon v-if="collapsed"><Expand /></el-icon>
        <template v-else><el-icon><Fold /></el-icon><span>收起菜单</span></template>
      </div>
    </el-aside>

    <el-container>
      <!-- 顶栏 -->
      <el-header class="header" height="56px">
        <el-breadcrumb separator="/">
          <el-breadcrumb-item :to="{ path: '/dashboard' }">首页</el-breadcrumb-item>
          <el-breadcrumb-item v-if="route.meta.title && route.path !== '/dashboard'">{{ route.meta.title }}</el-breadcrumb-item>
        </el-breadcrumb>
        <div class="header-right">
          <button class="font-toggle" :title="`字号：${appStore.label}（点击切换）`" @click="appStore.cycle()">
            <span class="font-glyph" :class="`tier-${appStore.font}`">字</span>
          </button>
          <button class="theme-toggle" :title="isDark ? '切换浅色模式' : '切换深色模式'" @click="toggleTheme">
            <el-icon :size="16"><Sunny v-if="isDark" /><Moon v-else /></el-icon>
          </button>
          <span class="date-chip"><el-icon><Calendar /></el-icon>{{ todayText }}</span>
          <el-dropdown trigger="click" @command="onCommand">
            <span class="user-chip">
              <el-avatar :size="30" class="user-avatar">{{ avatarText }}</el-avatar>
              <span class="user-name">{{ userStore.user?.real_name }}</span>
              <el-tag size="small" :type="userStore.isAdmin ? 'warning' : 'info'" effect="light">
                {{ userStore.isAdmin ? '管理员' : '房管员' }}
              </el-tag>
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="password"><el-icon><Key /></el-icon>修改密码</el-dropdown-item>
                <el-dropdown-item command="logout" divided><el-icon><SwitchButton /></el-icon>退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </el-header>

      <!-- 内容区 -->
      <el-main class="main">
        <router-view v-slot="{ Component }">
          <transition name="page" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </el-main>
    </el-container>

    <!-- 修改密码弹窗（首次登录 / 管理员重置后为强制模式，关不掉） -->
    <el-dialog
      v-model="pwdVisible"
      :title="forcePwd ? '请先修改初始密码' : '修改密码'"
      width="480px"
      :show-close="!forcePwd"
      :close-on-click-modal="!forcePwd"
      :close-on-press-escape="!forcePwd"
    >
      <el-alert
        v-if="forcePwd"
        type="warning"
        :closable="false"
        show-icon
        class="mb-16"
        title="初始密码是公开的，改掉之后才能使用系统其它功能"
      />
      <el-form :model="pwdForm" label-width="80px">
        <el-form-item label="原密码"><el-input v-model="pwdForm.old_password" type="password" show-password /></el-form-item>
        <el-form-item label="新密码"><el-input v-model="pwdForm.new_password" type="password" show-password placeholder="至少8位，建议字母+数字+符号" /></el-form-item>
        <el-form-item label="确认密码"><el-input v-model="pwdForm.confirm" type="password" show-password /></el-form-item>
      </el-form>
      <template #footer>
        <el-button v-if="!forcePwd" @click="pwdVisible = false">取消</el-button>
        <el-button v-else @click="onCommand('logout')">退出登录</el-button>
        <el-button type="primary" :loading="pwdLoading" @click="submitPassword">保存</el-button>
      </template>
    </el-dialog>
  </el-container>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '../stores/user'
import { useAppStore } from '../stores/app'
import { changePassword, listRepairs } from '../api'
import { useMetaStore } from '../stores/meta'
import { applyThemeColor } from '../utils/theme'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const appStore = useAppStore()
// 小屏（平板竖排/手机）默认折叠侧栏，给内容区让位；桌面保持展开
const collapsed = ref(window.innerWidth < 768)

// 主题切换：html.dark 上的 class 由 index.html 预加载脚本与这里共同维护，
// 切换后广播 app:theme 让图表重绘
const isDark = ref(document.documentElement.classList.contains('dark'))
const toggleTheme = () => {
  const dark = document.documentElement.classList.toggle('dark')
  isDark.value = dark
  localStorage.setItem('theme', dark ? 'dark' : 'light')
  // 系统状态栏/地址栏不吃 CSS，必须单独同步，否则切了暗色系统栏还是浅色品牌色
  applyThemeColor(dark)
  window.dispatchEvent(new CustomEvent('app:theme'))
}

const meta = useMetaStore()
// 公司名来自 meta store：系统设置里改完立刻生效，不用再刷新页面
const companyName = computed(() => meta.companyName)
const todayText = new Date().toLocaleDateString('zh-CN', { year: 'numeric', month: 'long', day: 'numeric', weekday: 'long' })

const activeMenu = computed(() => '/' + route.path.split('/')[1])
const avatarText = computed(() => (userStore.user?.real_name || '用').slice(0, 1))

const pwdVisible = ref(false)
const pwdLoading = ref(false)
const forcePwd = ref(false)
const pwdForm = reactive({ old_password: '', new_password: '', confirm: '' })

// 侧栏未处理工单角标
const openRepairs = ref(0)
const loadRepairBadge = () => {
  listRepairs({ status: 'open', page_size: 1 })
    .then((d) => { openRepairs.value = d.total || 0 })
    .catch(() => {})
}

const openForcePassword = () => {
  forcePwd.value = true
  pwdForm.old_password = pwdForm.new_password = pwdForm.confirm = ''
  pwdVisible.value = true
}
onMounted(() => {
  if (userStore.mustChangePassword) {
    openForcePassword()
  } else {
    meta.ensure()
    loadRepairBadge()
  }
  window.addEventListener('app:force-password', openForcePassword)
  // 工单处理完后角标要跟着变，两者之间过去没有任何联系
  window.addEventListener('app:repairs-changed', loadRepairBadge)
})
onBeforeUnmount(() => {
  window.removeEventListener('app:force-password', openForcePassword)
  window.removeEventListener('app:repairs-changed', loadRepairBadge)
})

const onCommand = (cmd) => {
  if (cmd === 'password') {
    forcePwd.value = false
    pwdForm.old_password = pwdForm.new_password = pwdForm.confirm = ''
    pwdVisible.value = true
  } else if (cmd === 'logout') {
    ElMessageBox.confirm('确定退出登录吗？', '提示', { type: 'warning' }).then(() => {
      userStore.logout()
      router.push('/login')
    }).catch(() => {})
  }
}

const submitPassword = async () => {
  if (!pwdForm.old_password) return ElMessage.warning('请输入原密码')
  if (pwdForm.new_password.length < 8) return ElMessage.warning('新密码至少 8 位')
  if (pwdForm.new_password === pwdForm.old_password) return ElMessage.warning('新密码不能与原密码相同')
  if (pwdForm.new_password !== pwdForm.confirm) return ElMessage.warning('两次输入的新密码不一致')
  pwdLoading.value = true
  try {
    const data = await changePassword({ old_password: pwdForm.old_password, new_password: pwdForm.new_password })
    // 改密递增了令牌版本、旧令牌已作废，响应里带着新令牌对：直接续上，无需重新登录
    userStore.setAuth(data.access_token, userStore.user, data.refresh_token)
    userStore.passwordChanged()
    ElMessage.success('密码已修改')
    pwdVisible.value = false
    forcePwd.value = false
  } catch {
    // 错误提示由 request 拦截器统一弹出，这里吞掉避免全局兜底再弹一条英文
  } finally {
    pwdLoading.value = false
  }
}
</script>

<style scoped>
.layout { height: 100vh; height: 100dvh; }

/* ===== 浅色侧边栏（颜色走令牌，暗色自动生效） ===== */
.sidebar {
  background: var(--card);
  border-right: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  transition: width 0.2s ease;
  overflow: hidden;
}
.logo {
  height: 56px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 14px;
  cursor: pointer;
  flex-shrink: 0;
  border-bottom: 1px solid var(--line-soft);
}
.logo-icon {
  width: 34px; height: 34px;
  flex-shrink: 0;
  border-radius: 10px;
  display: flex; align-items: center; justify-content: center;
  color: var(--on-primary);
  background: var(--brand-gradient);
  box-shadow: var(--shadow-logo);
}
.logo-text {
  color: var(--text-title);
  font-size:var(--fs-md);
  font-weight: 700;
  letter-spacing: 0.5px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.menu-scroll { flex: 1; }
.sidebar-menu { border-right: none; padding: 6px 0 12px; background: transparent; }

.menu-label {
  font-size:var(--fs-2xs);
  color: var(--group-label);
  letter-spacing: 1.5px;
  padding: 16px 22px 5px;
  user-select: none;
}

.sidebar-menu :deep(.el-menu-item) {
  height: var(--menu-h);
  line-height: var(--menu-h);
  margin: 2px 10px;
  border-radius: 9px;
  color: var(--menu-text);
  font-size:var(--fs-sm);
  transition: background 0.15s ease, color 0.15s ease;
}
.sidebar-menu :deep(.el-menu-item .el-icon) { color: var(--menu-icon); transition: color 0.15s ease; }
.sidebar-menu :deep(.el-menu-item:hover) { background: var(--fill); color: var(--text-title); }
.sidebar-menu :deep(.el-menu-item:hover .el-icon) { color: var(--text-title); }
.sidebar-menu :deep(.el-menu-item.is-active) {
  background: var(--primary-light);
  color: var(--primary);
  font-weight: 600;
}
.sidebar-menu :deep(.el-menu-item.is-active .el-icon) { color: var(--primary); }

.sidebar-menu.el-menu--collapse :deep(.el-menu-item) { margin: 4px 12px; padding: 0; }

.menu-text { flex: 1; }
.menu-badge {
  margin-left: auto;
  min-width: 18px;
  padding: 0 6px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--danger) 14%, transparent);
  color: var(--danger);
  font-size:var(--fs-2xs);
  line-height: 18px;
  text-align: center;
}

.sidebar-footer {
  height: 42px;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 22px;
  color: var(--menu-icon);
  cursor: pointer;
  font-size:var(--fs-xs);
  flex-shrink: 0;
  border-top: 1px solid var(--line-soft);
  transition: color 0.15s ease;
}
.sidebar-footer:hover { color: var(--primary); }

/* ===== 顶栏 ===== */
.header {
  background: var(--header-bg);
  backdrop-filter: blur(8px);
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid var(--line);
  padding: 0 20px;
  position: sticky;
  top: 0;
  z-index: 10;
}
.header-right { display: flex; align-items: center; gap: 14px; }
.theme-toggle {
  width: 32px;
  height: 32px;
  border: none;
  border-radius: 9px;
  background: transparent;
  color: var(--menu-icon);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: background 0.15s ease, color 0.15s ease;
}
.theme-toggle:hover { background: var(--fill); color: var(--primary); }
.font-toggle {
  width: 32px;
  height: 32px;
  border: none;
  border-radius: 9px;
  background: transparent;
  color: var(--menu-icon);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: background 0.15s ease, color 0.15s ease;
}
.font-toggle:hover { background: var(--fill); color: var(--primary); }
.font-glyph { font-weight: 600; line-height: 1; }
/* 这个按钮的"字"就是当前档位的预览，所以必须跟着 --fs-* 走 */
.font-glyph.tier-sm { font-size: var(--fs-xs); }
.font-glyph.tier-lg { font-size: var(--fs-md); }
.font-glyph.tier-xl { font-size: calc(var(--fs-md) + 3px); }
.font-glyph.tier-max { font-size: calc(var(--fs-md) + 6px); }
.date-chip {
  display: inline-flex; align-items: center; gap: 6px;
  color: var(--text-secondary); font-size:var(--fs-xs);
  background: var(--fill); padding: 5px 12px; border-radius: 999px;
}
.user-chip { display: inline-flex; align-items: center; gap: 8px; cursor: pointer; outline: none; }
.user-avatar { background: var(--brand-gradient); color: var(--on-primary); font-weight: 600; }
.user-name { font-size:var(--fs-sm); color: var(--text-title); font-weight: 600; }

.main { padding: 18px 20px; overflow-y: auto; background: var(--bg); }

.fade-enter-active, .fade-leave-active { transition: opacity 0.2s; }
.fade-enter-from, .fade-leave-to { opacity: 0; }

/* ===== 小屏适配（置于末尾以覆盖上方基础样式） ===== */
@media (max-width: 640px) {
  .date-chip { display: none; }
  .header { padding: 0 12px; }
  .header-right { gap: 8px; }
}
@media (max-width: 481px) {
  .user-chip .user-name,
  .user-chip .el-tag { display: none; }
}

</style>
