<template>
  <div class="dashboard" :class="{ 'is-refreshing': refreshing }" :aria-busy="refreshing || undefined">
    <PageHeader title="工作台" :description="headlineLine">
      <template #actions><UButton color="neutral" variant="outline" icon="i-lucide-sparkles" data-test="enter-simple" @click="enterSimple">简洁首页</UButton><UButton color="neutral" variant="outline" to="/reports">报表</UButton><UButton to="/leases/create">新签合同</UButton></template>
    </PageHeader>
    <div class="filter-bar dashboard-period">
      <PeriodInput v-model="selectedPeriod" aria-label="经营账期" />
      <span class="app-chip app-chip-accent num">{{ displayPeriod }} 账期</span>
      <!-- 换账期时旧数在原位淡一层，进度说明就写在账期旁边这一格：不往页面顶上插横幅，下面的内容不被挤动 -->
      <span v-if="refreshing" class="dashboard-refreshing text-12" role="status" data-test="dashboard-refresh-status"><UIcon name="i-lucide-loader-circle" class="dashboard-spin" /><span data-test="dashboard-refreshing">正在更新 {{ loadTargetPeriod }}，先显示 {{ displayPeriod }} 的数</span></span>
      <span v-else class="text-muted text-12">押金不计入经营收入</span>
    </div>
    <LoadState v-if="!ready" :error="loadError" :loading="loading" shape="stats" error-description="工作台数据加载失败，请检查网络后重试" @retry="retryLoad()" />
    <template v-else>
      <Transition name="drop">
        <div v-if="refreshError && !refreshing" class="dashboard-refresh-status is-error" role="alert" data-test="dashboard-refresh-status">
          <UIcon name="i-lucide-circle-alert" />
          <span data-test="dashboard-refresh-error">账期 {{ loadTargetPeriod }} 更新失败，已保留 {{ displayPeriod }} 数据。</span>
          <UButton color="neutral" variant="outline" @click="retryLoad(loadTargetPeriod)">重试</UButton>
        </div>
      </Transition>
      <IntegrityAlert v-if="stats.integrity" :integrity="stats.integrity" @checked="onIntegrityChecked" />
      <p v-if="periodNotBilled" class="period-not-billed" data-test="period-not-billed">{{ displayPeriod }} 还没有出账，应收、已收与回收率暂时都是 0；在租房间的租金单要先在<RouterLink :to="'/bills?period=' + displayPeriod">账单管理</RouterLink>里生成。</p>

      <!-- 数据条：退居次要，四格平铺，不与待办争主位。数字在上、标签在下 -->
      <div class="stat-strip">
        <RouterLink v-for="card in primaryCards" :key="card.label" :to="card.to" class="stat stat-link">
          <span class="stat-value num" :class="{ 'is-long': isLongKpiText(card.value) }" data-test="kpi-value"><RollingNumber :text="card.value" /></span>
          <span class="stat-label">{{ card.label }}<template v-if="card.sub"> · {{ card.sub }}</template><span v-if="card.delta != null" class="stat-delta"> · {{ card.delta > 0 ? '+' : '' }}{{ card.delta }}% 较上期</span></span>
        </RouterLink>
      </div>

      <!-- 主体：待办占主列，右栏是收款进度与最近收付。细节一律去各自的页面看。 -->
      <!-- 一屏只留一个主数字：本月还差多少。右侧是各院的回收进度 -->
      <section class="key-panel">
        <div class="kc-main">
          <div class="kc-head"><span>{{ displayPeriod === periodStr() ? '本月还差' : '账期还差' }}</span><span class="app-chip num">{{ displayPeriod }}</span></div>
          <div class="kc-big num"><RollingNumber :text="money(unpaidAmount)" /></div>
          <div class="kc-bar"><i :style="{ width: recoveryWidth }" /></div>
          <div class="kc-foot">
            <span>已收 <b class="num">{{ money(kpi.month_received) }}</b> · 应收 <b class="num">{{ money(kpi.month_due) }}</b></span>
            <span>回收率 <b class="num">{{ recoveryText }}</b></span>
          </div>
        </div>
        <div v-if="courtyards.length" class="kc-courts">
          <div v-for="courtyard in courtyards" :key="courtyard.id" class="kc-court">
            <span>{{ courtyard.name }}</span><i><em :style="{ width: rateWidth(courtyard.recovery_rate) }" /></i><b class="num">{{ courtyard.recovery_rate == null ? '—' : rateText(courtyard.recovery_rate) }}</b>
          </div>
        </div>
      </section>

      <div class="dashboard-main-grid">
        <section class="page-card dashboard-tasks">
          <div class="panel-header">
            <div><h2>今日待办</h2><p>按紧急程度排列</p></div>
            <!-- 标题句里说了「N 项待处理」，屏上就要能一眼找到这个 N -->
            <span class="tasks-count num"><b><RollingNumber :text="taskCount" /></b> 项待处理</span>
          </div>
          <Transition name="fade"><p v-if="!taskGroups.length" class="todo-empty" data-test="todo-empty"><UIcon name="i-lucide-check" />今天没有要处理的事：没有逾期、到期和没办完的报修，也没有要退的押金。</p></Transition>
          <!-- 一组的最后一项办完，整组（连标签）一起滑走，下面的组补上来 -->
          <TransitionGroup tag="div" name="list" class="list-host" @before-leave="pinLeaving">
          <div v-for="group in taskGroups" :key="group.key" class="todo-group">
            <div class="todo-group-label" :class="'todo-group-' + group.key"><i />{{ group.label }}</div>
            <TransitionGroup tag="div" name="list" class="list-host" @before-leave="pinLeaving">
              <RouterLink v-for="task in group.tasks" :key="task.label" :to="task.to" class="task-row">
                <span class="row-icon" :class="task.tone"><UIcon :name="task.icon" /></span>
                <span class="task-description"><strong>{{ task.label }}</strong><small>{{ task.sub }}</small></span>
                <span class="task-value num">{{ task.value }}</span>
                <span class="app-chip app-chip-accent task-action">去处理</span>
              </RouterLink>
            </TransitionGroup>
          </div>
          </TransitionGroup>
        </section>

        <div class="dashboard-side">
          <section class="page-card dashboard-payments">
            <div class="panel-header"><h2>最近收付</h2></div>
            <div class="payment-list">
              <RouterLink v-for="payment in stats.recent_payments || []" :key="payment.id" :to="payment.bill_no ? { path: '/bills', query: { keyword: payment.bill_no } } : '/bills'" class="payment-activity" :aria-label="`${payment.direction === 'out' ? '退款' : '收款'} ${payment.room_no || ''} ${money(payment.amount)}，打开这张账单`">
                <span class="row-icon" :class="payment.direction === 'out' ? 'is-down' : 'is-up'"><UIcon :name="payment.direction === 'out' ? 'i-lucide-arrow-up-from-line' : 'i-lucide-arrow-down-to-line'" /></span>
                <div><strong>{{ payment.direction === 'out' ? '退款' : '收款' }} · {{ payment.room_no || '—' }}</strong><small>{{ PAY_METHOD[payment.pay_method] || payment.pay_method }} · {{ (payment.paid_at || '').replace('T',' ').slice(5,16) }}</small><span class="num" :class="payment.direction === 'out' ? 'text-danger' : 'text-success'">{{ payment.direction === 'out' ? '−' : '+' }}{{ money(payment.amount) }}</span><small v-if="payment.remark" class="payment-remark">备注：{{ payment.remark }}</small></div>
              </RouterLink>
              <p v-if="!stats.recent_payments?.length" class="text-muted text-12">暂无收付记录</p>
            </div>
            <!-- 列表钉在卡顶、按钮钉在卡底：拉伸的卡只有动作可以钉底，图例和说明必须紧贴内容 -->
            <UButton v-if="stats.recent_payments?.length" to="/bills" color="neutral" variant="outline" size="sm" class="payment-all">去账单管理</UButton>
          </section>

          <section class="page-card">
            <div class="panel-header"><div><h2>房态分布</h2><p>共 {{ roomTotal }} 间<template v-if="kpi.rentable_rooms != null && kpi.rentable_rooms !== roomTotal">，在用 {{ kpi.rentable_rooms }} 间（停用的不算）</template></p></div></div>
            <div class="room-stats">
              <div v-for="row in roomRows" :key="row.key" class="room-stat">
                <b class="num">{{ row.count }}</b><span>{{ row.label }}</span><i :class="'room-dot-' + row.key" />
              </div>
            </div>
          </section>
        </div>

        <section class="page-card dashboard-chart">
          <div class="panel-header">
            <div><h2>近12个月收入</h2><p>单位：元 · 按到账月统计</p></div>
            <FilterTabs v-model="trendMode" label="收入趋势显示方式" :items="[{ label: '分项', value: 'stack' },{ label: '总额', value: 'total' }]" />
          </div>
          <div ref="trendRef" class="dashboard-trend" role="img" aria-label="近12个月收入趋势，可在统计报表查看月度金额明细" />
        </section>
      </div>
    </template>
  </div>
