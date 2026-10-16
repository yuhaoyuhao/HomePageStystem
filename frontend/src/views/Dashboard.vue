<template>
  <div>
    <PageHeader title="工作台" description="先处理今天的事项，再看本月经营">
      <template #actions><UButton color="neutral" variant="outline" icon="i-lucide-sparkles" data-test="enter-simple" @click="appStore.setSimpleHome(true)">简洁首页</UButton><UButton color="neutral" variant="outline" to="/reports">查看报表</UButton><UButton to="/leases/create">新签合同</UButton></template>
    </PageHeader>
    <div class="filter-bar dashboard-period"><PeriodInput v-model="selectedPeriod" aria-label="经营账期" /><span class="text-muted text-12">押金不计入经营收入 · 房态与待办按今日统计</span></div>
    <LoadState v-if="!ready" :error="loadError" :loading="loading" error-description="工作台数据加载失败，请检查网络后重试" @retry="retryLoad()" />
    <template v-else>
      <div v-if="refreshing || refreshError" class="dashboard-refresh-status" :class="{ 'is-error': refreshError }" :role="refreshError ? 'alert' : 'status'" data-test="dashboard-refresh-status">
        <UIcon :name="refreshError ? 'i-lucide-circle-alert' : 'i-lucide-refresh-cw'" />
        <span v-if="refreshing" data-test="dashboard-refreshing">正在更新 {{ loadTargetPeriod }}，当前保留 {{ displayPeriod }} 数据…</span>
        <template v-else>
          <span data-test="dashboard-refresh-error">账期 {{ loadTargetPeriod }} 更新失败，已保留 {{ displayPeriod }} 数据。</span>
          <UButton color="neutral" variant="outline" @click="retryLoad(loadTargetPeriod)">重试</UButton>
        </template>
      </div>
      <IntegrityAlert v-if="stats.integrity" :integrity="stats.integrity" @checked="onIntegrityChecked" />
      <p v-if="periodNotBilled" class="period-not-billed" data-test="period-not-billed">{{ displayPeriod }} 还没有出账，应收、已收与回收率暂时都是 0；在租房间的租金单要先在<RouterLink :to="'/bills?period=' + displayPeriod">账单管理</RouterLink>里生成。</p>
      <div class="kpi-strip" :class="{ 'kpi-strip-long': hasLongKpi }">
        <RouterLink v-for="card in primaryCards" :key="card.label" :to="card.to" class="kpi-item kpi-card"><div class="kpi-label"><UIcon :name="card.icon" />{{ card.label }}</div><div class="kpi-value num" :class="{ 'kpi-long': isLongKpiText(card.value) }" data-test="kpi-value">{{ card.value }}</div><div class="kpi-note">{{ card.sub }}<span v-if="card.delta != null" class="kpi-delta"> · {{ card.delta > 0 ? '+' : '' }}{{ card.delta }}% 较上期</span></div></RouterLink>
      </div>
      <div class="dashboard-layout">
        <section class="page-card dashboard-context dashboard-tasks"><div class="panel-header"><h2>今日待办</h2></div>
          <div v-for="group in taskGroups" :key="group.key" class="todo-group">
            <div class="todo-group-label" :class="'todo-group-' + group.key"><i />{{ group.label }}</div>
            <RouterLink v-for="task in group.tasks" :key="task.label" :to="task.to" class="task-row kpi-card">
              <span class="task-icon" :class="'task-' + task.tone"><UIcon :name="task.icon" /></span><div class="task-description"><strong>{{ task.label }}</strong><small>{{ task.sub }}</small></div><span class="task-value num">{{ task.value }}</span><UIcon name="i-lucide-chevron-right" />
            </RouterLink>
          </div>
        </section>
        <div class="dashboard-main">
          <section class="page-card panel-key">
            <div class="panel-header"><h2>本账期收款进度</h2><span class="text-muted text-12">单位：元</span></div>
            <div v-if="stats.courtyard_collection?.length" class="collection-list">
              <div v-for="courtyard in stats.courtyard_collection" :key="courtyard.id" class="collection-row">
                <span class="collection-name">{{ courtyard.name }}</span><div><div class="collection-track"><span :style="{ width: Math.min(100, Math.max(0, courtyard.recovery_rate || 0)) + '%' }" /></div><div class="collection-amount num"><span>已收 {{ money(courtyard.amount_received) }}</span><span class="collection-due">应收 {{ money(courtyard.amount_due) }}</span></div></div><strong class="num">{{ courtyard.recovery_rate == null ? '暂无应收' : rateText(courtyard.recovery_rate) }}</strong>
              </div>
            </div>
            <LoadState v-else empty empty-description="暂无院落或本账期记录" />
          </section>
          <section class="page-card">
            <div class="panel-header"><h2>逾期账单</h2><UButton color="neutral" variant="ghost" to="/bills?status=overdue">查看全部</UButton></div>
            <DataTable :rows="stats.overdue_bills || []" :columns="billColumns" empty-label="没有逾期账单">
              <template #room="{ row }"><RoomCode :code="row.room_no" /><div class="text-muted text-12">{{ row.courtyard_name }}</div></template>
              <template #amount_remaining="{ row }"><AmountValue :value="row.amount_remaining" tone="bad" /></template>
              <template #days_overdue="{ row }"><span class="status-badge status-error">逾期 {{ row.days_overdue }} 天</span></template>
              <template #actions="{ row }"><UButton color="primary" variant="solid" :disabled="refreshing" @click="paymentBill = row.id">收款</UButton></template>
            </DataTable>
          </section>
          <section class="page-card"><div class="panel-header"><h2>近12个月收入趋势</h2><FilterTabs v-model="trendMode" label="收入趋势显示方式" :items="[{ label: '分项', value: 'stack' },{ label: '总额', value: 'total' }]" /></div><div ref="trendRef" class="dashboard-trend" role="img" aria-label="近12个月收入趋势，可在统计报表查看月度金额明细" /></section>
          <section class="page-card"><div class="panel-header"><h2>90天内到期合同</h2><UButton color="neutral" variant="ghost" to="/leases">全部合同</UButton></div>
            <DataTable :rows="stats.expiring_leases || []" :columns="leaseColumns" empty-label="暂无即将到期合同">
              <template #room="{ row }"><RoomCode :code="row.room_no" /><span class="inline-sub">{{ row.courtyard_name }}</span></template>
              <template #days_left="{ row }"><span class="status-badge" :class="row.status === 'expired' ? 'status-error' : 'status-warning'">{{ row.status === 'expired' ? '到期待退租' : row.days_left + '天' }}</span></template>
              <template #actions="{ row }"><UButton color="neutral" variant="ghost" :to="'/leases/'+row.id">查看合同</UButton></template>
            </DataTable>
          </section>
          <section v-if="stats.open_repairs?.length" class="page-card"><div class="panel-header"><h2>未处理报修</h2><UButton color="neutral" variant="ghost" to="/repairs">全部工单</UButton></div><DataTable :rows="stats.open_repairs" :columns="repairColumns"><template #status="{ row }"><StatusBadge :map="REPAIR_STATUS" :status="row.status" /></template><template #actions="{ row }"><UButton color="neutral" variant="ghost" :to="{ path: '/repairs', query: { keyword: row.order_no } }">查看工单</UButton></template></DataTable></section>
        </div>
        <div class="dashboard-extra"><section class="page-card"><h2>房间状态分布</h2><div ref="roomRef" class="dashboard-chart" role="img" aria-label="房间状态分布，可在房态看板查看各房间状态" /></section><section class="page-card"><h2>近6个月应收与实收</h2><div ref="dueRef" class="dashboard-chart" role="img" aria-label="近6个月应收与实收对比，可在统计报表查看月度金额明细" /></section></div>
        <section class="page-card dashboard-context dashboard-payments"><div class="panel-header"><h2>最近收付</h2><UButton color="neutral" variant="ghost" to="/bills">查看账单</UButton></div>
            <div v-for="payment in stats.recent_payments || []" :key="payment.id" class="payment-activity">
              <span class="activity-icon" :class="payment.direction === 'out' ? 'activity-out' : 'activity-in'"><UIcon :name="payment.direction === 'out' ? 'i-lucide-arrow-up-from-line' : 'i-lucide-arrow-down-to-line'" /></span>
              <div><strong>{{ payment.direction === 'out' ? '退款' : '收款' }} · {{ payment.room_no || '—' }}</strong><small>{{ PAY_METHOD[payment.pay_method] || payment.pay_method }} · {{ (payment.paid_at || '').replace('T',' ').slice(5,16) }}</small><span class="num" :class="payment.direction === 'out' ? 'text-danger' : 'text-success'">{{ payment.direction === 'out' ? '−' : '+' }}{{ money(payment.amount) }}</span><small v-if="payment.remark" class="payment-remark">备注：{{ payment.remark }}</small></div>
            </div>
            <p v-if="!stats.recent_payments?.length" class="text-muted">暂无收付记录</p>
          </section>
      </div>
    </template>
    <PaymentDrawer v-model="paymentOpen" :bill-id="paymentBill" @success="retryLoad()" />
  </div>
