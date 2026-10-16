<template>
  <div>
    <PageHeader title="工作台" description="先处理今天的事项，再看本月经营">
      <template #actions><UButton color="neutral" variant="outline" icon="i-lucide-sparkles" data-test="enter-simple" @click="appStore.setSimpleHome(true)">简洁首页</UButton><UButton color="neutral" variant="outline" to="/reports">报表</UButton><UButton to="/leases/create">新签合同</UButton></template>
    </PageHeader>
    <div class="filter-bar dashboard-period">
      <PeriodInput v-model="selectedPeriod" aria-label="经营账期" />
      <span class="app-chip app-chip-accent num">{{ displayPeriod }} 账期</span>
      <span class="text-muted text-12">押金不计入经营收入</span>
    </div>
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

      <!-- KPI 窄带：退居次要，四格平铺，不与待办争主位 -->
      <div class="kpi-strip reveal">
        <RouterLink v-for="card in primaryCards" :key="card.label" :to="card.to" class="kpi-item kpi-card">
          <span class="kpi-label">{{ card.label }}</span>
          <span class="kpi-value num" :class="{ 'kpi-long': isLongKpiText(card.value) }" data-test="kpi-value">{{ card.value }}</span>
          <span class="kpi-note">{{ card.sub }}<span v-if="card.delta != null" class="kpi-delta"> · {{ card.delta > 0 ? '+' : '' }}{{ card.delta }}% 较上期</span></span>
        </RouterLink>
      </div>

      <!-- 主体：待办占主列，右栏是收款进度与最近收付。细节一律去各自的页面看。 -->
      <div class="dashboard-main-grid">
        <section class="page-card dashboard-tasks reveal">
          <div class="panel-header">
            <div><h2>今日待办</h2><p>{{ taskCount }} 项待处理 · 按紧急程度排列</p></div>
          </div>
          <div v-for="group in taskGroups" :key="group.key" class="todo-group">
            <div class="todo-group-label" :class="'todo-group-' + group.key"><i />{{ group.label }}</div>
            <RouterLink v-for="task in group.tasks" :key="task.label" :to="task.to" class="task-row kpi-card">
              <span class="app-icon-chip" :class="task.tone"><UIcon :name="task.icon" /></span>
              <span class="task-description"><strong>{{ task.label }}</strong><small>{{ task.sub }}</small></span>
              <span class="task-value num">{{ task.value }}</span>
              <span class="app-chip app-chip-accent task-action">去处理</span>
            </RouterLink>
          </div>
        </section>

        <div class="dashboard-side">
          <!-- 深色 centerpiece：每屏唯一一块非浅色面板。先看到回收率，再读别的 -->
          <section class="panel-key reveal">
            <div class="kc-head"><span>本账期收款进度</span><span class="app-chip num">{{ displayPeriod }}</span></div>
            <div class="kc-big num">{{ recoveryText }}</div>
            <div class="kc-bar"><i :style="{ width: recoveryWidth }" /></div>
            <div class="kc-foot">
              <span>已收 <b class="num">{{ money(kpi.month_received) }}</b></span>
              <span>应收 <b class="num">{{ money(kpi.month_due) }}</b></span>
            </div>
            <div v-if="courtyards.length" class="kc-courts">
              <div v-for="courtyard in courtyards" :key="courtyard.id" class="kc-court">
                <span>{{ courtyard.name }}</span><i><em :style="{ width: rateWidth(courtyard.recovery_rate) }" /></i><b class="num">{{ courtyard.recovery_rate == null ? '—' : rateText(courtyard.recovery_rate) }}</b>
              </div>
            </div>
          </section>

          <section class="page-card dashboard-payments reveal">
            <div class="panel-header"><h2>最近收付</h2></div>
            <div v-for="payment in stats.recent_payments || []" :key="payment.id" class="payment-activity">
              <span class="app-icon-chip" :class="payment.direction === 'out' ? 'app-icon-chip-down' : 'app-icon-chip-up'"><UIcon :name="payment.direction === 'out' ? 'i-lucide-arrow-up-from-line' : 'i-lucide-arrow-down-to-line'" /></span>
              <div><strong>{{ payment.direction === 'out' ? '退款' : '收款' }} · {{ payment.room_no || '—' }}</strong><small>{{ PAY_METHOD[payment.pay_method] || payment.pay_method }} · {{ (payment.paid_at || '').replace('T',' ').slice(5,16) }}</small><span class="num" :class="payment.direction === 'out' ? 'text-danger' : 'text-success'">{{ payment.direction === 'out' ? '−' : '+' }}{{ money(payment.amount) }}</span><small v-if="payment.remark" class="payment-remark">备注：{{ payment.remark }}</small></div>
            </div>
            <p v-if="!stats.recent_payments?.length" class="text-muted text-12">暂无收付记录</p>
          </section>
        </div>
      </div>

      <!-- 图表下沉：这是「读」的区域，不是今天的主角 -->
      <div class="dashboard-charts">
        <section class="page-card reveal">
          <div class="panel-header">
            <div><h2>近12个月收入</h2><p>单位：元 · 按到账月统计</p></div>
            <FilterTabs v-model="trendMode" label="收入趋势显示方式" :items="[{ label: '分项', value: 'stack' },{ label: '总额', value: 'total' }]" />
          </div>
          <div ref="trendRef" class="dashboard-trend" role="img" aria-label="近12个月收入趋势，可在统计报表查看月度金额明细" />
        </section>
        <section class="page-card reveal">
          <div class="panel-header"><div><h2>房态分布</h2><p>共 {{ roomTotal }} 间可租</p></div></div>
          <div class="room-stats">
            <div v-for="row in roomRows" :key="row.key" class="room-stat">
              <b class="num">{{ row.count }}</b><span>{{ row.label }}</span><i :class="'room-dot-' + row.key" />
            </div>
          </div>
        </section>
      </div>
    </template>
  </div>