</template>
<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getDashboardStats } from '../api'
import { isLongKpiText, money, percentText, periodStr, rateText, PAY_METHOD, ROOM_STATUS } from '../utils/format'
import echarts, { chartTokens, baseTooltip, axisX, axisY, legend, emptyChartOption, bindThemeChange, entryAnimation, withAlpha } from '../utils/echarts'
import PageHeader from '../components/ui/PageHeader.vue'
import FilterTabs from '../components/ui/FilterTabs.vue'
import LoadState from '../components/ui/LoadState.vue'
import PeriodInput from '../components/ui/PeriodInput.vue'
import RollingNumber from '../components/ui/RollingNumber.vue'
import { changeAppearance, pinLeaving } from '../utils/motion'
import IntegrityAlert from '../components/IntegrityAlert.vue'
import { useAppStore } from '../stores/app'
const appStore = useAppStore()
// 进简洁首页是整页换外观：交叉淡化过去，不是一帧里全换掉
const enterSimple = () => changeAppearance(() => appStore.setSimpleHome(true))
const route = useRoute(), router = useRouter()
const ownPath = route?.path
// 选的账期写进地址栏：点 KPI 去账单再返回，还是刚才那个月，不会跳回本月
const periodFromRoute = () => (/^20\d{2}-(0[1-9]|1[0-2])$/.test(route?.query?.period || '') ? route.query.period : periodStr())