</template>
<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { getDashboardStats } from '../api'
import { isLongKpiText, money, percentText, periodStr, rateText, PAY_METHOD, REPAIR_STATUS, ROOM_STATUS } from '../utils/format'
import echarts, { chartTokens, baseTooltip, axisX, axisY, legend, emptyChartOption, bindThemeChange, withAlpha } from '../utils/echarts'
import PageHeader from '../components/ui/PageHeader.vue'
import DataTable from '../components/ui/DataTable.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import RoomCode from '../components/ui/RoomCode.vue'
import StatusBadge from '../components/ui/StatusBadge.vue'
import FilterTabs from '../components/ui/FilterTabs.vue'
import LoadState from '../components/ui/LoadState.vue'
import PeriodInput from '../components/ui/PeriodInput.vue'
import IntegrityAlert from '../components/IntegrityAlert.vue'
import PaymentDrawer from '../components/PaymentDrawer.vue'
import { useAppStore } from '../stores/app'
const appStore = useAppStore()
const stats = reactive({}), selectedPeriod = ref(periodStr()), loadedPeriod = ref(null), loadTargetPeriod = ref(''), trendMode = ref('stack'), ready = ref(false), loading = ref(false), loadError = ref(null)
const trendRef = ref(null), roomRef = ref(null), dueRef = ref(null), paymentBill = ref(null)
const paymentOpen = computed({ get: () => paymentBill.value != null, set: value => { if (!value) paymentBill.value = null } })
const displayPeriod = computed(() => loadedPeriod.value || selectedPeriod.value || periodStr())
const refreshing = computed(() => ready.value && loading.value)
const refreshError = computed(() => ready.value ? loadError.value : null)
const onIntegrityChecked = integrity => { stats.integrity = integrity }
function monthDelta(key) {
  const data = stats.due_vs_received
  if (!data?.months?.length || data.months.length < 2 || data.months.at(-1) >= periodStr()) return null
  const previous = Number(data[key]?.at(-2) || 0)
  return previous ? Math.round((Number(data[key]?.at(-1) || 0) - previous) / previous * 1000) / 10 : null
}
// 已收与回收率都按账期统计（含部分收款的单），跳到该账期的全部账单，列表汇总的「经营已收」与卡片是同一口径。
// 以前「已收」跳 status=paid，部分收款的单不见了、押金单反而出现（C-13）
// 账期还没出账：有在租房间却一张单都没有，应收与回收率全是 0，旁边又挂着几十笔逾期，看着像系统坏了（L-1）
const periodNotBilled = computed(() => Number(stats.kpi?.month_due || 0) === 0 && (stats.room_status?.rented ?? 0) > 0)
const primaryCards = computed(() => {
  const k = stats.kpi || {}
  const period = displayPeriod.value
  return [
    { label: period === periodStr() ? '本月应收' : '账期应收', value: money(k.month_due), icon: 'i-lucide-wallet', sub: period + '账期账单', delta: monthDelta('due'), to: '/bills?period=' + period },
    { label: period === periodStr() ? '本月已收' : '账期已收', value: money(k.month_received), icon: 'i-lucide-badge-check', sub: '本账期已收金额', delta: monthDelta('received'), to: '/bills?period=' + period },
    { label: '回收率', value: rateText(k.recovery_rate), icon: 'i-lucide-chart-pie', sub: k.recovery_rate == null ? '暂无应收' : '已收 / 应收', to: '/bills?period=' + period },
    { label: '入住率', value: percentText(k.occupancy_rate), icon: 'i-lucide-house', sub: '在租 ' + (stats.room_status?.rented ?? 0) + ' / ' + (k.rentable_rooms ?? '—') + ' 间可租', to: '/board' },
  ]
})
const hasLongKpi = computed(() => primaryCards.value.some(card => isLongKpiText(card.value)))
const tasks = computed(() => {
  const k = stats.kpi || {}
  return [
    // 前四项数量为 0 就不列：「到期待退租 0 份」对房东没有任何行动价值，只是占一行。
    // 待退押金是例外，恒定显示 —— 0 时写「没有待退押金」是一句「已检查、无异常」的确认。
    { label: '逾期账单', hidden: !(k.overdue_count ?? 0), value: (k.overdue_count ?? 0) + '笔', sub: money(k.overdue_amount) + ' 待催缴', tone: 'error', icon: 'i-lucide-circle-alert', to: '/bills?status=overdue' },
    { label: '到期待退租', hidden: !(k.expired_pending ?? 0), value: (k.expired_pending ?? 0) + '份', sub: '仍占用房间，需办理续约或退租', tone: 'warning', icon: 'i-lucide-calendar-clock', to: '/leases?status=expired' },
    { label: (k.reminder_days ?? 30) + '天内到期', hidden: !(k.expiring_30 ?? 0), value: (k.expiring_30 ?? 0) + '份', sub: '跟进续约与租期安排', tone: 'info', icon: 'i-lucide-calendar', to: '/leases?expiring=1' },
    { label: '未处理报修', hidden: !(k.repair_open ?? 0), value: (k.repair_open ?? 0) + '项', sub: '今年维修支出 ' + money(k.repair_year_cost), tone: 'info', icon: 'i-lucide-wrench', to: '/repairs?status=open' },
    { label: '待退押金', value: money(k.deposit_refund_pending), sub: Number(k.deposit_overpaid_pending) > 0 ? '另有待退多缴 ' + money(k.deposit_overpaid_pending) + '，未含在上数' : Number(k.deposit_refund_pending) > 0 ? '退租已结算，待登记退款' : '没有待退押金', tone: 'info', icon: 'i-lucide-shield-check', to: '/bills?status=refund_pending' },
  ]
})
// 待办按紧急度分三层（原型：需要今天处理 / 本周内 / 不急但别忘）。
// 平铺一个列表时，房东得自己判断哪件最急 —— 而 tone 本来就分好了三档。
// 空组不渲染：没有待退租就别占一行标题。
const taskGroups = computed(() => {
  const live = tasks.value.filter((t) => !t.hidden)
  return [
    { key: 'error', label: '需要今天处理', tasks: live.filter((t) => t.tone === 'error') },
    { key: 'warning', label: '本周内', tasks: live.filter((t) => t.tone === 'warning') },
    { key: 'info', label: '不急，但别忘', tasks: live.filter((t) => t.tone === 'info') },
  ].filter((group) => group.tasks.length)
})

