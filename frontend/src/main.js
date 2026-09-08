import { createApp } from 'vue'
import { createPinia } from 'pinia'
// Element Plus 按需引入：模板里的组件由 unplugin-vue-components 自动注册，
// 这里只补「函数式调用 + 指令」等解析器覆盖不到的部分（消息/确认框/loading 及其样式）
import { ElMessage, ElLoading } from 'element-plus'
import 'element-plus/es/components/message/style/css'
import 'element-plus/es/components/message-box/style/css'
import 'element-plus/es/components/loading/style/css'
import 'element-plus/theme-chalk/dark/css-vars.css'
import { registerSW } from 'virtual:pwa-register'

import './styles/index.css'
import App from './App.vue'
import router from './router'
import { handleAuthLost, handlePasswordGate, useTokenStore } from './api/request'
import { useUserStore } from './stores/user'

const app = createApp(App)
app.use(createPinia())
app.use(router)

// 把 request 的三处副作用接到真正该负责的人身上：
// 登录态归 store，跳转归 router，强制改密弹窗归布局层。
useTokenStore(useUserStore().asTokenStore())
handleAuthLost(() => {
  if (router.currentRoute.value.name !== 'login') router.push({ name: 'login' })
})
handlePasswordGate(() => window.dispatchEvent(new CustomEvent('app:force-password')))
app.use(ElLoading) // 注册 v-loading 指令
registerSW({ immediate: true })
app.mount('#app')

// ---- 全局错误兜底 ----
app.config.errorHandler = (err) => {
  console.error('[app]', err)
  ElMessage.error((err?.message || '页面出现异常，请重试').slice(0, 80))
}
router.onError((err) => {
  console.error('[router]', err)
  ElMessage.error('页面加载失败，请刷新重试')
})
window.addEventListener('unhandledrejection', (e) => {
  // HTTP 错误已在 request.js 统一提示，这里只记录避免重复打扰
  console.error('[promise]', e.reason)
})