const stats = reactive({}), selectedPeriod = ref(periodFromRoute()), loadedPeriod = ref(null), loadTargetPeriod = ref(''), trendMode = ref('stack'), ready = ref(false), loading = ref(false), loadError = ref(null)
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
/** 回收率同时是主数字旁的大字与进度条宽度。应收为 0 时没有比例可言，写「暂无应收」。 */
const recoveryText = computed(() => kpi.value.recovery_rate == null ? '暂无应收' : rateText(kpi.value.recovery_rate))
const recoveryWidth = computed(() => kpi.value.recovery_rate == null ? '0%' : Math.min(100, Math.max(0, kpi.value.recovery_rate)) + '%')
// 本月还差多少：后端给（kpi.month_outstanding），页面不自己减
const unpaidAmount = computed(() => Number(kpi.value.month_outstanding ?? 0))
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
    { label: period === periodStr() ? '本月应收' : '账期应收', value: money(k.month_due), sub: period + ' 账期', delta: monthDelta('due'), to: '/bills?period=' + period },
    { label: period === periodStr() ? '本月已收' : '账期已收', value: money(k.month_received), sub: null, delta: monthDelta('received'), to: '/bills?period=' + period },
    { label: '回收率', value: rateText(k.recovery_rate), sub: k.recovery_rate == null ? '暂无应收' : null, to: '/bills?period=' + period },
    // 分母是「在用」的房（不含停用）：写「可租」会被读成「还有这么多间能租」
    { label: '入住率', value: percentText(k.occupancy_rate), sub: '在租 ' + (stats.room_status?.rented ?? 0) + ' / 在用 ' + (k.rentable_rooms ?? '—') + ' 间', to: '/board' },
  ]
})
const tasks = computed(() => {
  const k = kpi.value
  return [
    // 数量为 0 就不列：「到期待退租 0 份」对房东没有任何行动价值，只是占一行。
    // 待退押金也一样：没有要退的钱时还挂一行「去处理」，标题就永远写着「1 项待处理」，是假警报。
    // 「都处理完了」由列表的空态说。
    { label: '逾期账单', hidden: !(k.overdue_count ?? 0), value: (k.overdue_count ?? 0) + ' 笔', sub: money(k.overdue_amount) + ' 待催缴', tone: 'is-down', icon: 'i-lucide-circle-alert', to: '/bills?status=overdue' },
    { label: '到期待退租', hidden: !(k.expired_pending ?? 0), value: (k.expired_pending ?? 0) + ' 份', sub: '仍占用房间，需办理续约或退租', tone: 'is-warn', icon: 'i-lucide-calendar-clock', to: '/leases?status=expired' },
    { label: (k.reminder_days ?? 30) + ' 天内到期', hidden: !(k.expiring_30 ?? 0), value: (k.expiring_30 ?? 0) + ' 份', sub: '跟进续约与租期安排', tone: 'is-info', icon: 'i-lucide-calendar', to: `/leases?expiring_within=${k.reminder_days ?? 30}` },
    { label: '未处理报修', hidden: !(k.repair_open ?? 0), value: (k.repair_open ?? 0) + ' 项', sub: '今年维修支出 ' + money(k.repair_year_cost), tone: 'is-info', icon: 'i-lucide-wrench', to: '/repairs?status=open' },
    { label: '待退押金', hidden: !(Number(k.deposit_refund_pending) > 0 || Number(k.deposit_overpaid_pending) > 0), value: money(k.deposit_refund_pending), sub: Number(k.deposit_overpaid_pending) > 0 ? '另有多交的房租 ' + money(k.deposit_overpaid_pending) + ' 要一起退' : '退租已结算，钱还没退给租客', tone: 'is-up', icon: 'i-lucide-shield-check', to: '/bills?status=refund_pending' },
  ]
})
// 待办按紧急度分三层（原型：需要今天处理 / 本周内 / 不急但别忘）。
// 平铺一个列表时，房东得自己判断哪件最急 —— 而 tone 本来就分好了三档。
// 空组不渲染：没有待退租就别占一行标题。
const taskGroups = computed(() => {
  const live = tasks.value.filter((t) => !t.hidden)
  return [
    { key: 'error', label: '需要今天处理', tasks: live.filter((t) => t.tone === 'is-down') },
    { key: 'warning', label: '本周内', tasks: live.filter((t) => t.tone === 'is-warn') },
    { key: 'info', label: '不急，但别忘', tasks: live.filter((t) => t.tone !== 'is-down' && t.tone !== 'is-warn') },
  ].filter((group) => group.tasks.length)
})
const taskCount = computed(() => taskGroups.value.reduce((sum, group) => sum + group.tasks.length, 0))
/* 标题下那句话说的是数据，不是用法。
   「先处理今天的事项，再看本月经营」是操作说明，读起来像说明书；
   「3 项待处理 · 本账期已收 ¥12,000.00，回收率 68%」才是这屏此刻的事实。 */