</template>
<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { getDashboardStats } from '../api'
import { isLongKpiText, money, percentText, periodStr, rateText, PAY_METHOD, ROOM_STATUS } from '../utils/format'
import echarts, { chartTokens, baseTooltip, axisX, axisY, legend, emptyChartOption, bindThemeChange, withAlpha } from '../utils/echarts'
import PageHeader from '../components/ui/PageHeader.vue'
import FilterTabs from '../components/ui/FilterTabs.vue'
import LoadState from '../components/ui/LoadState.vue'
import PeriodInput from '../components/ui/PeriodInput.vue'
import IntegrityAlert from '../components/IntegrityAlert.vue'
import { useAppStore } from '../stores/app'
const appStore = useAppStore()

const stats = reactive({}), selectedPeriod = ref(periodStr()), loadedPeriod = ref(null), loadTargetPeriod = ref(''), trendMode = ref('stack'), ready = ref(false), loading = ref(false), loadError = ref(null)
const trendRef = ref(null)
const displayPeriod = computed(() => loadedPeriod.value || selectedPeriod.value || periodStr())
const refreshing = computed(() => ready.value && loading.value)
const refreshError = computed(() => ready.value ? loadError.value : null)
const kpi = computed(() => stats.kpi || {})
const courtyards = computed(() => stats.courtyard_collection || [])
const onIntegrityChecked = integrity => { stats.integrity = integrity }
function monthDelta(key) {
  const data = stats.due_vs_received
  if (!data?.months?.length || data.months.length < 2 || data.months.at(-1) >= periodStr()) return null
  const previous = Number(data[key]?.at(-2) || 0)
  return previous ? Math.round((Number(data[key]?.at(-1) || 0) - previous) / previous * 1000) / 10 : null
}
/** 回收率同时是深色卡的巨号数字与进度条宽度。应收为 0 时没有比例可言，写「暂无应收」。 */
const recoveryText = computed(() => kpi.value.recovery_rate == null ? '暂无应收' : rateText(kpi.value.recovery_rate))
const recoveryWidth = computed(() => kpi.value.recovery_rate == null ? '0%' : Math.min(100, Math.max(0, kpi.value.recovery_rate)) + '%')
const rateWidth = rate => (rate == null ? '0%' : Math.min(100, Math.max(0, rate)) + '%')
/* 房态用纯 CSS 横向行而不是图表：五个状态 + 数字本身就是一张表，画成图反而多一层要读。
   与其用色轮表达，不如让状态名和数字并排直接读。 */