const billColumns = [{ key: 'room', label: '房间' },{ key: 'tenant_name', label: '租客' },{ key: 'period', label: '账期' },{ key: 'amount_remaining', label: '待收金额', align: 'right' },{ key: 'days_overdue', label: '状态' },{ key: 'actions', label: '操作' }]
const leaseColumns = [{ key: 'room', label: '房间' },{ key: 'tenant_name', label: '租客' },{ key: 'tenant_phone', label: '电话' },{ key: 'end_date', label: '到期日' },{ key: 'days_left', label: '状态' },{ key: 'actions', label: '操作' }]
const repairColumns = [{ key: 'order_no', label: '工单号' },{ key: 'room_no', label: '房间' },{ key: 'title', label: '问题' },{ key: 'status', label: '状态' },{ key: 'actions', label: '操作' }]
let charts = [], unbindTheme, disposed = false, loadVersion = 0
function disposeCharts() { charts.forEach(chart => chart.dispose()); charts = [] }
function chartIsUsable(chart) { return chart && (typeof chart.isDisposed !== 'function' || !chart.isDisposed()) }
function setChartOption(chart, option) { chart.setOption(option, { notMerge: true }) }
function renderCharts() {
  if (!ready.value || !trendRef.value || !roomRef.value || !dueRef.value) return
  if (charts.length !== 3 || charts.some(chart => !chartIsUsable(chart))) {
    disposeCharts()
    charts = [echarts.init(trendRef.value), echarts.init(roomRef.value), echarts.init(dueRef.value)]
  }
  const t = chartTokens()
  const trend = stats.income_trend || { months: [], rent: [], utility: [], other: [] }
  const chart = charts[0]
  if (!trend.months.length || ![...trend.rent,...trend.utility,...trend.other].some(Number)) setChartOption(chart, emptyChartOption(t))
  else setChartOption(chart, {
    animation: false, tooltip: { trigger: 'axis', ...baseTooltip(t), valueFormatter: money }, legend: legend(t),
    grid: { left: 16, right: 16, top: 26, bottom: t.font + 20, containLabel: true }, xAxis: axisX(t, trend.months), yAxis: axisY(t, { formatter: money }),
    series: trendMode.value === 'total'
      ? [{ name: '总收入', type: 'line', smooth: true, data: trend.months.map((_,i) => Number(trend.rent[i]) + Number(trend.utility[i]) + Number(trend.other[i])), itemStyle: { color: t.primary }, areaStyle: { color: withAlpha(t.primary, .1) } }]
      : ['rent','utility','other'].map((key,index) => ({ name: ['租金','水电','其他'][index], type: 'line', smooth: true, stack: 'income', data: trend[key], itemStyle: { color: [t.primary,t.success,t.muted][index] }, areaStyle: { color: withAlpha([t.primary,t.success,t.muted][index], .08) } })),
  })
  const roomChart = charts[1]
  const rooms = Object.entries(stats.room_status || {}).filter(([,value]) => value > 0).map(([key,value]) => ({ name: ROOM_STATUS[key]?.label || key, value, itemStyle: { color: { vacant:t.muted,booked:t.info,rented:t.success,repairing:t.warning,disabled:t.axisLine }[key] || t.muted } }))
  // 甜甜圈把 label 关掉了，5 个状态只能靠 hover 才读得出数；横向条让状态名在左、数字在右，可直接读
  setChartOption(roomChart, rooms.length ? {
    animation: false,
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, ...baseTooltip(t) },
    grid: { left: 8, right: 16, top: 8, bottom: 8, containLabel: true },
    // 值域要留出右侧标签的空间：不给 max，最长那条会顶满整个值域，标签被挤出容器外看不见
    xAxis: { type: 'value', show: false, max: Math.max(...rooms.map(r => r.value)) * 1.15 },
    yAxis: { type: 'category', inverse: true, data: rooms.map(r => r.name), axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: t.secondary, fontSize: t.font } },
    series: [{ type: 'bar', data: rooms.map(r => r.value), barWidth: 10, itemStyle: { borderRadius: 999, color: params => rooms[params.dataIndex].itemStyle.color }, label: { show: true, position: 'right', color: t.secondary, fontSize: t.font, formatter: '{c} 间' } }],
  } : emptyChartOption(t))
  const dueChart = charts[2], comparison = stats.due_vs_received || { months: [], due: [], received: [] }
  setChartOption(dueChart, comparison.months.length && [...comparison.due,...comparison.received].some(Number) ? {
    animation: false, tooltip: { trigger: 'axis', ...baseTooltip(t), valueFormatter: money }, legend: legend(t),
    grid: { left: 16, right: 16, top: 26, bottom: t.font + 20, containLabel: true }, xAxis: axisX(t, comparison.months), yAxis: axisY(t, { formatter: money }),
    // 应收与实收是「目标 vs 实际」：并排两根柱高度几乎一样，读不出回收情况；
    // 改成浅柱(应收) + 深线(已收)叠在同一坐标上，缺口一眼可见。
    series: [
      { name: '应收', type: 'bar', data: comparison.due, itemStyle: { color: t.primarySoft }, barMaxWidth: 38, z: 1 },
      { name: '已收', type: 'line', data: comparison.received, itemStyle: { color: t.primary }, lineStyle: { width: 2.5 }, symbol: 'circle', symbolSize: 6, smooth: false, z: 2 },
    ],
  } : emptyChartOption(t))
}
async function retryLoad(period = selectedPeriod.value || periodStr()) {
  if (disposed) return
  const requestedPeriod = period || periodStr()
  const version = ++loadVersion
  loadTargetPeriod.value = requestedPeriod
  loading.value = true
  loadError.value = null
  try {
    const data = await getDashboardStats({ period: requestedPeriod })
    if (disposed || version !== loadVersion) return
    Object.assign(stats, data || {})
    loadedPeriod.value = data?.period || requestedPeriod
    ready.value = true
    await nextTick()
    if (!disposed && version === loadVersion) renderCharts()
  } catch (error) {
    if (!disposed && version === loadVersion) loadError.value = error
  } finally {
    if (!disposed && version === loadVersion) loading.value = false
  }
}
watch(selectedPeriod, period => retryLoad(period))
watch(trendMode, () => renderCharts())
function resize() { charts.forEach(chart => chart.resize()) }
onMounted(() => { window.addEventListener('resize', resize); unbindTheme = bindThemeChange(() => !disposed && ready.value && renderCharts()); retryLoad(selectedPeriod.value) })
onBeforeUnmount(() => { disposed = true; ++loadVersion; disposeCharts(); window.removeEventListener('resize', resize); unbindTheme?.() })
</script>
<style scoped>
/* 工作台的主体是「今天该干什么」，不是「我的经营数据」：
   待办从侧栏提到主列顶部，占据首屏第一眼；收款进度等经营数据退到侧栏（D-19 同源判断）。
   只改视觉权重不动 DOM 顺序 —— 测试已锁定「今日待办 < 本账期收款进度」的顺序语义。 */