const headlineLine = computed(() => {
  const received = money(kpi.value.month_received)
  const rate = kpi.value.recovery_rate == null ? null : rateText(kpi.value.recovery_rate)
  const which = displayPeriod.value === periodStr() ? '本月' : displayPeriod.value + ' '
  const moneyPart = rate ? `${which}已收 ${received}，回收率 ${rate}` : `${which}已收 ${received}`
  return taskCount.value ? `${taskCount.value} 项待处理 · ${moneyPart}` : moneyPart
})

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
    ...entryAnimation(chart), tooltip: { trigger: 'axis', ...baseTooltip(t), valueFormatter: money }, legend: legend(t),
    grid: { left: 16, right: 16, top: 26, bottom: t.font + 20, containLabel: true }, xAxis: axisX(t, trend.months), yAxis: axisY(t, { formatter: money }),
    series: trendMode.value === 'total'
      ? [{ name: '总收入', type: 'line', smooth: true, data: trend.months.map((_, i) => Number(trend.rent[i]) + Number(trend.utility[i]) + Number(trend.other[i])), itemStyle: { color: t.series[0] }, areaStyle: { color: withAlpha(t.series[0], .1) } }]
      : ['rent', 'utility', 'other'].map((key, index) => ({ name: ['租金', '水电', '其他'][index], type: 'line', smooth: true, stack: 'income', data: trend[key], itemStyle: { color: t.series[index] }, areaStyle: { color: withAlpha(t.series[index], .08) } })),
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
watch(selectedPeriod, period => {
  if (route?.path !== ownPath) return
  retryLoad(period)
  if (!route || !router) return
  const query = { ...route.query }
  if (period && period !== periodStr()) query.period = period
  else delete query.period
  if ((route.query.period || '') !== (query.period || '')) router.replace({ query }).catch(() => {})
})
// 浏览器前进 / 后退或其他页面改写账期时，工作台也要跟着恢复筛选。
watch(() => route?.query?.period, () => {
  if (route?.path !== ownPath) return
  const next = periodFromRoute()
  if (selectedPeriod.value !== next) selectedPeriod.value = next
})
watch(trendMode, () => renderCharts())
function resize() { charts.forEach(chart => chart.resize()) }
// 图表卡跟着右栏拉伸（数据自检展开、收付变多），窗口没变它也会变大小：盯住容器，不只盯窗口
let trendObserver
onMounted(() => { window.addEventListener('resize', resize); if (typeof ResizeObserver !== 'undefined') { trendObserver = new ResizeObserver(() => resize()); watch(trendRef, (el) => { trendObserver.disconnect(); if (el) trendObserver.observe(el) }, { immediate: true, flush: 'post' }) } unbindTheme = bindThemeChange(() => !disposed && ready.value && renderCharts()); retryLoad(selectedPeriod.value) })
onBeforeUnmount(() => { disposed = true; ++loadVersion; disposeCharts(); window.removeEventListener('resize', resize); trendObserver?.disconnect(); unbindTheme?.() })
</script>
<style scoped>
/* 工作台的主体是「今天该干什么」，不是「我的经营数据」。
   布局照原型：待办占主列，右栏固定 384px 放收款进度与最近收付，图表整条沉到下面。
   逾期、到期、报修的明细不在这里 —— 待办那几行点进去就是已筛好的列表，
   工作台放三张表会把它变成一个报表页，「今天该做什么」反而被挤没了。
   右栏宽度取 384px 而不是比例：研究里后台界面的侧栏都是固定宽，
   比例宽会让窄块（列表、状态表）摊开成一条读不下去的长行。 */
