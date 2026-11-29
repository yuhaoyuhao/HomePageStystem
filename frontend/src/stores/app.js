import { defineStore } from 'pinia'
import { nextTick } from 'vue'
import { readStorage } from './storage'

// 字号四档：sm 紧凑 / lg 大字（默认，适老）/ xl 特大 / max 最大。
// sm 比默认还小，叫「标准」会被读成默认档，所以叫「紧凑」
const TIERS = ['sm', 'lg', 'xl', 'max']
const LABELS = { sm: '紧凑', lg: '大字', xl: '特大', max: '最大' }

const applyClass = (tier) => {
  const el = document.documentElement
  el.classList.remove('font-sm', 'font-xl', 'font-max')
  if (tier === 'sm') el.classList.add('font-sm')
  if (tier === 'xl') el.classList.add('font-xl')
  if (tier === 'max') el.classList.add('font-max')
}

export const useAppStore = defineStore('app', {
  state: () => {
    const saved = readStorage('font')
    const font = TIERS.includes(saved) ? saved : 'lg'
    applyClass(font)
    const simpleHome = readStorage('simple-home') === 'true'
    document.documentElement.classList.toggle('simple-mode', simpleHome)
    return { font, sidebarCollapsed: readStorage('sidebar-collapsed') === 'true', simpleHome }
  },
  getters: {
    label: (s) => LABELS[s.font],
    // 顶栏字号菜单列出全部档位并勾上当前档：循环切换会从「最大」一下跳到最小
    tiers: () => TIERS,
    labels: () => LABELS,
  },
  actions: {
    toggleSidebar() {
      this.sidebarCollapsed = !this.sidebarCollapsed
      localStorage.setItem('sidebar-collapsed', String(this.sidebarCollapsed))
      nextTick(() => window.dispatchEvent(new Event('resize')))
    },
    set(tier) {
      if (!TIERS.includes(tier)) return
      this.font = tier
      localStorage.setItem('font', tier)
      applyClass(tier)
      // 图表字号是渲染时读取的，切档后广播事件让已挂载的图表按新字号重绘
      window.dispatchEvent(new CustomEvent('app:theme'))
    },
    setSimpleHome(on) {
      if (this.simpleHome === !!on) return
      this.simpleHome = !!on
      document.documentElement.classList.toggle('simple-mode', this.simpleHome)
      localStorage.setItem('simple-home', String(this.simpleHome))
      // 打开简洁首页的多是看不清小字的人：顺手调到最大字号；换回完整首页时恢复打开前的字号
      if (this.simpleHome) {
        localStorage.setItem('font-before-simple', this.font)
        this.set('max')
      } else {
        const before = readStorage('font-before-simple')
        localStorage.removeItem('font-before-simple')
        // 用户在简洁首页里自己改过字号就不动
        if (TIERS.includes(before) && this.font === 'max') this.set(before)
      }
    },
    cycle() {
      const i = TIERS.indexOf(this.font)
      this.set(TIERS[(i + 1) % TIERS.length])
    },
  },
})
