<template>
  <div class="simple-home">
    <PageHeader title="首页" :description="'今天是 ' + todayText">
      <template #actions><UButton color="neutral" variant="outline" icon="i-lucide-layout-dashboard" data-test="leave-simple" @click="appStore.setSimpleHome(false)">换回完整首页</UButton></template>
    </PageHeader>
    <LoadState v-if="!loaded" :error="loadError" :loading="loading" error-description="数据没取到，请检查网络后点重试" @retry="load" />
    <template v-else>
      <RouterLink to="/monthly" class="month-banner" :class="{ 'is-done': !step }" data-test="month-banner">
        <span class="banner-icon"><UIcon :name="step ? 'i-lucide-list-checks' : 'i-lucide-check'" /></span>
        <span class="banner-text">
          <strong>{{ step ? `本月第 ${step.no} 步：${step.title}` : (hasRooms ? '本月的事都做完了' : '本月没有在租的房间') }}</strong>
          <small>{{ step ? step.status : '点这里查看本月三步的明细' }}</small>
        </span>
        <UIcon name="i-lucide-chevron-right" class="banner-arrow" />
      </RouterLink>
      <nav class="big-buttons" aria-label="常用操作">
        <RouterLink v-for="item in buttons" :key="item.label" :to="item.to" class="big-button" :class="'tone-' + item.tone" :data-test="'big-' + item.key">
          <UIcon :name="item.icon" class="big-icon" />
          <strong>{{ item.label }}</strong>
          <small>{{ item.sub }}</small>
        </RouterLink>
      </nav>
    </template>
  </div>
</template>
<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { getDashboardStats, getMonthlyTasks } from '../api'
import { money, todayStr } from '../utils/format'
import { currentStep, monthlySteps } from '../utils/monthlyTasks'
import { useAppStore } from '../stores/app'
import { useMetaStore } from '../stores/meta'
import PageHeader from '../components/ui/PageHeader.vue'
import LoadState from '../components/ui/LoadState.vue'

const appStore = useAppStore()
const stats = ref({}), rows = ref([])
const loaded = ref(false), loading = ref(false), loadError = ref(null)
// 业务日期按服务器时钟（上海时区），meta 取到 config 时才校准：依赖 meta.config，校准后重算
const meta = useMetaStore()
const todayText = computed(() => {
  void meta.config
  const [y, m, d] = todayStr().split('-').map(Number)
  return `${y} 年 ${m} 月 ${d} 日`
})
const steps = computed(() => monthlySteps(rows.value))
const step = computed(() => currentStep(steps.value))
const hasRooms = computed(() => rows.value.length > 0)
const stepOf = (key) => steps.value.find((item) => item.key === key)

const buttons = computed(() => {
  const k = stats.value.kpi || {}
  const vacant = stats.value.room_status?.vacant ?? 0
  const overdueCount = k.overdue_count ?? 0
  return [
    { key: 'meter', label: '抄电表', icon: 'i-lucide-clipboard-check', to: '/meters', tone: 'primary', sub: hasRooms.value ? stepOf('meter').status : '没有要抄的房间' },
    { key: 'rent', label: '收房租', icon: 'i-lucide-hand-coins', to: '/board', tone: 'primary', sub: stepOf('rent').status },
    { key: 'owe', label: '谁还欠钱', icon: 'i-lucide-circle-alert', to: '/bills?status=overdue', tone: overdueCount ? 'danger' : 'neutral', sub: overdueCount ? `${overdueCount} 笔过了交钱的日子，共 ${money(k.overdue_amount)}` : '没有欠钱的' },
    { key: 'vacant', label: '哪间房空着', icon: 'i-lucide-house', to: '/board?status=vacant', tone: 'neutral', sub: vacant ? `${vacant} 间空着，可以出租` : '没有空房' },
  ]
})

let loadVersion = 0
async function load() {
  const version = ++loadVersion
  loading.value = true
  loadError.value = null
  try {
    const [dashboard, monthly] = await Promise.all([getDashboardStats(), getMonthlyTasks()])
    if (version !== loadVersion) return
    stats.value = dashboard || {}
    rows.value = monthly?.rows || []
    loaded.value = true
  } catch (error) {
    if (version === loadVersion) loadError.value = error
  } finally {
    if (version === loadVersion) loading.value = false
  }
}
onMounted(load)
onBeforeUnmount(() => { ++loadVersion })
</script>
<style scoped>
.simple-home { display: grid; gap: var(--sp-2); }
.simple-home :deep(.page-header) { margin-bottom: 0; }
.month-banner { display: flex; align-items: center; gap: var(--sp-2); padding: var(--sp-25); border: 2px solid var(--primary); border-radius: var(--radius); background: var(--primary-light); color: var(--text-title); }
.month-banner:hover { text-decoration: none; box-shadow: var(--shadow-hover); }
.month-banner.is-done { border-color: var(--success); background: var(--success-soft); }
.banner-icon { display: grid; place-items: center; width: 52px; height: 52px; flex-shrink: 0; border-radius: 50%; background: var(--primary); color: var(--on-primary); font-size: var(--fs-section); }
.is-done .banner-icon { background: var(--success); }
.banner-text { display: grid; flex: 1; min-width: 0; gap: var(--sp-05); }
.banner-text strong { font-size: var(--fs-section); }
.banner-text small { color: var(--text-body); font-size: var(--fs-md); }
.banner-arrow { flex-shrink: 0; font-size: var(--fs-section); color: var(--text-muted); }
.big-buttons { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--sp-2); }
.big-button { display: grid; justify-items: start; align-content: start; gap: var(--sp-1); min-height: 9.5rem; padding: var(--sp-25); border: 1px solid var(--line); border-radius: var(--radius); background: var(--card); box-shadow: var(--shadow-card); color: var(--text-title); }
.big-button:hover { text-decoration: none; border-color: var(--primary-ink); box-shadow: var(--shadow-hover); }
.big-button strong { font-size: var(--fs-title); line-height: 1.3; }
.big-button small { color: var(--text-body); font-size: var(--fs-md); line-height: 1.5; }
.big-icon { font-size: var(--fs-kpi); color: var(--primary-ink); }
.tone-danger .big-icon { color: var(--danger); }
.tone-danger small { color: var(--danger); }
.tone-neutral .big-icon { color: var(--text-secondary); }
@media (max-width: 480px) {
  .big-buttons { grid-template-columns: minmax(0, 1fr); }
  .big-button { min-height: 0; grid-template-columns: auto minmax(0, 1fr); align-items: center; column-gap: var(--sp-15); }
  .big-icon { grid-row: 1 / 3; }
}
</style>