.dashboard-main-grid { display: grid; grid-template-columns: minmax(0, 1fr) 384px; gap: var(--sp-3); align-items: start; }
/* 两栏用显式网格定位：左栏第一行放待办、第二行放趋势；右栏跨两行纵向铺三块。
   这样左栏不会被右栏的高度拽出一大块空白。 */
/* 左栏两行都撑满：待办按内容高度，趋势图吃掉剩余高度。
   align-items: start 会让两行各按内容高度、底部留白，所以这里改成 stretch。 */
.dashboard-main-grid { grid-template-areas: 'tasks side' 'chart side'; grid-template-rows: auto 1fr; align-items: stretch; }
.dashboard-tasks { grid-area: tasks; }
.dashboard-chart { grid-area: chart; display: flex; flex-direction: column; min-height: 0; }
.dashboard-chart > .dashboard-trend { flex: 1 1 auto; min-height: 260px; }
.dashboard-side { grid-area: side; display: flex; flex-direction: column; gap: var(--sp-2); min-width: 0; }

/* 中等视口必须塌成单列：右栏 minimum 会把左列挤到文字竖排 */
@media (max-width: 1150px) {
  /* 单列时回到自然流：DOM 顺序本来就是「待办 → 收款 → 收付 → 房态 → 图表」 */
  .dashboard-main-grid { grid-template-columns: minmax(0, 1fr); grid-template-areas: none; }
  .dashboard-tasks, .dashboard-side, .dashboard-chart { grid-area: auto; }
  .dashboard-side { display: contents; }
}

/* 分组标题：色点 + 文案。用颜色而不是加粗来分档，是因为三组的差别在「多急」不在「多重」 */
.todo-group + .todo-group .task-row:first-of-type { border-top: 0; }
/* 行内图标只画图标，不铺底色方块。
   研究里 23 个后台界面没有一个在行首放着色方块图标（app-screen 规则明令禁），
   一行八块彩色方块把列表读成了「图标墙」。紧急度由分组标题说，
   方向由文字与金额正负号说，图标只负责认出这是哪一类事。 */
