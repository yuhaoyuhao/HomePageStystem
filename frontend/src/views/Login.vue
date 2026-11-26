<template>
  <main class="login-page">
    <section class="login-brand" aria-labelledby="login-intro-title">
      <BrandLogo />
      <div class="login-intro">
        <h1 id="login-intro-title">房、客、账，<br />清楚掌握。</h1>
        <p>让日常收租、抄表和合同管理更有条理</p>
      </div>
      <div class="courtyard-scene" aria-hidden="true">
        <img class="courtyard-illustration" src="/login-courtyard.webp" alt="" width="1200" height="800" fetchpriority="high" />
      </div>
      <div class="login-brand-footer">
        <p class="login-caption">为小型院落房东量身打造的租赁管理工具。</p>
        <div class="login-values"><span>房态清晰</span><span>收支可查</span><span>合同有序</span></div>
      </div>
    </section>
    <section class="login-form-panel" aria-labelledby="login-form-title">
      <div class="login-form-card">
        <div class="login-entry-icon" aria-hidden="true"><UIcon name="i-lucide-key-round" /></div>
        <h2 id="login-form-title">登录管理系统</h2><p>请使用管理员分配的账号</p>
        <!-- 被请求层送回登录页（登录过期、在别的设备上退出了）时说清楚为什么，别让人以为点错了什么 -->
        <p v-if="expired" class="login-expired" role="status" data-test="login-expired"><UIcon name="i-lucide-clock" />登录已过期，请重新登录。刚才没保存的内容需要重新填写。</p>
        <form @submit.prevent="submit">
                    <!-- error 必须显式转 undefined：:error="''" 会让属性「存在」，Nuxt UI 当成有错，
               直接给空输入框挂上 ring-error 红框和 aria-invalid（看起来像一直登录失败）。
               空串是 falsy 但不是 null/undefined，Vue 不会省略这个属性。 -->
<UFormField label="登录名" name="username" :error="errors.username || undefined"><UInput v-model="form.username" autocomplete="username" :autofocus="!form.username" class="w-full" :disabled="loading" /></UFormField>
          <UFormField label="密码" name="password" :error="errors.password || undefined"><UInput v-model="form.password" :type="passwordVisible ? 'text' : 'password'" autocomplete="current-password" :autofocus="!!form.username" class="w-full login-password-input" :disabled="loading"><template #trailing><UButton type="button" class="input-trailing-button" color="neutral" variant="ghost" size="sm" :icon="passwordVisible ? 'i-lucide-eye-off' : 'i-lucide-eye'" :aria-label="passwordVisible ? '隐藏密码' : '显示密码'" @click="passwordVisible = !passwordVisible" /></template></UInput></UFormField>
          <p class="login-security"><UIcon name="i-lucide-shield-check" />连续登录失败会暂时锁定账号</p>
          <UButton type="submit" class="login-submit" :loading="loading" block>登录</UButton>
        </form>
        <p class="login-deploy-hint">首次登录需修改初始密码。账号和初始密码由管理员提供。</p>
      </div>
    </section>
  </main>