const roomRows = computed(() => Object.entries(stats.room_status || {}).filter(([, count]) => Number(count) > 0).map(([key, count]) => ({ key, count, label: ROOM_STATUS[key]?.label || key })))
const roomTotal = computed(() => roomRows.value.reduce((sum, row) => sum + row.count, 0))
// 已出账时：应收、已收、回收率、在租/可租。账期还没出账时有在租房间却一张单都没有，
// 三个数全是 0，旁边又挂着几十笔逾期，看着像系统坏了（L-1）
const periodNotBilled = computed(() => Number(kpi.value.month_due || 0) === 0 && (stats.room_status?.rented ?? 0) > 0)
const primaryCards = computed(() => {
  const k = kpi.value
  const period = displayPeriod.value
  return [
    { label: period === periodStr() ? '本月应收' : '账期应收', value: money(k.month_due), sub: period + ' 账期账单', delta: monthDelta('due'), to: '/bills?period=' + period },
    { label: period === periodStr() ? '本月已收' : '账期已收', value: money(k.month_received), sub: '本账期已收金额', delta: monthDelta('received'), to: '/bills?period=' + period },
    { label: '回收率', value: rateText(k.recovery_rate), sub: k.recovery_rate == null ? '暂无应收' : '已收 / 应收', to: '/bills?period=' + period },
    { label: '入住率', value: percentText(k.occupancy_rate), sub: '在租 ' + (stats.room_status?.rented ?? 0) + ' / ' + (k.rentable_rooms ?? '—') + ' 间可租', to: '/board' },
  ]
})
const tasks = computed(() => {
  const k = kpi.value
  return [
    // 前四项数量为 0 就不列：「到期待退租 0 份」对房东没有任何行动价值，只是占一行。
    // 待退押金是例外，恒定显示 —— 0 时写「没有待退押金」是一句「已检查、无异常」的确认。
    { label: '逾期账单', hidden: !(k.overdue_count ?? 0), value: (k.overdue_count ?? 0) + ' 笔', sub: money(k.overdue_amount) + ' 待催缴', tone: 'app-icon-chip-down', icon: 'i-lucide-circle-alert', to: '/bills?status=overdue' },
    { label: '到期待退租', hidden: !(k.expired_pending ?? 0), value: (k.expired_pending ?? 0) + ' 份', sub: '仍占用房间，需办理续约或退租', tone: 'app-icon-chip-warn', icon: 'i-lucide-calendar-clock', to: '/leases?status=expired' },
    { label: (k.reminder_days ?? 30) + ' 天内到期', hidden: !(k.expiring_30 ?? 0), value: (k.expiring_30 ?? 0) + ' 份', sub: '跟进续约与租期安排', tone: 'app-icon-chip-info', icon: 'i-lucide-calendar', to: '/leases?expiring=1' },
    { label: '未处理报修', hidden: !(k.repair_open ?? 0), value: (k.repair_open ?? 0) + ' 项', sub: '今年维修支出 ' + money(k.repair_year_cost), tone: 'app-icon-chip-info', icon: 'i-lucide-wrench', to: '/repairs?status=open' },
    { label: '待退押金', value: money(k.deposit_refund_pending), sub: Number(k.deposit_overpaid_pending) > 0 ? '另有待退多缴 ' + money(k.deposit_overpaid_pending) + '，未含在上数' : Number(k.deposit_refund_pending) > 0 ? '退租已结算，待登记退款' : '没有待退押金', tone: 'app-icon-chip-up', icon: 'i-lucide-shield-check', to: '/bills?status=refund_pending' },
  ]
})
// 待办按紧急度分三层（原型：需要今天处理 / 本周内 / 不急但别忘）。
// 平铺一个列表时，房东得自己判断哪件最急 —— 而 tone 本来就分好了三档。
// 空组不渲染：没有待退租就别占一行标题。
const taskGroups = computed(() => {
  const live = tasks.value.filter((t) => !t.hidden)
  return [
    { key: 'error', label: '需要今天处理', tasks: live.filter((t) => t.tone === 'app-icon-chip-down') },
    { key: 'warning', label: '本周内', tasks: live.filter((t) => t.tone === 'app-icon-chip-warn') },
    { key: 'info', label: '不急，但别忘', tasks: live.filter((t) => t.tone !== 'app-icon-chip-down' && t.tone !== 'app-icon-chip-warn') },
  ].filter((group) => group.tasks.length)
})
const taskCount = computed(() => taskGroups.value.reduce((sum, group) => sum + group.tasks.length, 0))

