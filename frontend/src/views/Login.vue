<template>
  <main class="login-page">
    <section class="login-brand">
      <BrandLogo />
      <div class="login-intro"><h1>房、客、账，清楚掌握。</h1><p>让日常收租、抄表和合同管理更有条理</p><p class="login-caption">为小型院落房东量身打造的租赁管理工具。</p><div class="login-values"><span>房态清晰</span><span>收支可查</span><span>合同有序</span></div></div>
      <svg class="courtyard-illustration" viewBox="0 0 680 370" fill="none" aria-hidden="true">
        <g stroke="currentColor" stroke-width="1.1"><path d="M20 30h490v290H20V30Zm25 20h135v95H45V50Zm155 0h135v95H200V50Zm155 0h135v95H355V50ZM45 220h135v80H45v-80Zm155 0h135v80H200v-80Zm155 0h135v80H355v-80M180 50v70m20-70v70m135-70v70m20-70v70M510 95h130v225H510M530 115h90v85h-90v-85Zm0 105h90v80h-90v-80Z"/><path d="M88 145v-24a24 24 0 0 1 24 24m131 0v-24a24 24 0 0 1 24 24m131 0v-24a24 24 0 0 1 24 24M45 200h445M195 177h145v104H195V177Zm18 19h108v66H213v-66Z"/><circle cx="267" cy="230" r="20"/><path d="m255 216 17 26m-25-11 30-13"/></g>
        <g fill="currentColor" font-size="11" text-anchor="middle"><text x="110" y="93">A101</text><text x="265" y="93">A102</text><text x="420" y="93">A103</text><text x="110" y="270">B101</text><text x="420" y="270">B102</text><text x="575" y="163">C101</text><text x="575" y="271">C102</text></g>
      </svg>
    </section>
    <section class="login-form-panel">
      <div class="login-form-card">
        <h2>登录管理系统</h2><p>请使用管理员分配的账号</p>
        <form @submit.prevent="submit">
          <UFormField label="登录名" name="username" :error="errors.username"><UInput v-model="form.username" autocomplete="username" autofocus class="w-full" :disabled="loading" /></UFormField>
          <UFormField label="密码" name="password" :error="errors.password"><UInput v-model="form.password" :type="passwordVisible ? 'text' : 'password'" autocomplete="current-password" class="w-full login-password-input" :disabled="loading"><template #trailing><UButton type="button" class="input-trailing-button" color="neutral" variant="ghost" size="sm" :icon="passwordVisible ? 'i-lucide-eye-off' : 'i-lucide-eye'" :aria-label="passwordVisible ? '隐藏密码' : '显示密码'" @click="passwordVisible = !passwordVisible" /></template></UInput></UFormField>
          <p class="login-security"><UIcon name="i-lucide-shield-check" />连续登录失败会暂时锁定账号</p>
          <UButton type="submit" class="login-submit" :loading="loading" block>登录</UButton>
        </form>
        <p class="login-deploy-hint">首次登录需修改初始密码。账号和初始密码由管理员提供。</p>
      </div>
    </section>
  </main>