</template>
<script setup>
import { computed, nextTick, reactive, ref } from 'vue'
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
// 不再预填 admin：等于把管理员账号名摆在公开页面上，房管员每次还得先删掉它（C-18）。
// 只记住这台电脑上一次登录成功的登录名，方便同一个人下次登录
const LAST_USERNAME_KEY = 'login:last-username'
const readLastUsername = () => { try { return localStorage.getItem(LAST_USERNAME_KEY) || '' } catch { return '' } }
const form = reactive({ username: readLastUsername(), password: '' })
const errors = reactive({ username: '', password: '' })
const expired = computed(() => route.query.reason === 'expired')
const focusField = async (name) => {
  await nextTick()
  document.querySelector(`input[name="${name}"]`)?.focus()
}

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
  if (errors.username || errors.password) return focusField(errors.username ? 'username' : 'password')
  loading.value = true
  try {
    // 静默：登录失败的原因写在密码框下面，改对以后自然消失；
    // 弹成常驻红条的话，登录成功进了工作台它还挂在右上角
    const data = await login({ username: form.username, password: form.password }, { silent: true })
    meta.reset()
    userStore.setAuth(data.access_token, data.user, data.refresh_token)
    try { localStorage.setItem(LAST_USERNAME_KEY, form.username.trim()) } catch { /* 隐私模式等存不了就不记 */ }
    // 首次登录的改密要求由改密弹窗自己说明，这里不再多弹一条
    if (!data.user.must_change_password) notify.success(`欢迎回来，${data.user.real_name}`)
    router.push(safeRedirect(route.query.redirect))
  } catch (error) {
    errors.password = error?.userMessage || error?.message || '登录失败，请重试'
    form.password = ''
    focusField('password')
  }
  finally {
    loading.value = false
  }
}
const passwordVisible = ref(false)
</script>
<style scoped>
.login-page {
  min-height: 100dvh;
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
  align-items: center;
  gap: var(--sp-6);
  max-width: 1440px;
  margin: var(--sp-0) auto;
  padding: var(--sp-5) var(--sp-6);
  /* 底色留给纸面本身：以前这里铺了一层墨绿光晕（radial-gradient），
     那是个装饰性色块，读成「发光的背景」。左侧的院落平面插画已经是这一屏的主视觉，
     背景不再需要第二重装饰。 */
  background: transparent;
}
.login-brand { min-width: 0; position: relative; }
.login-brand > .brand-lockup { font-size: var(--fs-section); }
.login-intro { margin-top: var(--sp-4); position: relative; z-index: 1; }
.login-intro h1 { font-size: calc(var(--fs-kpi) * 1.4); line-height: 1.3; letter-spacing: .02em; }
.login-intro h1 br { display: none; }
.login-intro > p { font-size: var(--fs-md); color: var(--text-secondary); margin-top: var(--sp-2); }
.courtyard-scene { position: relative; max-width: 620px; margin: var(--sp-2) calc(var(--sp-3) * -1) var(--sp-0); }
.courtyard-illustration { display: block; width: 100%; height: auto; }
.login-brand-footer { margin-top: var(--sp-1); }
.login-caption { color: var(--text-secondary); font-size: var(--fs-sm); }
.login-values { display: flex; flex-wrap: wrap; gap: var(--sp-2); color: var(--text-muted); margin-top: var(--sp-15); font-size: var(--fs-xs); }
.login-values span + span { border-left: 1px solid var(--border); padding-left: var(--sp-2); }
.login-form-panel { display: flex; justify-content: center; min-width: 0; padding: var(--sp-4) var(--sp-0); }
.login-form-card {
  position: relative;
  isolation: isolate;
  width: 100%;
  max-width: 440px;
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: var(--sp-5);
  /* 表单卡是纸面，不是浮层：靠 1px 描边与双层底衬分层，不挂大投影 */
  box-shadow: var(--shadow-card);
}
.login-form-card::before {
  content: '';
  position: absolute;
  inset: var(--sp-15) calc(var(--sp-15) * -1) calc(var(--sp-15) * -1) var(--sp-15);
  z-index: -1;
  border-radius: inherit;
  border: 1px solid var(--border);
  background: var(--fill);
}
.login-form-card::after {
  content: '';
  position: absolute;
  inset: 0;
  z-index: -1;
  border-radius: inherit;
  background: var(--card);
}
.login-entry-icon { display: grid; place-items: center; width: 52px; height: 52px; border-radius: var(--radius); background: var(--primary-light); color: var(--primary-ink); border: 1px solid var(--primary-soft); margin-bottom: var(--sp-3); font-size: var(--fs-title); box-shadow: inset 0 1px 0 var(--card), var(--shadow-card); }
.login-form-card > h2 { font-size: var(--fs-title); }
.login-form-card > p { color: var(--text-muted); margin-top: var(--sp-1); font-size: var(--fs-sm); }
.login-form-card form { display: grid; gap: var(--sp-3); margin-top: var(--sp-4); }
.login-security { display: flex; align-items: flex-start; gap: var(--sp-1); color: var(--text-muted); font-size: var(--fs-xs); }
.login-expired { display: flex; align-items: flex-start; gap: var(--sp-1); margin-top: var(--sp-15); padding: var(--sp-1) var(--sp-15); border: 1px solid var(--warning-border); border-radius: var(--radius-control); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-sm); line-height: 1.5; }
.login-security :deep(.iconify) { flex-shrink: 0; margin-top: .2em; } /* token-ok: 图标与首行文字光学对齐，随字号走 em */
/* 登录按钮是全屏唯一的主 CTA，但仍然是平色：发光与 3D 按压边是消费级 App 的做法，
   这套设计里唯一被强调的是墨绿本身。按下时靠颜色加深与轻微下沉反馈。 */
.login-submit { width: 100%; margin-top: var(--sp-0); justify-content: center; }
.login-form-card .login-deploy-hint { font-size: var(--fs-xs); margin-top: var(--sp-3); padding-top: var(--sp-3); border-top: 1px solid var(--line); line-height: 1.7; }
@media (max-width: 1100px) {
  .login-page { gap: var(--sp-4); padding: var(--sp-4); grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr); }
  .login-intro h1 { font-size: calc(var(--fs-kpi) * 1.15); }
  .login-form-card { padding: var(--sp-4) var(--sp-3); }
  .courtyard-scene { margin-inline: calc(var(--sp-2) * -1); }
}
@media (max-width: 767px) {
  .login-page { grid-template-columns: minmax(0, 1fr); align-content: center; gap: var(--sp-3); padding: var(--sp-3) var(--sp-3) var(--sp-5); }
  .login-brand { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, .8fr); align-items: center; }
  .login-brand > .brand-lockup { grid-column: 1 / -1; font-size: var(--fs-md); }
  .login-intro { margin-top: var(--sp-3); }
  .login-intro h1 { font-size: calc(var(--fs-title) * .85); }
  .login-intro h1 br { display: block; }
  .login-intro > p { font-size: var(--fs-xs); margin-top: var(--sp-1); }
  .courtyard-scene { margin: var(--sp-2) calc(var(--sp-2) * -1) var(--sp-0) var(--sp-0); }
  .login-brand-footer { display: none; }
  .login-form-panel { padding: var(--sp-0); }
  .login-form-card { max-width: none; padding: var(--sp-3); border-radius: calc(var(--radius) * 1.5); }
  .login-entry-icon { display: none; }
  .login-form-card > h2 { font-size: var(--fs-section); }
  .login-form-card form { margin-top: var(--sp-3); gap: var(--sp-2); }
  .login-form-card :deep(.app-input) { font-size: max(var(--fs-input-mobile), var(--fs-sm)); }
  .login-form-card .login-deploy-hint { margin-top: var(--sp-2); padding-top: var(--sp-2); }
}
@media (max-width: 374px) {
  .login-brand { grid-template-columns: minmax(0, 1fr); }
  .courtyard-scene { display: none; }
  .login-intro h1 br { display: none; }
}
</style>