let charts = [], unbindTheme, disposed = false, loadVersion = 0
function disposeCharts() { charts.forEach(chart => chart.dispose()); charts = [] }
function chartIsUsable(chart) { return chart && (typeof chart.isDisposed !== 'function' || !chart.isDisposed()) }
function renderCharts() {
  if (!ready.value || !trendRef.value) return
  if (charts.length !== 1 || !chartIsUsable(charts[0])) {
    disposeCharts()
    charts = [echarts.init(trendRef.value)]
  }
  const t = chartTokens()
  const trend = stats.income_trend || { months: [], rent: [], utility: [], other: [] }
  const chart = charts[0]
  if (!trend.months.length || ![...trend.rent, ...trend.utility, ...trend.other].some(Number)) chart.setOption(emptyChartOption(t), { notMerge: true })
  else chart.setOption({
    animation: false, tooltip: { trigger: 'axis', ...baseTooltip(t), valueFormatter: money }, legend: legend(t),
    grid: { left: 16, right: 16, top: 26, bottom: t.font + 20, containLabel: true }, xAxis: axisX(t, trend.months), yAxis: axisY(t, { formatter: money }),
    series: trendMode.value === 'total'
      ? [{ name: '总收入', type: 'line', smooth: true, data: trend.months.map((_, i) => Number(trend.rent[i]) + Number(trend.utility[i]) + Number(trend.other[i])), itemStyle: { color: t.primary }, areaStyle: { color: withAlpha(t.primary, .1) } }]
      : ['rent', 'utility', 'other'].map((key, index) => ({ name: ['租金', '水电', '其他'][index], type: 'line', smooth: true, stack: 'income', data: trend[key], itemStyle: { color: [t.primary, t.success, t.muted][index] }, areaStyle: { color: withAlpha([t.primary, t.success, t.muted][index], .08) } })),
  }, { notMerge: true })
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
/* 工作台的主体是「今天该干什么」，不是「我的经营数据」。
   布局照原型：待办占主列 1.55fr，右栏 0.85fr 放收款进度与最近收付，图表整条沉到下面。
   逾期、到期、报修的明细不在这里 —— 待办那几行点进去就是已筛好的列表，
   工作台放三张表会把它变成一个报表页，「今天该做什么」反而被挤没了。 */
.dashboard-main-grid { display: grid; grid-template-columns: minmax(0, 1.55fr) minmax(0, .85fr); gap: var(--sp-2); align-items: start; }
.dashboard-side { display: grid; gap: var(--sp-2); min-width: 0; }
.dashboard-charts { display: grid; grid-template-columns: minmax(0, 1.55fr) minmax(0, .85fr); gap: var(--sp-2); margin-top: var(--sp-2); align-items: start; }
/* 中等视口必须塌成单列：右栏 minimum 会把左列挤到文字竖排 */
@media (max-width: 1150px) { .dashboard-main-grid, .dashboard-charts { grid-template-columns: 1fr; } }

/* 分组标题：色点 + 文案。用颜色而不是加粗来分档，是因为三组的差别在「多急」不在「多重」 */
.todo-group + .todo-group .task-row:first-of-type { border-top: 0; }
.task-row { display: flex; align-items: center; gap: var(--sp-2); padding: var(--sp-15) var(--sp-2); border-top: 1px solid var(--line-soft); color: var(--text-body); position: relative; transition: background .15s; }
.task-row::before { content: ''; position: absolute; inset-inline-start: 0; inset-block: 26%; width: 3px; border-radius: var(--radius-xs); background: transparent; transition: background .15s; }
.task-row:hover { text-decoration: none; color: var(--text-title); background: var(--fill); }
.task-row:hover::before { background: var(--primary); }
.task-description { flex: 1; min-width: 0; }
.task-description strong { display: block; font-size: var(--fs-sm); font-weight: 600; color: var(--text-title); }
.task-description small { display: block; font-size: var(--fs-2xs); color: var(--text-muted); margin-top: var(--sp-05); overflow-wrap: anywhere; }
.task-value { font-size: var(--fs-md); font-weight: 700; white-space: nowrap; color: var(--text-title); }
/* 行尾行动标记：整行是链接，里面不能再放按钮（button 嵌 a 无效且键盘走不到）。
   所以做成一枚琥珀 chip —— 读作「点这里」，而不是第二个可点目标。 */
.task-action { flex-shrink: 0; }
.dashboard-tasks .panel-header h2 { font-size: var(--fs-section); }

.kpi-card:hover { text-decoration: none; }
.kpi-strip .kpi-card { container-type: inline-size; padding: var(--sp-15) var(--sp-2); border: 0; border-left: 1px solid var(--line-soft); border-radius: 0; background: var(--card); box-shadow: none; transition: background .15s; }
.kpi-strip .kpi-card:first-child { border-left: 0; }
.kpi-strip .kpi-card:hover { background: var(--fill); }
.kpi-strip .kpi-value.kpi-long { overflow-wrap: normal; word-break: normal; }

/* 深色 centerpiece 的色值来自 index.css 的 --key-* 令牌（深浅两套），这里只做消费 */
.panel-key { background: linear-gradient(158deg, var(--key-bg-1), var(--key-bg-2)); color: var(--key-ink); border: 0; border-radius: var(--radius); padding: var(--sp-25); box-shadow: var(--key-shadow); }
.kc-head { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-1); font-size: var(--fs-xs); font-weight: 600; color: var(--key-ink-dim); }
.panel-key .app-chip { background: var(--key-track); color: var(--key-ink); }
.kc-big { font-size: var(--fs-hero); font-weight: 800; letter-spacing: -.035em; line-height: 1.1; margin: var(--sp-1) 0 var(--sp-15); color: var(--primary-mid); white-space: nowrap; }
.kc-bar { height: var(--sp-1); border-radius: 999px; background: var(--key-track); overflow: hidden; }
.kc-bar i { display: block; height: 100%; border-radius: 999px; background: linear-gradient(90deg, var(--primary), var(--primary-mid)); transform-origin: left; animation: app-draw 1s .25s cubic-bezier(.2, .7, .3, 1) both; }
.kc-foot { display: flex; justify-content: space-between; gap: var(--sp-1); font-size: var(--fs-xs); color: var(--key-ink-dim); margin-top: var(--sp-1); }
.kc-foot b { color: var(--key-ink); }
.kc-courts { margin-top: var(--sp-2); padding-top: var(--sp-15); border-top: 1px solid var(--key-track); display: grid; gap: var(--sp-1); }
.kc-court { display: grid; grid-template-columns: minmax(0, 1fr) var(--sp-5) var(--sp-4); gap: var(--sp-1); align-items: center; font-size: var(--fs-xs); }
.kc-court > span { color: var(--key-ink-dim); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.kc-court i { display: block; height: 5px; border-radius: 999px; background: var(--key-track); overflow: hidden; }
.kc-court em { display: block; height: 100%; border-radius: 999px; background: var(--primary-mid); transform-origin: left; animation: app-draw .8s cubic-bezier(.2, .7, .3, 1) both; }
.kc-court b { text-align: right; color: var(--key-ink); }
@media (prefers-reduced-motion: reduce) { .kc-bar i, .kc-court em { animation: none; transform: none; } }

.payment-activity { display: flex; align-items: center; gap: var(--sp-15); padding: var(--sp-15) var(--sp-0); border-top: 1px solid var(--line-soft); }
.payment-activity > div { display: grid; flex: 1; min-width: 0; grid-template-columns: minmax(0, 1fr) auto; column-gap: var(--sp-1); row-gap: var(--sp-05); }
.payment-activity strong { display: block; font-size: var(--fs-sm); color: var(--text-title); font-weight: 600; }
.payment-activity small { grid-column: 1; color: var(--text-muted); font-size: var(--fs-2xs); }
.payment-activity .payment-remark { overflow-wrap: anywhere; }
.payment-activity .num { grid-column: 2; grid-row: 1 / 3; align-self: center; text-align: right; white-space: nowrap; font-size: var(--fs-sm); font-weight: 700; }

.dashboard-trend { height: 230px; width: 100%; }
/* 房态分布：纯 CSS 横向行。五个状态名与数字并排直接读，不做成图 */
.room-stats { display: grid; gap: var(--sp-15); }
.room-stat { display: flex; align-items: baseline; gap: var(--sp-1); padding-bottom: var(--sp-15); border-bottom: 1px solid var(--line-soft); }
.room-stat:last-child { border-bottom: 0; padding-bottom: 0; }
.room-stat b { font-size: var(--fs-kpi); font-weight: 700; color: var(--text-title); line-height: 1.1; }
.room-stat span { font-size: var(--fs-sm); color: var(--text-secondary); }
.room-stat i { width: var(--sp-1); height: var(--sp-1); border-radius: var(--radius-xs); margin-left: auto; }
.room-dot-rented { background: var(--success); }
.room-dot-vacant { background: var(--text-muted); }
.room-dot-booked { background: var(--info); }
.room-dot-repairing { background: var(--warning); }
.room-dot-disabled { background: var(--chart-axis); }

.dashboard-refresh-status { display: flex; align-items: center; flex-wrap: wrap; gap: var(--sp-1); margin: 0 0 var(--sp-2); padding: var(--sp-1) var(--sp-15); border: 1px solid var(--info-border); border-radius: var(--radius-control); background: var(--info-soft); color: var(--info); font-size: var(--fs-sm); }
.dashboard-refresh-status.is-error { border-color: var(--danger-border); background: var(--danger-soft); color: var(--danger); }
.dashboard-refresh-status :deep(.app-button) { margin-left: auto; }
.period-not-billed { margin: var(--sp-0) 0 var(--sp-2); padding: var(--sp-1) var(--sp-15); border: 1px solid var(--warning-border); border-radius: var(--radius-control); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-sm); }
@media (max-width: 767px) {
  .task-row { flex-wrap: wrap; gap: var(--sp-1); }
  .task-description { flex-basis: 100%; order: 2; }
  .task-action { margin-left: auto; order: 3; }
  .kc-court { grid-template-columns: minmax(0, 1fr) var(--sp-4) var(--sp-3); }
}
</style>