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
        <p v-if="loadError" role="alert" class="arrive">待办更新失败，当前保留上次数据。请点“刷新待办”重试。</p>
        <p v-if="!tasks.length" data-test="tasks-empty" class="arrive">当前没有待处理的事项。</p>
        <article v-for="task in tasks" :key="task.key" class="today-task" :data-test="'task-' + task.key">
          <RouterLink :to="task.to" class="today-task-link">
            <span><strong>{{ task.title }}</strong><small>{{ task.detail }}</small></span>
            <span class="task-go">去处理 <UIcon name="i-lucide-chevron-right" /></span>
          </RouterLink>
          <!-- 收完的那户滑走、后面的补上来（简洁模式里只淡出淡入，不位移） -->
          <TransitionGroup v-if="task.rows?.length" tag="ul" name="list" class="task-rooms list-host" @before-leave="pinLeaving">
            <li v-for="row in task.rows.slice(0, 3)" :key="row.lease_id">
              <!-- 收房租这一类：点了就在这里收，不再绕到房间页去找「登记收款」 -->
              <button v-if="task.key === 'rent'" type="button" class="task-room-pay" :data-test="'pay-' + row.lease_id" @click="collect(row.bill.id, task.rows)">
                <span>{{ row.courtyard_name }} {{ row.room_no }} · {{ row.tenant_name || '未填租客' }} · 还差 {{ money(row.bill.remaining) }}</span>
                <span class="task-room-pay-go"><UIcon name="i-lucide-circle-dollar-sign" />收款</span>
              </button>
              <RouterLink v-else :to="{ path: '/meters', query: { period: loadedPeriod, lease_id: row.lease_id } }">{{ row.courtyard_name }} {{ row.room_no }} · {{ row.tenant_name || '未填租客' }}</RouterLink>
            </li>
          </TransitionGroup>
        </article>
      </section>
      <RouterLink to="/monthly" class="month-banner pressable" :class="{ 'is-done': !step }" data-test="month-banner">
        <!-- 本月走完是这一屏最大的好消息：底色慢慢转绿，勾画出来 -->
        <span class="banner-icon"><UIcon :name="step ? 'i-lucide-list-checks' : 'i-lucide-check'" :class="{ 'draw-check': !step }" /></span>
        <span class="banner-text">
          <strong>{{ step ? `本月第 ${step.no} 步：${step.title}` : (hasRooms ? '本月抄表、出账和收租已完成' : '本月没有在租的房间') }}</strong>
          <small>{{ step ? step.status : '点这里查看本月三步的明细' }}</small>
        </span>
        <UIcon name="i-lucide-chevron-right" class="banner-arrow" />
      </RouterLink>
      <nav class="big-buttons" aria-label="常用操作">
        <RouterLink v-for="item in buttons" :key="item.label" :to="item.to" class="big-button pressable" :class="'tone-' + item.tone" :data-test="'big-' + item.key">
          <UIcon :name="item.icon" class="big-icon" />
          <strong>{{ item.label }}</strong>
          <small>{{ item.sub }}</small>
        </RouterLink>
      </nav>
    </template>
    <PaymentDrawer v-model="paymentOpen" :bill-id="paymentBill" :next-bill-id="nextPaymentBill" @success="load" @next="openPayment" @reopen="openPayment" />
  </div>
</template>
<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { pinLeaving } from '../utils/motion'
import { getDashboardStats, getMonthlyTasks } from '../api'
import { money, periodStr, todayStr } from '../utils/format'
import { currentStep, monthlySteps } from '../utils/monthlyTasks'
import { useMetaStore } from '../stores/meta'
import PageHeader from '../components/ui/PageHeader.vue'
import LoadState from '../components/ui/LoadState.vue'
import IntegrityAlert from '../components/IntegrityAlert.vue'
import PaymentDrawer from '../components/PaymentDrawer.vue'

const stats = ref({}), rows = ref([])
const loadedPeriod = ref('')
const loaded = ref(false), loading = ref(false), loadError = ref(null)
// 业务日期按服务器时钟（上海时区），meta 取到 config 时才校准：依赖 meta.config，校准后重算
const meta = useMetaStore()
const todayText = computed(() => {
  void meta.config
  void nowTick.value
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
    { key: 'refund', show: k.deposit_refund_pending > 0 || k.deposit_overpaid_pending > 0, title: '有押金还没退给租客', detail: `押金 ${money(k.deposit_refund_pending ?? 0)}，多交的房租 ${money(k.deposit_overpaid_pending ?? 0)}`, to: '/bills?status=refund_pending' },
  ].filter((task) => task.show)
})

