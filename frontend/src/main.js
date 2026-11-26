import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ui from '@nuxt/ui/vue-plugin'
import { registerSW } from 'virtual:pwa-register'
import './styles/index.css'
import App from './App.vue'
import router from './router'
import { handleAuthLost, handlePasswordGate, handledByRequestLayer, useTokenStore } from './api/request'
import { useUserStore } from './stores/user'
import { useMetaStore } from './stores/meta'
import { confirmAction, notify } from './services/feedback'
import { hasUnsavedChanges } from './utils/unsaved'

const app = createApp(App)
app.use(createPinia())
app.use(router)
app.use(ui)

useTokenStore(useUserStore().asTokenStore())
handleAuthLost(() => {
  useMetaStore().reset()
  const current = router.currentRoute.value
  // reason=expired：登录页据此说一句「登录已过期」，而不是无声地把人踢回来
  if (current.name !== 'login') router.push({ name: 'login', query: { redirect: current.fullPath, reason: 'expired' } })
})
handlePasswordGate(() => window.dispatchEvent(new CustomEvent('app:force-password')))

const updateSW = registerSW({
  immediate: true,
  async onNeedRefresh() {
    // 当前页面有没存的修改（抄表、签约草稿）时说清楚，默认按钮仍是「稍后再说」
    const message = hasUnsavedChanges()
      ? '有新版本可用。当前页面有未保存的修改，立即刷新会丢失，建议先保存再刷新。'
      : '有新版本可用，刷新后生效。'
    if (await confirmAction(message, { title: '版本更新', confirmLabel: '立即刷新', cancelLabel: '稍后再说' })) updateSW(true)
  },
})

app.config.errorHandler = error => {
  console.error('[app]', error)
  // 请求错误已由请求层提示（或按约定静默），这里再弹就是重复的第二条英文提示
  if (handledByRequestLayer(error)) return
  notify.error('页面出现异常，请刷新后重试')
}
router.onError(error => {
  console.error('[router]', error)
  notify.error('页面加载失败，请刷新重试')
})
window.addEventListener('unhandledrejection', event => console.error('[promise]', event.reason))
app.mount('#app')