</template>
<script setup>
import { nextTick, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { notify } from '../services/feedback'
import BrandLogo from '../components/ui/BrandLogo.vue'
import { login } from '../api'
import { useUserStore } from '../stores/user'
import { useMetaStore } from '../stores/meta'

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()
const meta = useMetaStore()
const loading = ref(false)
const form = reactive({ username: 'admin', password: '' })
const errors = reactive({ username: '', password: '' })

/**
 * 登录后回到来时那一页，但只接受站内路径。
 * redirect 来自 URL query，`//evil.com`、`/\evil.com` 都会被浏览器当协议相对地址跳走，
 * 所以必须是单斜杠开头 + 不是双斜杠/反斜杠开头，否则退回工作台。
 */
const safeRedirect = (target) => {
  const value = Array.isArray(target) ? target[0] : target
  if (typeof value !== 'string') return '/dashboard'
  if (!value.startsWith('/')) return '/dashboard'
  if (value.startsWith('//') || value.startsWith('/\\')) return '/dashboard'
  return value
}

const submit = async () => {
  if (loading.value) return
  errors.username = form.username.trim() ? '' : '请输入登录名'
  errors.password = form.password ? '' : '请输入密码'
  if (errors.username || errors.password) {
    await nextTick()
    document.querySelector(`input[name="${errors.username ? 'username' : 'password'}"]`)?.focus()
    return
  }
  loading.value = true
  try {
    const data = await login({ username: form.username, password: form.password })
    meta.reset()
    userStore.setAuth(data.access_token, data.user, data.refresh_token)
    if (data.user.must_change_password) {
      notify.warning('首次登录，请先修改初始密码')
    } else {
      notify.success(`欢迎回来，${data.user.real_name}`)
    }
    router.push(safeRedirect(route.query.redirect))
  } catch { /* 错误提示由 api/request.js 统一负责 */ }
  finally {
    loading.value = false
  }
}
const passwordVisible = ref(false)
</script>
<style scoped>
.login-page { min-height: 100dvh; display: grid; grid-template-columns: 56% 44%; background: var(--bg); }
.login-brand { position: relative; overflow: hidden; padding: var(--sp-6) var(--sp-5); min-height: 720px; }
.login-brand > .brand-lockup { font-size: var(--fs-title); }
.login-intro { margin-top: calc(var(--sp-6) * 2.6); position: relative; z-index: 1; }
.login-intro h1 { font-size: calc(var(--fs-kpi) * 1.35); line-height: 1.4; letter-spacing: .03em; }
.login-intro > p { font-size: calc(var(--fs-md) * 1.4); color: var(--text-secondary); margin-top: var(--sp-15); }
.login-intro .login-caption { font-size: var(--fs-md); color: var(--text-muted); max-width: 28em; margin-top: var(--sp-3); }
.login-values { display: flex; gap: var(--sp-3); color: var(--text-muted); margin-top: var(--sp-4); }
.login-values span + span { border-left: 1px solid var(--border); padding-left: var(--sp-3); }
.courtyard-illustration { position: absolute; width: 100%; left: var(--sp-0); bottom: var(--sp-0); color: var(--primary); opacity: .18; }
.login-form-panel { display: flex; align-items: center; padding: var(--sp-5); }
.login-form-card { width: 100%; max-width: 510px; background: var(--card); border: 1px solid var(--line); border-radius: var(--radius); padding: var(--sp-6) var(--sp-5); box-shadow: var(--shadow-hover); }
.login-form-card > h2 { font-size: var(--fs-section); }.login-form-card > p { color: var(--text-muted); margin-top: var(--sp-1); font-size: var(--fs-sm); }
.login-form-card form { display: grid; gap: var(--sp-3); margin-top: var(--sp-5); }
.login-security { display: flex; align-items: center; gap: var(--sp-1); color: var(--text-muted); font-size: var(--fs-xs); }
.login-submit { width: 100%; margin-top: var(--sp-1); }.login-form-card .login-deploy-hint { font-size: var(--fs-xs); margin-top: var(--sp-3); }
@media (max-width: 1100px) { .login-intro h1 { font-size: var(--fs-kpi); } .login-form-panel { padding: var(--sp-3); } }
@media (max-width: 767px) { .login-page { grid-template-columns: minmax(0,1fr); } .login-brand { min-height: 0; padding: var(--sp-3); } .login-intro h1 { font-size: var(--fs-title); } .login-intro > p { font-size: var(--fs-md); } .login-caption, .login-values, .courtyard-illustration { display: none; } .login-form-panel { padding: var(--sp-2) var(--sp-3) var(--sp-4); } .login-form-card { max-width: none; padding: var(--sp-4) var(--sp-3); } }
@media (max-width: 767px) { .login-intro { margin-top: var(--sp-4); } .login-form-card form { margin-top: var(--sp-3); gap: var(--sp-2); } }
</style>