.row-icon { display: grid; place-items: center; width: var(--fs-icon); height: var(--fs-icon); flex-shrink: 0; color: var(--text-muted); }
.row-icon > :first-child { width: 100%; height: 100%; }
.row-icon.is-down { color: var(--danger); }
.row-icon.is-warn { color: var(--warning); }
.row-icon.is-info { color: var(--info); }
.row-icon.is-up { color: var(--success); }
.task-row { display: flex; align-items: center; gap: var(--sp-2); padding: var(--sp-15) var(--sp-2); border-top: 1px solid var(--line-soft); color: var(--text-body); position: relative; transition: background var(--dur-fast) var(--ease-out); }
.task-row::before { content: ''; position: absolute; inset-inline-start: 0; inset-block: 26%; width: 3px; border-radius: var(--radius-xs); background: transparent; transition: background var(--dur-fast) var(--ease-out); }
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
/* 待办是这一屏的主体，主体自己的数量就该有头条数字的字号，
   而不是藏在副标题里的小字——那样屏上最大的数反而是旁边的回收率。 */
.tasks-count { display: inline-flex; align-items: baseline; gap: var(--sp-05); font-size: var(--fs-sm); color: var(--text-muted); white-space: nowrap; }
.tasks-count b { font-size: var(--fs-kpi); font-weight: 700; line-height: 1; letter-spacing: -.02em; color: var(--primary-ink); }

.stat-link:hover { text-decoration: none; }
/* 数据条的格子在这页是链接：整格可点，悬停换底色。数字沿用全局的标题色——
   四个同色的品牌绿数字是「颜色当纹理用」，这屏的色相留给「本月还差」的进度。 */
.stat-strip .stat-link { padding: var(--sp-15) var(--sp-25); transition: background var(--dur-fast) var(--ease-out); overflow: hidden; }
.stat-strip .stat-link:hover { background: var(--fill); }
.stat-strip .stat-value.is-long { font-size: clamp(var(--fs-md), 7cqi, var(--fs-kpi)); letter-spacing: -.02em; }

/* 主数字是这屏唯一的主视觉：它独占一整行，回收进度落到下一行。
   原来主数字与进度并排（1fr : 1.15fr），但 92px 的数字需要约 660px 宽度才能放下，
   1fr 列只有约 390px —— 数字会直接画到右列上把它盖住。上下两行后数字有整行宽度，
   「一屏只回答一个问题」也更成立。 */
.key-panel { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--sp-3); margin-bottom: var(--sp-3); }
/* 容器查询：主数字的字号跟着自己这一格的实际宽度走。
   固定 92px 在宽屏够用，但字号放到最大档（108px）或窄屏就会溢出；
   用 cqi 让它自己缩，比事后裁字或折行都干净。 */
.kc-main { min-width: 0; container-type: inline-size; }
.kc-head { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-1); font-size: var(--fs-xs); font-weight: 600; color: var(--text-muted); }
/* 金额不折行：断在数字中间（¥100,0 / 41,059. / 94）比溢出更难读。
   cqi 保证它缩得下，白纸黑字一个数整行读完。 */
.kc-big { font-size: clamp(var(--fs-kpi), 12cqi, var(--fs-display)); font-weight: 650; letter-spacing: -.045em; line-height: 1; margin: var(--sp-1) 0 var(--sp-15); color: var(--text-title); white-space: nowrap; }
.kc-bar { height: var(--sp-1); border-radius: 999px; background: var(--fill); overflow: hidden; }
.kc-bar i { display: block; height: 100%; border-radius: 999px; background: var(--primary); transform-origin: left; animation: app-draw var(--dur-draw) var(--dur-base) var(--ease-out) both; transition: width var(--dur-draw) var(--ease-out); }
.kc-foot { display: flex; justify-content: space-between; gap: var(--sp-1); font-size: var(--fs-xs); color: var(--text-muted); margin-top: var(--sp-1); }
.kc-foot b { color: var(--text-title); }
/* 各院回收进度：主数字下方一行，横向排开。院落少时各占一格，多时自动换行。
   auto-fit 会把剩余空间全给唯一那项——只有一个院时进度条会横贯整块面板，
   读起来像一条装饰线而不是数据。所以每格限宽（minmax 上限），多余的空间留白。 */
