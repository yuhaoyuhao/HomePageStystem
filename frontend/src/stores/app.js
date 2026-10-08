import { defineStore } from 'pinia'
import { nextTick } from 'vue'

// 字号四档：sm 标准 / lg 大字（默认，适老）/ xl 特大 / max 最大
const TIERS = ['sm', 'lg', 'xl', 'max']
const LABELS = { sm: '标准', lg: '大字', xl: '特大', max: '最大' }

const applyClass = (tier) => {
  const el = document.documentElement
  el.classList.remove('font-sm', 'font-xl', 'font-max')
  if (tier === 'sm') el.classList.add('font-sm')
  if (tier === 'xl') el.classList.add('font-xl')
  if (tier === 'max') el.classList.add('font-max')
}

export const useAppStore = defineStore('app', {
  state: () => {
    const saved = localStorage.getItem('font')
    const font = TIERS.includes(saved) ? saved : 'lg'
    applyClass(font)
    return { font, sidebarCollapsed: localStorage.getItem('sidebar-collapsed') === 'true' }
  },
  getters: {
    label: (s) => LABELS[s.font],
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
    cycle() {
      const i = TIERS.indexOf(this.font)
      this.set(TIERS[(i + 1) % TIERS.length])
    },
  },
})