const buttons = computed(() => {
  const k = stats.value.kpi || {}
  const vacant = stats.value.room_status?.vacant ?? 0
  const overdueCount = k.overdue_count ?? 0
  return [
    { key: 'meter', label: '抄表', icon: 'i-lucide-clipboard-check', to: { path: '/meters', query: { period: loadedPeriod.value } }, tone: 'primary', sub: hasRooms.value ? stepOf('meter').status : '没有要抄的房间' },
    // 收房租去本月待办：那里每户一个「收款」，点了就收（看板是找房间用的，从那里收要多走几步）
    { key: 'rent', label: '收房租', icon: 'i-lucide-hand-coins', to: { path: '/monthly', query: { period: loadedPeriod.value } }, tone: 'primary', sub: stepOf('rent').status },
    // 按钮上说几笔，点进去就是那几笔：有过期的看过期的，没有再看全部没收齐的
    { key: 'owe', label: '谁还欠钱', icon: 'i-lucide-circle-alert', to: overdueCount ? '/bills?status=overdue' : '/bills?status=unpaid', tone: overdueCount ? 'danger' : 'neutral', sub: overdueCount ? `${overdueCount} 笔过了交钱的日子，共 ${money(k.overdue_amount)}` : '没有过期的，看看还没收齐的' },
    { key: 'vacant', label: '哪间房空着', icon: 'i-lucide-house', to: '/board?status=vacant', tone: 'neutral', sub: vacant ? `${vacant} 间空着，可以出租` : '没有空房' },
  ]
})

// 「开着」和「收哪张」分开：收完款弹窗关了，收据上的「下一笔待收」还要知道刚收的是哪一张
const paymentBill = ref(null)
const paymentQueue = ref([])
const paymentOpen = ref(false)
const openPayment = (id) => { paymentBill.value = id; paymentOpen.value = true }
const nextPaymentBill = computed(() => {
  const at = paymentQueue.value.indexOf(paymentBill.value)
  return at >= 0 ? paymentQueue.value[at + 1] ?? null : null
})
// 收完一户，收据上直接「下一笔待收」接着收这一类里的下一户
function collect(billId, rows) {
  paymentQueue.value = rows.map((row) => row.bill?.id).filter(Boolean)
  openPayment(billId)
}

let loadVersion = 0
let loadedAt = 0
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
    loadedAt = Date.now()
  } catch (error) {
    if (version === loadVersion) loadError.value = error
  } finally {
    if (version === loadVersion) loading.value = false
  }
}
// 手机把页面放在后台，第二天再打开时页面不会重新挂载：回到前台且隔了一阵，就自己刷新待办和日期
const nowTick = ref(Date.now())
function onVisible() {
  if (document.visibilityState !== 'visible') return
  nowTick.value = Date.now()
  if (!loading.value && Date.now() - loadedAt > 5 * 60 * 1000) load()
}
onMounted(() => { load(); document.addEventListener('visibilitychange', onVisible) })
onBeforeUnmount(() => { ++loadVersion; document.removeEventListener('visibilitychange', onVisible) })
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
.task-room-pay { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-15); width: 100%; min-height: var(--control-height); padding-block: var(--sp-1); color: var(--text-body); text-align: start; cursor: pointer; }
.task-room-pay > span:first-child { min-width: 0; overflow-wrap: anywhere; }
.task-room-pay-go { display: inline-flex; flex: none; align-items: center; gap: var(--sp-05); min-height: var(--control-height); padding: 0 var(--sp-15); border-radius: var(--radius-control); background: var(--primary); color: var(--on-primary); font-weight: 600; }
.task-room-pay:hover .task-room-pay-go { background: var(--primary-hover); }
.month-banner { display: flex; align-items: center; gap: var(--sp-2); padding: var(--sp-25); border: 2px solid var(--primary); border-radius: var(--radius); background: var(--primary-light); color: var(--text-title); }
.month-banner:hover { text-decoration: none; box-shadow: var(--shadow-hover); }
.month-banner, .banner-icon { transition: background-color var(--dur-slow) var(--ease-out), border-color var(--dur-slow) var(--ease-out), box-shadow var(--dur-fast) var(--ease-out), scale var(--dur-fast) var(--ease-out); }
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