.kc-courts { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 320px)); gap: var(--sp-15) var(--sp-4); justify-content: start; }
.kc-court { display: grid; grid-template-columns: 64px minmax(0, 1fr) 56px; gap: var(--sp-1); align-items: center; font-size: var(--fs-xs); }
.kc-court > span { color: var(--text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.kc-court i { display: block; height: 5px; border-radius: 999px; background: var(--fill); overflow: hidden; }
.kc-court em { display: block; height: 100%; border-radius: 999px; background: var(--primary-mid); transform-origin: left; animation: app-draw var(--dur-draw) var(--dur-base) var(--ease-out) both; transition: width var(--dur-draw) var(--ease-out); }
.kc-court b { text-align: right; color: var(--text-title); }
@media (prefers-reduced-motion: reduce) { .kc-bar i, .kc-court em { animation: none; transform: none; } }

.payment-activity { display: flex; align-items: center; gap: var(--sp-15); padding: var(--sp-15) var(--sp-0); border-top: 1px solid var(--line-soft); color: inherit; }
.payment-activity:hover { background: var(--fill); text-decoration: none; }
.todo-empty { display: flex; align-items: center; gap: var(--sp-1); padding: var(--sp-2) var(--sp-0); color: var(--success); font-size: var(--fs-md); }
/* 最近收付这张卡拉伸填满右栏剩下的高度：列表贴顶，「查看全部」钉在卡底。
   两侧底边因此齐平，不会一栏到底一栏半空。 */
.dashboard-payments { display: flex; flex-direction: column; flex: 1 1 auto; }
.payment-list { flex: 1 1 auto; }
.payment-all { margin-top: auto; align-self: flex-start; height: 30px; }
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

/* 换账期：旧数先淡一层（晚一拍，快的请求看不出来），新数到了再亮回来 */
.dashboard :is(.stat-strip, .key-panel, .page-card, .period-not-billed) { transition: opacity var(--dur-base) var(--ease-out); }
.dashboard.is-refreshing :is(.stat-strip, .key-panel, .page-card, .period-not-billed) { opacity: var(--stale-opacity); transition-delay: var(--dur-fast); }
.dashboard-refreshing { display: inline-flex; align-items: center; gap: var(--sp-05); color: var(--info); }
.dashboard-spin { animation: app-spin var(--dur-draw) linear infinite; }
.dashboard-refresh-status { display: flex; align-items: center; flex-wrap: wrap; gap: var(--sp-1); margin: 0 0 var(--sp-2); padding: var(--sp-1) var(--sp-15); border: 1px solid var(--info-border); border-radius: var(--radius-control); background: var(--info-soft); color: var(--info); font-size: var(--fs-sm); }
.dashboard-refresh-status.is-error { border-color: var(--danger-border); background: var(--danger-soft); color: var(--danger); }
.dashboard-refresh-status :deep(.app-button) { margin-left: auto; }
.period-not-billed { margin: var(--sp-0) 0 var(--sp-2); padding: var(--sp-1) var(--sp-15); border: 1px solid var(--warning-border); border-radius: var(--radius-control); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-sm); }
@media (max-width: 767px) {
  /* 手机上待办行要保住「标题 …… 数量」的读法：
     描述块原来占满整行（flex-basis:100%），数量和标题就被拆到两行去了，
     读者得自己把它们拼起来。改成描述块吃掉剩余宽度，数量跟着标题同一行。 */
  .task-row { flex-wrap: wrap; gap: var(--sp-05) var(--sp-15); align-items: center; }
  .row-icon { align-self: flex-start; }
  .task-description { flex: 1 1 0; order: 1; min-width: 0; }
  .task-value { order: 2; }
  .task-action { order: 3; margin-left: auto; }
  .kc-court { grid-template-columns: minmax(0, 1fr) var(--sp-4) var(--sp-3); }
}
</style>