.dashboard-layout { display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(320px, .85fr); grid-template-rows: auto auto auto; gap: var(--sp-2); align-items: start; }
.dashboard-main { display: grid; min-width: 0; gap: var(--sp-2); align-content: start; grid-column: 1; grid-row: 2; }
.dashboard-context { min-width: 0; }
.dashboard-tasks { grid-column: 1; grid-row: 1; }
.dashboard-payments { grid-column: 2; grid-row: 1; }
.dashboard-extra { grid-column: 2; grid-row: 2; }
.collection-list { display: grid; gap: var(--sp-3); padding: var(--sp-15) var(--sp-0); }
.collection-row { display: grid; grid-template-columns: 90px minmax(0,1fr) 72px; gap: var(--sp-15); align-items: start; font-size: var(--fs-xs); }
.collection-name { color: var(--text-title); }.collection-row > strong { text-align: right; font-weight: 500; }
.collection-track { height: 9px; background: var(--primary-light); border-radius: var(--radius-xs); overflow: hidden; margin-top: var(--sp-05); }.collection-track span { display: block; height: 100%; background: var(--primary-mid); }
/* 已收 / 应收分两行：窄容器里折行时不会只剩一个孤零零的「/」，宽容器也多一层口径 */
.collection-amount { margin-top: var(--sp-05); display: flex; flex-direction: column; align-items: flex-end; gap: var(--sp-0); font-size: var(--fs-2xs); white-space: nowrap; }
.collection-due { color: var(--text-muted); }
/* 分组标题：色点 + 文案。用颜色而不是加粗来分档，是因为三组的差别在「多急」不在「多重」 */
.todo-group-label { display: flex; align-items: center; gap: var(--sp-1); padding: var(--sp-15) var(--sp-2) var(--sp-05); font-size: var(--fs-xs); font-weight: 650; color: var(--text-secondary); }
.todo-group-label i { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
.todo-group-error i { background: var(--danger); }
.todo-group-warning i { background: var(--warning); }
.todo-group-info i { background: var(--info); }
.todo-group + .todo-group .task-row:first-of-type { border-top: 0; }

/* 待办卡是本页主体：更宽松的行高、左侧色标、悬停时整行浮起。
   色标同时带形状（圆点）与颜色，色觉障碍和截图转灰度都还能分辨。 */
.dashboard-tasks .panel-header h2 { font-size: var(--fs-section); }
.task-row { display: flex; align-items: center; gap: var(--sp-2); padding: var(--sp-3) var(--sp-2); border-top: 1px solid var(--line-soft); color: var(--text-body); position: relative; transition: background .15s; }
.task-row::before { content: ''; position: absolute; inset-inline-start: 0; inset-block: 28%; width: var(--sp-05); border-radius: var(--radius-xs); background: transparent; transition: background .15s; }
.task-row:hover { text-decoration: none; color: var(--text-title); background: var(--fill); }
.task-row:hover::before { background: var(--primary); }
.task-icon, .activity-icon { width: 32px; height: 32px; border-radius: var(--radius-xs); display: grid; place-items: center; background: var(--info-soft); color: var(--info); flex-shrink: 0; }
.task-error { color: var(--danger); background: var(--danger-soft); }.task-warning { color: var(--warning); background: var(--warning-soft); }
.task-description { flex: 1; min-width: 0; }.task-description strong { display: block; font-size: var(--fs-sm); }.task-description small { display: block; font-size: var(--fs-2xs); color: var(--text-muted); margin-top: var(--sp-05); }
.task-value { font-size: var(--fs-sm); white-space: nowrap; }
.payment-activity { display: flex; align-items: center; gap: var(--sp-15); padding: var(--sp-15) var(--sp-0); border-top: 1px solid var(--line-soft); }
.payment-activity > div { display: grid; flex: 1; min-width: 0; grid-template-columns: minmax(0, 1fr) auto; column-gap: var(--sp-1); row-gap: var(--sp-05); }
.payment-activity strong { display: block; font-size: var(--fs-sm); }
.payment-activity small { grid-column: 1; color: var(--text-muted); font-size: var(--fs-2xs); }
.payment-activity .payment-remark { overflow-wrap: anywhere; }
.payment-activity .num { grid-column: 2; grid-row: 1 / 3; align-self: center; text-align: right; white-space: nowrap; font-size: var(--fs-sm); }
.activity-in { color: var(--success); background: var(--success-soft); }.activity-out { color: var(--danger); background: var(--danger-soft); }
.dashboard-trend { height: 230px; width: 100%; }.dashboard-chart { height: 240px; width: 100%; }.dashboard-extra { display: grid; grid-column: 1 / -1; grid-row: 3; grid-template-columns: 1fr 1fr; gap: var(--sp-2); }
.dashboard-refresh-status { display: flex; align-items: center; flex-wrap: wrap; gap: var(--sp-1); margin: 0 0 var(--sp-2); padding: var(--sp-1) var(--sp-15); border: 1px solid var(--info-border); border-radius: var(--radius-control); background: var(--info-soft); color: var(--info); font-size: var(--fs-sm); }
.dashboard-refresh-status.is-error { border-color: var(--danger-border); background: var(--danger-soft); color: var(--danger); }
.dashboard-refresh-status :deep(.app-button) { margin-left: auto; }
/* KPI 收成一条窄带：四张小卡并排、只靠发丝线分隔，不再是四张各自带边框的大卡。
   数字仍是 34px（可读性优先），但卡内留白压到一档，视觉重量让给今日待办。 */
.kpi-card:hover { text-decoration: none; }
.kpi-strip .kpi-card { container-type: inline-size; padding: var(--sp-15) var(--sp-2); border: 0; border-left: 1px solid var(--line-soft); border-radius: 0; background: var(--card); box-shadow: none; transition: background .15s; }
.kpi-strip .kpi-card:first-child { border-left: 0; }
.kpi-strip .kpi-card:hover { background: var(--fill); }
/* 窄带的容器形态与自适应字号已在 styles/index.css 全局定义，这里只补本页特有的：
   卡片是 <RouterLink>，所以有 hover 反馈；超长数字不许在字符间断开。 */
.kpi-strip .kpi-card:hover { background: var(--fill); }
.kpi-strip .kpi-value.kpi-long { overflow-wrap: normal; word-break: normal; }

/* 深色 centerpiece 的色值来自 index.css 的 --key-* 令牌（深浅两套），这里只做消费 */
.panel-key { background: linear-gradient(158deg, var(--key-bg-1), var(--key-bg-2)); color: var(--key-ink); border: 0; box-shadow: var(--key-shadow); }
.panel-key .panel-header h2 { color: var(--key-ink); }
.panel-key .text-muted { color: var(--key-ink-dim); }
.panel-key .collection-name { color: var(--key-ink); }
.panel-key .collection-track { background: var(--key-track); }
.panel-key .collection-track span { background: var(--primary-mid); }
.panel-key .collection-amount { color: var(--key-ink-dim); }
.panel-key .collection-row > strong { color: var(--key-ink); }
.panel-key :deep(.load-state) { background: transparent; }
@media (max-width: 767px) { .kpi-value { font-size: var(--fs-section); } .kpi-strip.kpi-strip-long { grid-template-columns: minmax(0,1fr); } .kpi-strip.kpi-strip-long .kpi-value.kpi-long { font-size: clamp(var(--fs-md), 8vw, var(--fs-kpi)); white-space: nowrap; overflow-wrap: normal; word-break: normal; } }
@media (max-width: 1050px) { .dashboard-layout { grid-template-columns: 1fr; grid-template-rows: auto; }.dashboard-main { grid-column: 1; grid-row: 2; }.dashboard-tasks { grid-column: 1; grid-row: 1; }.dashboard-extra { grid-column: 1; grid-row: 3; }.dashboard-payments { grid-column: 1; grid-row: 4; } }
@media (max-width: 767px) { .dashboard-extra { grid-template-columns: 1fr; }.collection-row { grid-template-columns: 68px minmax(0,1fr) 58px; }.task-value { font-size: var(--fs-xs); } }
.period-not-billed { margin: 0 0 var(--sp-2); padding: var(--sp-1) var(--sp-15); border: 1px solid var(--warning-border); border-radius: var(--radius-control); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-sm); }
</style>
