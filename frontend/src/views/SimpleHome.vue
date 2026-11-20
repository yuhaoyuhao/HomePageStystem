<template>
  <div class="simple-home">
    <PageHeader title="首页" :description="'今天是 ' + todayText">
      <template #actions><UButton color="neutral" variant="outline" :loading="loading" data-test="refresh-tasks" @click="load">刷新待办</UButton></template>
    </PageHeader>
    <LoadState v-if="!loaded" :error="loadError" :loading="loading" error-description="数据没取到，请检查网络后点重试" @retry="load" />
    <template v-else>
      <IntegrityAlert v-if="stats.integrity" :integrity="stats.integrity" @checked="stats.integrity = $event" />
      <section class="page-card today-tasks" aria-labelledby="today-tasks-title">
        <div class="panel-header"><h2 id="today-tasks-title">今天要办什么</h2><span class="text-muted">{{ tasks.length }} 类待办</span></div>
        <p v-if="loadError" role="alert">待办更新失败，当前保留上次数据。请点“刷新待办”重试。</p>
        <p v-if="!tasks.length" data-test="tasks-empty">当前没有待处理的事项。</p>
        <article v-for="task in tasks" :key="task.key" class="today-task" :data-test="'task-' + task.key">
          <RouterLink :to="task.to" class="today-task-link">
            <span><strong>{{ task.title }}</strong><small>{{ task.detail }}</small></span>
            <span class="task-go">去处理 <UIcon name="i-lucide-chevron-right" /></span>
          </RouterLink>
          <ul v-if="task.rows?.length" class="task-rooms">
            <li v-for="row in task.rows.slice(0, 3)" :key="row.lease_id">
              <RouterLink :to="task.key === 'meter' ? { path: '/meters', query: { period: loadedPeriod, lease_id: row.lease_id } } : '/rooms/' + row.room_id">{{ row.courtyard_name }} {{ row.room_no }} · {{ row.tenant_name || '未填租客' }}<template v-if="task.key === 'rent'"> · 还差 {{ money(row.bill.remaining) }}</template></RouterLink>
            </li>
          </ul>
        </article>
      </section>
      <RouterLink to="/monthly" class="month-banner" :class="{ 'is-done': !step }" data-test="month-banner">
        <span class="banner-icon"><UIcon :name="step ? 'i-lucide-list-checks' : 'i-lucide-check'" /></span>
        <span class="banner-text">
          <strong>{{ step ? `本月第 ${step.no} 步：${step.title}` : (hasRooms ? '本月抄表、出账和收租已完成' : '本月没有在租的房间') }}</strong>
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
import { money, periodStr, todayStr } from '../utils/format'
import { currentStep, monthlySteps } from '../utils/monthlyTasks'
import { useMetaStore } from '../stores/meta'
import PageHeader from '../components/ui/PageHeader.vue'
import LoadState from '../components/ui/LoadState.vue'
import IntegrityAlert from '../components/IntegrityAlert.vue'

const stats = ref({}), rows = ref([])
const loadedPeriod = ref('')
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
const tasks = computed(() => {
  const k = stats.value.kpi || {}, meter = stepOf('meter'), bill = stepOf('bill'), rent = stepOf('rent')
  return [
    { key: 'overdue', show: k.overdue_count > 0, title: `${k.overdue_count} 笔已经过了交钱的日子`, detail: `共 ${money(k.overdue_amount)} 未收齐`, to: '/bills?status=overdue' },
    { key: 'expired', show: k.expired_pending > 0, title: `${k.expired_pending} 份合同到期还没办退租`, detail: '房间仍有人占用，请办理续约或退租', to: '/leases?status=expired' },
    { key: 'meter', show: meter.pending.length > 0, title: `${meter.pending.length} 户还没录完水电`, detail: '先抄电表、录水费，再收齐房租', rows: meter.pending, to: { path: '/meters', query: { period: loadedPeriod.value } } },
    { key: 'bill', show: bill.pending.length > 0, title: `${bill.pending.length} 户还没出账单`, detail: '到本月待办查看并生成账单', to: { path: '/monthly', query: { period: loadedPeriod.value } } },
    { key: 'rent', show: rent.pending.length > 0, title: `${rent.pending.length} 户本月房租还没收齐`, detail: rent.status, rows: rent.pending, to: { path: '/monthly', query: { period: loadedPeriod.value } } },
    { key: 'expiring', show: k.expiring_30 > 0, title: `${k.expiring_30} 份合同快到期`, detail: `${k.reminder_days ?? 30} 天内到期，请联系租客确认安排`, to: `/leases?expiring_within=${k.reminder_days ?? 30}` },
    { key: 'repair', show: k.repair_open > 0, title: `${k.repair_open} 项报修还没处理完`, detail: '查看问题并跟进维修', to: '/repairs?status=open' },
    { key: 'refund', show: k.deposit_refund_pending > 0 || k.deposit_overpaid_pending > 0, title: '有结算好的钱还没退', detail: `押金 ${money(k.deposit_refund_pending ?? 0)}，多缴 ${money(k.deposit_overpaid_pending ?? 0)}`, to: '/bills?status=refund_pending' },
  ].filter((task) => task.show)
})

const buttons = computed(() => {
  const k = stats.value.kpi || {}
  const vacant = stats.value.room_status?.vacant ?? 0
  const overdueCount = k.overdue_count ?? 0
  return [
    { key: 'meter', label: '抄电表', icon: 'i-lucide-clipboard-check', to: '/meters', tone: 'primary', sub: hasRooms.value ? stepOf('meter').status : '没有要抄的房间' },
    { key: 'rent', label: '收房租', icon: 'i-lucide-hand-coins', to: '/board', tone: 'primary', sub: stepOf('rent').status },
    { key: 'owe', label: '谁还欠钱', icon: 'i-lucide-circle-alert', to: '/bills?status=unpaid', tone: overdueCount ? 'danger' : 'neutral', sub: overdueCount ? `${overdueCount} 笔过了交钱的日子，共 ${money(k.overdue_amount)}` : '查看全部还没收齐的账单' },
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
    loadedPeriod.value = monthly?.period || periodStr()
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
.today-task + .today-task { border-top: 1px solid var(--line); }
.today-task-link { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--sp-1); min-height: var(--control-height); padding-block: var(--sp-15); }
.today-task-link > span:first-child { display: grid; min-width: 0; gap: var(--sp-05); }
.today-task-link strong { color: var(--text-title); font-size: var(--fs-section); }
.today-task-link small { color: var(--text-secondary); font-size: var(--fs-md); }
.task-go { display: inline-flex; align-items: center; gap: var(--sp-05); white-space: nowrap; }
.task-rooms { margin: 0 0 var(--sp-1); padding: 0; list-style: none; }
.task-rooms a { display: flex; align-items: center; min-height: var(--control-height); padding-block: var(--sp-1); overflow-wrap: anywhere; }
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
