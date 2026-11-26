<template>
  <div class="page-card reports-page">
    <PageHeader title="统计报表" description="按收入、入住与押金分别核对经营情况">
      <template #actions>
        <!-- 押金台账是全量历史，不按时间范围：在押金页隐藏，免得以为筛选生效了 -->
        <USelect v-if="tab !== 'deposit'" v-model="courtyardId" :items="courtyardItems" value-key="value" placeholder="全部院落" aria-label="院落" @update:model-value="loadAll" />
        <USelect v-if="tab !== 'deposit'" v-model="months" :items="monthItems" value-key="value" aria-label="统计时间范围" @update:model-value="loadAll" />
        <UButton v-if="tab === 'income'" color="neutral" variant="outline" icon="i-lucide-download" :loading="exporting" @click="exportIncome">导出报表</UButton>
      </template>
    </PageHeader>

    <FilterTabs v-model="tab" :items="reportTabs" label="报表类型" class="report-tabs" />

    <LoadState v-if="loadError" :error="loadError" error-description="报表数据加载失败，请检查网络后重试" @retry="loadAll" />
    <LoadState v-else-if="loading && !activeState.loaded" :loading="true" shape="stats" />

    <template v-else>
      <section v-show="tab === 'income'" class="report-section arrive">
        <!-- 这屏的结论单独一块面板（白底大字），其余七项留在窄带里。
             口径写在面板里：到账月 ≠ 账期，房东对账要的是「这个月实际收到多少」。 -->
        <section class="key-panel report-hero">
          <div class="report-hero-head">
            <span class="key-label report-hero-label">到账月实收</span>
            <span class="report-hero-range">{{ rangeLabel }}</span>
          </div>
          <AmountValue class="report-hero-value" :value="incomeHero.value" strong />
          <!-- 差额是后端算好的（Decimal 相减）；上期没有任何记录时不比 -->
          <p v-if="incomeChange" class="report-hero-change" data-test="income-change">
            比上期（{{ incomeChange.range }}）<b class="num" :class="incomeChange.received.tone">{{ incomeChange.received.text }}</b>
          </p>
          <p class="report-hero-note">按收款发生的月份计入，不是账期口径；窄带里的「账期实收」才是按账单所属账期算的。</p>
        </section>
        <div class="stat-strip report-stats income-stats" aria-label="收入摘要">
          <div v-for="card in incomeCards" :key="card.label" class="stat">
            <span v-if="card.text !== undefined" class="num report-stat-value">{{ card.text }}</span>
            <AmountValue v-else class="report-stat-value" :value="card.value" :tone="card.label === '维修成本' ? 'bad' : card.label === '净收入' ? netTone(card.value) : 'default'" strong />
            <span class="stat-label">{{ card.label }}</span>
            <span v-if="card.note" class="text-muted stat-note">{{ card.note }}</span>
          </div>
        </div>
        <!-- 收入构成：堆叠条的高度就是三项之和，不必再单画合计线（原型 income-tab 的 b-wide 卡） -->
        <div class="report-chart-panel composition-panel">
          <div class="panel-header"><h2>收入构成</h2><span class="text-muted">所选时间范围累计</span></div>
          <div class="composition-bar" role="img" :aria-label="compositionAria">
            <i class="seg-rent" :style="{ flex: incomeTotal.rent || 0 }" /><i class="seg-utility" :style="{ flex: incomeTotal.utility || 0 }" /><i class="seg-other" :style="{ flex: incomeTotal.other || 0 }" />
          </div>
          <div class="composition-legend">
            <span><i class="seg-rent" />租金 <b class="num">{{ money(incomeTotal.rent) }}</b></span>
            <span><i class="seg-utility" />水电 <b class="num">{{ money(incomeTotal.utility) }}</b></span>
            <span><i class="seg-other" />其他 <b class="num">{{ money(incomeTotal.other) }}</b></span>
          </div>
        </div>

        <p class="income-formula text-muted" data-test="income-formula">净收入 = 租金 + 水电 + 其他 − 维修成本；「其他」= 赔偿、报修收费、手工开单、退租追加扣款等。</p>
        <div class="report-chart-panel">
          <div class="panel-header"><h2>收入趋势</h2><span class="text-muted">{{ rangeLabel }} · 点某个月看该账期的账单</span></div>
          <div ref="incomeChartRef" class="report-chart report-chart-lg" role="img" :aria-label="income.rows.length ? '收入趋势，月度金额明细列在下方表格' : '所选时间范围暂无收入记录'" />
        </div>
        <div v-if="overpaidReturnedTotal > 0" class="info-callout income-overpaid-note">退租时退回给租客的多缴不是收入，已在退租当月从租金中冲减（合计 {{ money(overpaidReturnedTotal) }}），「退回多缴」列单列便于对账。</div>
        <DataTable :rows="income.rows" :columns="incomeColumns" :loading="loading" :footer-row="incomeFooter" empty-label="所选时间范围内暂无收入数据">
          <template #month="{ row }"><button type="button" class="month-link num" :aria-label="`查看 ${row.month} 账期的账单`" @click="openBills(row.month)">{{ row.month }}</button></template>
          <template #due="{ row }"><AmountValue :value="row.due" /></template>
          <template #periodReceived="{ row }"><AmountValue :value="row.period_received" /></template>
          <template #received="{ row }"><AmountValue :value="row.received" strong /></template>
          <template #rent="{ row }"><AmountValue :value="row.rent_received" /></template>
          <template #utility="{ row }"><AmountValue :value="row.utility_received" /></template>
          <template #other="{ row }"><AmountValue :value="row.other_received" /></template>
          <template #overpaid="{ row }"><AmountValue :value="Number(row.overpaid_returned) > 0 ? -Number(row.overpaid_returned) : null" tone="bad" /></template>
          <template #cost="{ row }"><AmountValue :value="row.cost > 0 ? -Number(row.cost) : null" tone="bad" /></template>
          <template #net="{ row }"><AmountValue :value="row.net" :tone="netTone(row.net)" strong /></template>
        </DataTable>
      </section>

      <section v-show="tab === 'occupancy'" class="report-section arrive">
        <div v-if="occupancyStats" class="stat-strip report-stats occupancy-stats" aria-label="入住率摘要">
          <div class="stat"><span class="num report-stat-value">{{ percentText(occupancyStats.latest.rate) }}</span><span class="stat-label">{{ occupancyStats.latest.month }} 入住率</span></div>
          <div class="stat">
            <span class="num report-stat-value" :class="occupancyStats.changeTone" data-test="occupancy-change">{{ occupancyStats.changeText }}</span>
            <span class="stat-label">比上月</span>
          </div>
          <div class="stat"><span class="num report-stat-value">{{ percentText(occupancyStats.high.rate) }}</span><span class="stat-label">最高 · {{ occupancyStats.high.month }}</span></div>
          <div class="stat"><span class="num report-stat-value">{{ percentText(occupancyStats.low.rate) }}</span><span class="stat-label">最低 · {{ occupancyStats.low.month }}</span></div>
        </div>
        <div class="report-chart-panel"><div class="panel-header"><h2>入住率趋势</h2><span class="text-muted">{{ rangeLabel }}</span></div><div ref="occupancyChartRef" class="report-chart report-chart-lg" role="img" aria-label="入住率趋势，月度入住率明细列在下方表格" /></div>
        <DataTable :rows="occupancy.rows" :columns="occupancyColumns" :loading="loading" empty-label="所选时间范围内暂无入住率数据">
          <template #month="{ row }"><span class="num">{{ row.month }}</span></template>
          <template #rate="{ row }"><div class="progress-value"><div class="progress-track"><span :style="{ width: `${barWidth(row.rate)}%` }" /></div><span class="num">{{ percentText(row.rate) }}</span></div></template>
          <template #occupied="{ row }"><span class="num">{{ row.occupied_room_days }}</span></template>
          <template #total="{ row }"><span class="num">{{ row.total_room_days }}</span></template>
        </DataTable>
      </section>

      <section v-show="tab === 'vacancy'" class="report-section arrive">
        <div class="info-callout">统计窗口：{{ rangeLabel }}（共 {{ vacancy.window_days }} 天），当月只算到今天；每间房从建档或最早起租日起计，「统计天数」可能少于窗口。空置损失 = 空置天数 × 月租 ÷ 30</div>
        <!-- 汇总读后端的 summary（Decimal 累加、按房天加权），页面不逐行相加 -->
        <div v-if="vacancy.summary" class="stat-strip report-stats vacancy-stats" aria-label="空置摘要">
          <div class="stat"><AmountValue class="report-stat-value" :value="vacancy.summary.estimated_loss" :tone="vacancy.summary.estimated_loss > 0 ? 'bad' : 'ok'" strong /><span class="stat-label">空置损失估算合计</span></div>
          <div class="stat"><span class="num report-stat-value">{{ percentText(vacancy.summary.vacancy_rate) }}</span><span class="stat-label">整体空置率</span><span class="text-muted stat-note">空置 {{ vacancy.summary.vacant_days }} / 共 {{ vacancy.summary.window_days }} 房·天</span></div>
          <div class="stat"><span class="num report-stat-value">{{ vacancy.summary.vacant_rooms }} / {{ vacancy.summary.room_count }}</span><span class="stat-label">空过的房间 / 全部房间</span></div>
        </div>
        <div class="report-chart-panel">
          <div class="panel-header"><h2>空置损失排行</h2><span class="text-muted">{{ vacancyRanking.length ? `损失最多的 ${vacancyRanking.length} 间` : rangeLabel }}</span></div>
          <div ref="vacancyChartRef" class="report-chart" :style="{ height: vacancyChartHeight }" role="img" :aria-label="vacancyRanking.length ? '空置损失排行，各房明细列在下方表格' : '所选时间范围内没有空置损失'" />
        </div>
        <!-- 逐月空置：一行一间房、一格一个月，颜色越深空得越久；房间还没建档的月份留空 -->
        <div v-if="vacancyHeat.rooms.length" class="report-chart-panel">
          <div class="panel-header"><h2>逐月空置天数</h2><span class="text-muted">{{ vacancyHeat.rooms.length }} 间空过的房间 · 颜色越深空得越久</span></div>
          <div ref="vacancyHeatRef" class="report-chart" :style="{ height: vacancyHeatHeight }" role="img" aria-label="各房间逐月空置天数，合计列在下方表格" />
        </div>
        <DataTable :rows="vacancy.rows" :columns="vacancyColumns" :loading="loading" empty-label="所选时间范围内暂无空置数据">
          <template #room="{ row }"><div class="room-stack"><strong>{{ row.room_no }}</strong><span class="text-muted">{{ row.courtyard_name }}</span></div></template>
          <template #status="{ row }"><StatusBadge :map="ROOM_STATUS" :status="row.status" /></template>
          <template #rent="{ row }"><AmountValue :value="row.rent_price" /></template>
          <template #occupied="{ row }"><span class="num">{{ row.occupied_days }}</span></template>
          <template #vacant="{ row }"><span class="num">{{ row.vacant_days }}</span></template>
          <template #windowDays="{ row }"><span class="num">{{ row.window_days ?? vacancy.window_days }}</span></template>
          <template #rate="{ row }"><div class="progress-value"><div class="progress-track"><span :style="{ width: `${barWidth(row.vacancy_rate)}%` }" /></div><span class="num">{{ percentText(row.vacancy_rate) }}</span></div></template>
          <template #loss="{ row }"><AmountValue :value="row.estimated_loss" :tone="row.estimated_loss > 0 ? 'bad' : 'ok'" strong /></template>
        </DataTable>
      </section>

      <section v-if="isAdmin" v-show="tab === 'cost'" class="report-section arrive">
        <div class="stat-strip report-stats cost-stats" aria-label="维修成本摘要">
          <div class="stat"><AmountValue class="report-stat-value" :value="cost.total" tone="bad" strong /><span class="stat-label">房东承担合计</span></div>
          <div class="stat"><AmountValue class="report-stat-value" :value="cost.tenant_billed" tone="default" strong /><span class="stat-label">已转租客承担</span></div>
          <div class="stat"><span class="num report-stat-value">{{ cost.order_count || 0 }}</span><span class="stat-label">已完成工单</span></div>
        </div>
        <div class="report-chart-panel"><div class="panel-header"><h2>维修支出</h2><span class="text-muted">{{ rangeLabel }}</span></div><div ref="costChartRef" class="report-chart report-chart-md" role="img" aria-label="维修支出趋势，下方表格列出成本分类汇总" /></div>
        <DataTable :rows="cost.by_category" :columns="costColumns" :loading="loading" empty-label="所选时间范围内没有已完成的维修工单">
          <template #label="{ row }">{{ row.label }}</template>
          <template #count="{ row }"><span class="num">{{ row.count }}</span></template>
          <template #amount="{ row }"><AmountValue :value="row.amount" strong /></template>
          <template #share="{ row }"><div class="progress-value"><div class="progress-track"><span :style="{ width: `${cost.total ? Math.round((row.amount / cost.total) * 100) : 0}%` }" /></div><span class="num">{{ cost.total ? Math.round((row.amount / cost.total) * 100) : 0 }}%</span></div></template>
        </DataTable>
      </section>

      <section v-show="tab === 'deposit'" class="report-section arrive">
        <div class="info-callout">押金是租客押在这里、退租时要还的钱，所以不算经营收入。「在手押金」= 累计收取 − 累计退还押金 − 抵扣欠缴；退租时用押金抵掉的欠款，从抵扣那天起算收入。</div>
        <div class="stat-strip report-stats deposit-stats" aria-label="押金摘要">
          <div class="stat"><AmountValue class="report-stat-value" :value="deposit.summary?.collected" tone="ok" strong /><span class="stat-label">累计收取</span></div>
          <div class="stat"><AmountValue class="report-stat-value" :value="deposit.summary?.refunded" strong /><span class="stat-label">累计退还押金</span><span v-if="deposit.summary?.refunded_overpaid" class="text-muted stat-note">另有多缴退还 {{ money(deposit.summary.refunded_overpaid) }}（未含在上数）</span></div>
          <div class="stat"><AmountValue class="report-stat-value" :value="deposit.summary?.applied ?? 0" strong /><span class="stat-label">抵扣欠缴</span><span class="text-muted stat-note">退租结算用押金核销的欠缴</span></div>
          <div class="stat"><AmountValue class="report-stat-value" :value="deposit.summary?.holding" tone="default" strong /><span class="stat-label">在手押金</span></div>
          <div class="stat">
            <AmountValue class="report-stat-value" :value="deposit.summary?.pending_refund" :tone="deposit.summary?.pending_refund > 0 ? 'bad' : 'muted'" strong /><span class="stat-label">待退押金</span><span v-if="deposit.summary?.pending_overpaid" class="text-muted stat-note">另有多缴待退 {{ money(deposit.summary.pending_overpaid) }}（未含在上数）</span>
            <!-- 看到要退的钱，就给去退的路（账单管理的「待退押金」页签） -->
            <RouterLink v-if="Number(deposit.summary?.pending_refund) > 0 || Number(deposit.summary?.pending_overpaid) > 0" class="stat-link" to="/bills?status=refund_pending" data-test="deposit-refund-link">去登记退款 →</RouterLink>
          </div>
        </div>
        <!-- 押金去向：收了多少 → 退了多少 → 抵了多少 → 还押在手里多少，一条台阶走完 -->
        <div class="report-chart-panel">
          <div class="panel-header"><h2>押金去向</h2><span class="text-muted">全部历史</span></div>
          <div ref="depositChartRef" class="report-chart report-chart-md" role="img" :aria-label="depositFlowAria" />
        </div>
        <div v-if="deposit.total_count > deposit.rows.length" class="text-muted report-count-note">共 {{ deposit.total_count }} 条记录，当前显示最近 {{ deposit.rows.length }} 条；上方汇总为全量金额</div>
        <DataTable :rows="depositRows" :columns="depositColumns" :loading="loading" empty-label="还没有押金收付记录">
          <template #kind="{ row }"><StatusBadge :map="DEPOSIT_KIND" :status="row.kind" /></template>
          <template #billNo="{ row }"><RouterLink v-if="row.bill_no" class="num bill-link" :to="{ path: '/bills', query: { keyword: row.bill_no } }" :aria-label="`查看账单 ${row.bill_no}`">{{ row.bill_no }}</RouterLink><span v-else class="text-muted">—</span></template>
          <template #room="{ row }"><div class="room-stack"><RoomCode :code="row.room_no" /><span class="text-muted">{{ row.tenant_name || '—' }}</span><span class="text-muted">{{ row.courtyard_name }}</span></div></template>
          <template #overpaid="{ row }"><StatusBadge v-if="row.overpaid" :map="OVERPAID_STATUS" status="overpaid" /><span v-else class="text-muted" aria-label="无标记">—</span></template>
          <template #amount="{ row }"><AmountValue :value="row.amount_received" :tone="row.kind === '退还' ? 'bad' : 'ok'" /></template>
          <!-- 台账是全量历史、会跨年：显示完整日期；结清的显示结清日期，没结清的显示应缴日并注明（C-21） -->
          <template #date="{ row }"><span class="text-muted num">{{ row.paid_at || row.due_date || '—' }}<template v-if="!row.paid_at && row.due_date"> 应缴</template></span></template>
        </DataTable>
      </section>
    </template>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { getIncomeReport, getOccupancyReport, getVacancyReport, getCostReport, getDepositReport, exportIncomeReport } from '../api'
import { useUserStore } from '../stores/user'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { useMetaStore } from '../stores/meta'
import { money, percentText, rateText, ROOM_STATUS, SEMANTIC, toCents, todayStr } from '../utils/format'
import { courtyardOptions } from '../utils/options'
import { saveBlob } from '../utils/download'
import { useTabCharts } from '../composables/useTabCharts'
import PageHeader from '../components/ui/PageHeader.vue'
import FilterTabs from '../components/ui/FilterTabs.vue'
import DataTable from '../components/ui/DataTable.vue'
import LoadState from '../components/ui/LoadState.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import StatusBadge from '../components/ui/StatusBadge.vue'
import RoomCode from '../components/ui/RoomCode.vue'
import { baseTooltip, axisX, axisY, legend, withAlpha } from '../utils/echarts'
import { querySnapshot } from '../utils/routeQuery'

// 报表类型、时间范围、院落都进地址栏（?tab=&range=&courtyard_id=）：
// 从收入趋势点到账单再按返回，回到的还是刚才那张表，不是默认的「收入统计 · 近 12 个月 · 全部院落」
const route = useRoute()
const ownPath = route?.path
const queryValue = (key) => (Array.isArray(route?.query?.[key]) ? route.query[key][0] : route?.query?.[key])
const REPORT_TABS = ['income', 'occupancy', 'vacancy', 'cost', 'deposit']
const userStore = useUserStore()
const isAdmin = computed(() => userStore.isAdmin)
const requestedTab = () => REPORT_TABS.includes(queryValue('tab')) ? queryValue('tab') : 'income'
const tab = ref(requestedTab() === 'cost' && !userStore.isAdmin ? 'income' : requestedTab())
const months = ref(12)
const reportStates = reactive({})
const mounted = ref(false)

// 「维修成本」是管理员接口（reports/cost 带 require_admin）。tab 不加 v-if 时，
// 房管员一点就 403 → loadError → 整页变「网络失败」，而每个 pane 都 v-show
// "当前 tab && !loadError"，另外四个 tab 一起被藏，「重新加载」必然再 403 死循环。
// 时间范围：数字是「最近 N 个月」，'y2026' 是自然年（当年只到当月）。变量沿用 months 这个名字
const thisYear = Number(todayStr().slice(0, 4))
const monthItems = [
  { label: '近 6 个月', value: 6 },
  { label: '近 12 个月', value: 12 },
  { label: '近 24 个月', value: 24 },
  { label: `${thisYear} 年`, value: `y${thisYear}` },
  { label: `${thisYear - 1} 年`, value: `y${thisYear - 1}` },
]
const isYear = (range) => typeof range === 'string' && range.startsWith('y')
const rangeFromRoute = () => monthItems.find((item) => String(item.value) === String(queryValue('range')))?.value ?? 12
months.value = rangeFromRoute()
const rangeLabel = computed(() => (isYear(months.value) ? `${months.value.slice(1)} 年` : `近 ${months.value} 个月`))

// 院落筛选：对收入、入住率、空置、维修成本生效；押金台账是全量历史，不筛
const metaStore = useMetaStore()
const courtyardId = ref(Number(queryValue('courtyard_id')) > 0 ? Number(queryValue('courtyard_id')) : null)
const courtyardItems = computed(() => courtyardOptions(metaStore.courtyards || [], { all: true }))
const courtyardName = computed(() => (metaStore.courtyards || []).find((item) => item.id === courtyardId.value)?.name || '')

// 一次查询的范围 = 时间范围 + 院落。缓存、过期响应的判断都按它；不选院落时就是 months 本身
const scope = computed(() => (courtyardId.value ? `${months.value}@${courtyardId.value}` : months.value))
const scopeParams = (value) => {
  const [range, courtyard] = String(value).split('@')
  const params = isYear(range) ? { year: Number(range.slice(1)) } : { months: Number(range) }
  if (courtyard) params.courtyard_id = Number(courtyard)
  return params
}
const reportTabs = computed(() => [
  { label: '收入统计', value: 'income' },
  { label: '入住率', value: 'occupancy' },
  { label: '空置分析', value: 'vacancy' },
  ...(isAdmin.value ? [{ label: '维修成本', value: 'cost' }] : []),
  { label: '押金台账', value: 'deposit' },
])

let ownRouteWrite = ''

// 地址栏是报表状态的可恢复入口：浏览器前进 / 后退时同步整组筛选，
// 与下面把用户操作写回地址栏的 watcher 配对。
watch(() => [route?.query?.tab, route?.query?.range, route?.query?.courtyard_id], () => {
  const incoming = querySnapshot(route?.query)
  if (route?.path !== ownPath) return
  if (ownRouteWrite && ownRouteWrite === incoming) {
    ownRouteWrite = ''
    return
  }
  ownRouteWrite = ''
  const requested = requestedTab()
  const nextTab = requested === 'cost' && !isAdmin.value ? 'income' : requested
  const nextRange = rangeFromRoute()
  const rawCourtyard = queryValue('courtyard_id')
  const nextCourtyard = Number(rawCourtyard) > 0 ? Number(rawCourtyard) : null
  const tabChanged = tab.value !== nextTab
  const rangeChanged = months.value !== nextRange
  const courtyardChanged = courtyardId.value !== nextCourtyard
  if (tabChanged) tab.value = nextTab
  if (rangeChanged) months.value = nextRange
  if (courtyardChanged) courtyardId.value = nextCourtyard
  if ((rangeChanged || courtyardChanged) && !tabChanged && mounted.value) nextTick(() => loadAll())
})

const incomeColumns = [
  { key: 'month', label: '月份', width: '7rem' },
  { key: 'due', label: '应收（元）', align: 'right' },
  { key: 'periodReceived', label: '账期实收（元）', align: 'right' },
  { key: 'received', label: '到账月实收（元）', align: 'right' },
  { key: 'rent', label: '租金（元）', align: 'right' },
  { key: 'utility', label: '水电（元）', align: 'right' },
  { key: 'other', label: '其他（元）', align: 'right' },
  { key: 'overpaid', label: '退回多缴（元）', align: 'right' },
  { key: 'cost', label: '维修成本（元）', align: 'right' },
  { key: 'net', label: '净收入（元）', align: 'right' },
]
const occupancyColumns = [
  { key: 'month', label: '月份', width: '7rem' },
  { key: 'rate', label: '入住率', align: 'right' },
  { key: 'occupied', label: '在租房间·天', align: 'right' },
  { key: 'total', label: '总房间·天', align: 'right' },
]
const vacancyColumns = [
  { key: 'room', label: '房间', width: '12rem' },
  { key: 'status', label: '状态', width: '7rem' },
  { key: 'rent', label: '月租', align: 'right' },
  { key: 'occupied', label: '在租天数', align: 'right' },
  { key: 'vacant', label: '空置天数', align: 'right' },
  { key: 'windowDays', label: '统计天数', align: 'right' },
  { key: 'rate', label: '空置率', align: 'right' },
  { key: 'loss', label: '空置损失估算', align: 'right' },
]
const costColumns = [
  { key: 'label', label: '分类', width: '12rem' },
  { key: 'count', label: '工单数', align: 'right' },
  { key: 'amount', label: '费用合计', align: 'right' },
  { key: 'share', label: '占比', align: 'right' },
]
const depositColumns = [
  { key: 'kind', label: '方向', width: '7rem' },
  { key: 'billNo', label: '单据号', width: '10rem' },
  { key: 'room', label: '房间 / 租客' },
  { key: 'overpaid', label: '标记', width: '6rem' },
  { key: 'amount', label: '金额', align: 'right', width: '9rem' },
  { key: 'date', label: '日期', align: 'right', width: '9rem' },
]
const DEPOSIT_KIND = {
  收取: { label: '收取', type: 'success' },
  退还: { label: '退还', type: 'warning' },
}
const OVERPAID_STATUS = { overpaid: { label: '多缴', type: 'warning' } }

const emptyData = (name) => {
  if (name === 'income') return { rows: [], total: {} }
  if (name === 'occupancy') return { rows: [] }
  if (name === 'vacancy') return { rows: [], window_days: 0, summary: null }
  if (name === 'cost') return { by_category: [], by_month: [], months: [], total: 0, tenant_billed: 0, order_count: 0 }
  return { summary: {}, rows: [], total_count: 0 }
}

const stateKey = (name, selectedMonths = scope.value) => `${name}:${selectedMonths}`
const getState = (name, selectedMonths = scope.value) => {
  const key = stateKey(name, selectedMonths)
  if (!reportStates[key]) {
    reportStates[key] = {
      key,
      name,
      months: selectedMonths,
      data: emptyData(name),
      loading: false,
      error: null,
      loaded: false,
      requestVersion: 0,
    }
  }
  return reportStates[key]
}

const activeState = computed(() => getState(tab.value, scope.value))
const loading = computed(() => activeState.value.loading)
const loadError = computed(() => activeState.value.error)
const income = computed(() => getState('income', scope.value).data)
const occupancy = computed(() => getState('occupancy', scope.value).data)
const vacancy = computed(() => getState('vacancy', scope.value).data)
const cost = computed(() => getState('cost', scope.value).data)
const deposit = computed(() => getState('deposit', scope.value).data)

const depositRows = computed(() => deposit.value.rows || [])

watch(tab, (name) => onTabChange(name))

const router = useRouter()
watch([tab, months, courtyardId], () => {
  if (!router?.replace || route?.path !== ownPath) return
  const query = { ...(route?.query || {}) }
  const put = (key, value, fallback) => { if (value === fallback || value === null || value === undefined) delete query[key]; else query[key] = String(value) }
  put('tab', tab.value, 'income')
  put('range', months.value, 12)
  put('courtyard_id', courtyardId.value, null)
  const current = route?.query || {}
  const same = Object.keys(query).length === Object.keys(current).length && Object.entries(query).every(([key, value]) => String(current[key]) === value)
  if (!same) {
    ownRouteWrite = querySnapshot(query)
    router.replace({ query }).catch(() => { ownRouteWrite = '' })
  }
})

// 权限在页面上被回收（管理员降级、令牌刷新后角色变了）时，别把选中项留在
// 已经不存在的「维修成本」上——那会显示空白内容区。
watch(isAdmin, (admin) => {
  if (!admin && tab.value === 'cost') tab.value = 'income'
})

const incomeTotal = computed(() => {
  const t = income.value.total || {}
  return { rent: Number(t.rent || 0), utility: Number(t.utility || 0), other: Number(t.other || 0) }
})
const compositionAria = computed(() => `收入构成：租金 ${money(incomeTotal.value.rent)}，水电 ${money(incomeTotal.value.utility)}，其他 ${money(incomeTotal.value.other)}`)

const incomeCards = computed(() => {
  const t = income.value.total || {}
  return [
    { label: '累计应收', value: t.due || 0, color: SEMANTIC.primary },
    { label: '账期实收', value: t.period_received || 0, color: SEMANTIC.success },
    // 回收率 = 账期实收 ÷ 应收，后端算、向下取（收齐才显示 100%）；应收为 0 时是「—」。
    // 与工作台同一个词（CONTEXT.md「回收率」），不另叫「收缴率」
    { label: '回收率', text: rateText(t.recovery_rate), note: '账期实收 ÷ 累计应收' },
    { label: '租金收入', value: t.rent || 0, color: SEMANTIC.info },
    { label: '水电收入', value: t.utility || 0, color: SEMANTIC.warning },
    { label: '其他收入', value: t.other || 0, color: SEMANTIC.muted },
    { label: '维修成本', value: t.cost || 0, color: SEMANTIC.danger },
    { label: '净收入', value: t.net || 0, color: SEMANTIC.title, note: incomeChange.value ? `比上期 ${incomeChange.value.net.text}` : '' },
  ]
})
// 比上期：差额与上期范围都由后端给（change / previous）。这里只决定怎么写、什么颜色
const signedMoney = (value) => `${Number(value) > 0 ? '+' : ''}${money(value)}`
const changeTone = (value) => (Number(value) > 0 ? 'tone-ok' : Number(value) < 0 ? 'tone-bad' : '')
const incomeChange = computed(() => {
  const { previous, change } = income.value
  if (!previous?.has_data || !change) return null
  return {
    range: previous.from === previous.to ? previous.from : `${previous.from} ~ ${previous.to}`,
    received: { text: signedMoney(change.received), tone: changeTone(change.received) },
    net: { text: signedMoney(change.net), tone: changeTone(change.net) },
  }
})

// 下钻：到账单页看这个账期的账单，带上当前选的院落
const openBills = (month) => {
  if (!/^\d{4}-\d{2}$/.test(String(month))) return
  router.push({ path: '/bills', query: { period: month, ...(courtyardId.value ? { courtyard_id: courtyardId.value } : {}) } })
}
// 到账月实收：整页的结论，单独一块面板（模板里的 .report-hero）
const incomeHero = computed(() => ({ value: income.value.total?.received || 0 }))
const netTone = (value) => Number(value) < 0 ? 'bad' : 'ok'
// 入住率 / 空置率：总房日为 0 时后端给 null，显示「—」而不是 0%（U-31）
const hasRate = (value) => value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value))
const barWidth = (value) => (hasRate(value) ? Math.min(100, Math.max(0, Number(value))) : 0)

// 合计行只读后端的 total（Decimal 累加），与上面的 KPI 卡片同一个来源。
// 以前前端用浮点逐行相加，KPI 用后端合计，两个数没有保证一致（C-12）
// 退回的多缴：已在租金列冲减，这里单列只为对账（口径见 CONTEXT.md「多缴」）
const overpaidReturnedTotal = computed(() => Number(income.value.total?.overpaid_returned) || 0)
const incomeFooter = computed(() => {
  if (!income.value.rows.length) return null
  const t = income.value.total || {}
  const overpaid = overpaidReturnedTotal.value
  const cost = Number(t.cost) || 0
  return {
    month: '合计',
    due: money(t.due),
    periodReceived: money(t.period_received),
    received: money(t.received),
    rent: money(t.rent),
    utility: money(t.utility),
    other: money(t.other),
    overpaid: overpaid > 0 ? money(-overpaid) : '—',
    // 维修成本在行里显示为负（冲减），合计同样显示为负
    cost: cost > 0 ? money(-cost) : '—',
    net: money(t.net),
  }
})

// ---------- 摘要（只做挑选与相减，口径都是后端给的数） ----------
// 入住率摘要：最近一月、比上月（百分点）、区间最高 / 最低。总房日为 0 的月份后端给 null，不参与比较
const occupancyStats = computed(() => {
  const rated = occupancy.value.rows.filter((row) => hasRate(row.rate))
  if (!rated.length) return null
  const latest = rated.at(-1)
  const previous = rated.at(-2)
  // 两个一位小数相减，先放大成整数再减，免得出现 4.999999 这种浮点尾巴
  const change = previous ? (Math.round(latest.rate * 10) - Math.round(previous.rate * 10)) / 10 : null
  return {
    latest,
    changeText: change === null ? '—' : `${change > 0 ? '+' : change < 0 ? '−' : ''}${Math.abs(change).toFixed(1)} 个百分点`,
    changeTone: change === null || change === 0 ? '' : change > 0 ? 'tone-ok' : 'tone-bad',
    high: rated.reduce((best, row) => (row.rate > best.rate ? row : best)),
    low: rated.reduce((worst, row) => (row.rate < worst.rate ? row : worst)),
  }
})

// 空置损失排行：后端已按损失从高到低排好，这里只取前 10 间有损失的
const VACANCY_RANKING_SIZE = 10
const vacancyRanking = computed(() => (vacancy.value.rows || []).filter((row) => Number(row.estimated_loss) > 0).slice(0, VACANCY_RANKING_SIZE))
// 横向条每间房一行：高度跟着行数走，3 间房不该撑出 10 间房的空白
const vacancyChartHeight = computed(() => `${Math.max(9, vacancyRanking.value.length * 2.25 + 3.5)}rem`)

// 押金去向的四级台阶。金额全部来自后端 summary；这里的减法只用来定每一级悬在多高
const depositFlow = computed(() => {
  const s = deposit.value.summary || {}
  const collected = toCents(s.collected)
  const refunded = toCents(s.refunded)
  const applied = toCents(s.applied)
  return {
    hasData: collected > 0 || refunded > 0 || applied > 0,
    steps: [
      { label: '累计收取', value: collected / 100, base: 0 },
      { label: '退还押金', value: refunded / 100, base: Math.max(0, collected - refunded) / 100 },
      { label: '抵扣欠缴', value: applied / 100, base: Math.max(0, collected - refunded - applied) / 100 },
      { label: '在手押金', value: Number(s.holding) || 0, base: 0 },
    ],
  }
})
const depositFlowAria = computed(() => (depositFlow.value.hasData
  ? `押金去向：${depositFlow.value.steps.map((step) => `${step.label} ${money(step.value)}`).join('，')}`
  : '还没有押金收付记录'))

// ---------- 图表：页面只说每张图画什么，生命周期在 useTabCharts ----------
const { register, renderActive, resizeActive } = useTabCharts({
  active: tab,
  ready: (name) => getState(name, scope.value).loaded,
})

const incomeChartRef = register('income', (t) => {
  const rows = income.value.rows
  if (!rows.length) return '所选时间范围内暂无数据'
  // 系列色只从 t.series 取（墨绿 → 蓝灰 → 中性灰）：水电不能用 success，
  // 它和租金的墨绿叠在一起分不出两层（DESIGN.md「图表」）
  const [rentColor, utilityColor, otherColor] = t.series
  return {
    tooltip: { trigger: 'axis', ...baseTooltip(t), valueFormatter: money },
    legend: legend(t),
    grid: { left: 16, right: 16, top: 24, bottom: 46, containLabel: true },
    xAxis: axisX(t, rows.map((r) => r.month)),
    yAxis: axisY(t, { formatter: money }),
    series: [
      // 原来这里画「租金 + 水电」两根柱，再画一根「实收合计」线 —— 但合计含「其他」，
      // 图里没画其他，所以合计线永远比两根柱之和还高，用户对不上账。
      // 改成：实收三项堆叠（堆叠高度天然等于合计，不用再单画合计线），应收作为虚线目标压在上面。
      { name: '租金实收', type: 'bar', stack: 'received', barWidth: 22, data: rows.map((r) => r.rent_received), itemStyle: { color: rentColor } },
      { name: '水电实收', type: 'bar', stack: 'received', data: rows.map((r) => r.utility_received), itemStyle: { color: utilityColor } },
      { name: '其他实收', type: 'bar', stack: 'received', data: rows.map((r) => r.other_received), itemStyle: { color: otherColor } },
      { name: '应收', type: 'line', smooth: true, symbol: 'emptyCircle', symbolSize: 7, data: rows.map((r) => r.due), itemStyle: { color: t.primarySoft }, lineStyle: { type: 'dashed', width: 2 } },
    ],
  }
}, { onClick: (params) => openBills(params?.name) })

// 纵轴下限跟着数据走：固定 0–100% 时，90% 到 95% 的变化是一条平线。
// 下限不高于 70%，健康线（80%）始终在图里；上限固定 100%
const occupancyAxisMin = ({ min }) => Math.max(0, Math.min(70, Math.floor((min - 5) / 10) * 10))
const occupancyChartRef = register('occupancy', (t) => {
  const rows = occupancy.value.rows
  if (!rows.length) return '所选时间范围内暂无数据'
  return {
    tooltip: { trigger: 'axis', ...baseTooltip(t), valueFormatter: (v) => percentText(v) },
    // 右边留给「健康线 80%」的标签：24px 时它被画布边缘截成「健康」
    grid: { left: 60, right: 96, top: 24, bottom: 40 },
    xAxis: axisX(t, rows.map((r) => r.month)),
    yAxis: { ...axisY(t), min: occupancyAxisMin, max: 100, axisLabel: { color: t.muted, fontSize: t.font, formatter: '{value}%' } },
    series: [{
      type: 'line', smooth: true, symbol: 'circle', symbolSize: 8,
      data: rows.map((r) => r.rate),
      itemStyle: { color: t.primary },
      lineStyle: { width: 3, color: t.primary },
      areaStyle: { color: withAlpha(t.primary, 0.12) },
      markLine: { data: [{ yAxis: 80, name: '健康线' }], lineStyle: { color: t.success, type: 'dashed' }, label: { formatter: '健康线 80%', color: t.success }, symbol: 'none' },
    }],
  }
})

// 类别多（最多 10 间房）用横向条：房号在左、金额在右（DESIGN.md「图表」）
const vacancyChartRef = register('vacancy', (t) => {
  const rows = vacancyRanking.value
  if (!rows.length) return '所选时间范围内没有空置损失'
  return {
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, ...baseTooltip(t), valueFormatter: money },
    grid: { left: 16, right: 96, top: 8, bottom: 8, containLabel: true },
    xAxis: { ...axisY(t), show: false },
    yAxis: { ...axisX(t, rows.map((r) => [r.courtyard_name, r.room_no].filter(Boolean).join(' · '))), inverse: true },
    series: [{
      name: '空置损失估算',
      type: 'bar',
      barWidth: 14,
      data: rows.map((r) => r.estimated_loss),
      itemStyle: { color: t.danger, borderRadius: [0, 4, 4, 0] },
      label: { show: true, position: 'right', color: t.secondary, fontSize: t.font, formatter: ({ value }) => money(value) },
    }],
  }
})

// 逐月空置热力图：只列空过的房间（最多 30 间，后端已按损失排好），全年没空过的不占行
const VACANCY_HEAT_SIZE = 30
const roomLabel = (row) => [row.courtyard_name, row.room_no].filter(Boolean).join(' · ')
const vacancyHeat = computed(() => ({
  months: vacancy.value.months || [],
  rooms: (vacancy.value.rows || [])
    .filter((row) => Number(row.vacant_days) > 0 && Array.isArray(row.monthly_vacant_days))
    .slice(0, VACANCY_HEAT_SIZE),
}))
const vacancyHeatHeight = computed(() => `${Math.max(8, vacancyHeat.value.rooms.length * 1.9 + 3.5)}rem`)
const vacancyHeatRef = register('vacancy-heat', (t) => {
  const { months: heatMonths, rooms } = vacancyHeat.value
  if (!rooms.length) return '所选时间范围内没有空置'
  // [月份下标, 房间下标, 天数]；None（房间那时还不存在）不出格子
  const cells = rooms.flatMap((row, y) => row.monthly_vacant_days
    .map((days, x) => (days === null || days === undefined ? null : [x, y, days]))
    .filter(Boolean))
  return {
    tooltip: {
      ...baseTooltip(t),
      formatter: ({ value }) => `${roomLabel(rooms[value[1]])}<br>${heatMonths[value[0]]} 空置 ${value[2]} 天`,
    },
    grid: { left: 16, right: 16, top: 8, bottom: 8, containLabel: true },
    xAxis: { ...axisX(t, heatMonths.map((month) => month.slice(2))), splitArea: { show: false } },
    yAxis: { ...axisX(t, rooms.map(roomLabel)), inverse: true },
    // 0 天用分隔线那档浅色（看得出这格有数、只是没空），满月空置是最深的警示色
    visualMap: { show: false, min: 0, max: 31, dimension: 2, inRange: { color: [t.splitLine, withAlpha(t.danger, 0.45), t.danger] } },
    series: [{
      type: 'heatmap',
      data: cells,
      itemStyle: { borderColor: t.tooltipBg, borderWidth: 2, borderRadius: 3 },
      label: { show: true, fontSize: t.font - 1.5, color: t.title, formatter: ({ value }) => (value[2] > 0 ? value[2] : '') },
      emphasis: { disabled: true },
    }],
  }
}, { tab: 'vacancy' })

const costChartRef = register('cost', (t) => {
  const costMonths = cost.value.months || []
  if (!costMonths.length || !cost.value.total) return '所选时间范围内没有维修支出'
  return {
    tooltip: { trigger: 'axis', ...baseTooltip(t), valueFormatter: money },
    grid: { left: 16, right: 16, top: 24, bottom: 40, containLabel: true },
    xAxis: axisX(t, costMonths),
    yAxis: axisY(t, { formatter: money }),
    series: [
      {
        name: '维修支出',
        type: 'bar',
        barWidth: 16,
        data: cost.value.by_month,
        itemStyle: { color: t.danger, borderRadius: [5, 5, 0, 0] },
      },
    ],
  }
})

// 瀑布图：一根透明的垫柱把「退还 / 抵扣」托到它该悬着的高度，垫柱不进提示框
const depositChartRef = register('deposit', (t) => {
  const { hasData, steps } = depositFlow.value
  if (!hasData) return '还没有押金收付记录'
  // 收进来与留在手里是同一笔钱的首尾（主色）；离开的两笔用第二、第三色
  const colors = [t.series[0], t.series[1], t.series[2], t.series[0]]
  return {
    tooltip: { trigger: 'item', ...baseTooltip(t), valueFormatter: money },
    grid: { left: 16, right: 16, top: 32, bottom: 8, containLabel: true },
    xAxis: axisX(t, steps.map((step) => step.label)),
    yAxis: axisY(t, { formatter: money }),
    series: [
      { type: 'bar', stack: 'flow', silent: true, tooltip: { show: false }, itemStyle: { color: 'transparent' }, emphasis: { disabled: true }, data: steps.map((step) => step.base) },
      {
        name: '押金',
        type: 'bar',
        stack: 'flow',
        barWidth: '46%',
        data: steps.map((step, index) => ({ value: step.value, name: step.label, itemStyle: { color: colors[index], borderRadius: 4 } })),
        label: { show: true, position: 'top', color: t.title, fontSize: t.font, formatter: ({ value, dataIndex }) => `${(dataIndex === 1 || dataIndex === 2) && value > 0 ? '−' : ''}${money(value)}` },
      },
    ],
  }
})

const fetchReport = (name, selectedMonths) => {
  if (name === 'income') return getIncomeReport(scopeParams(selectedMonths))
  if (name === 'occupancy') return getOccupancyReport(scopeParams(selectedMonths))
  if (name === 'vacancy') return getVacancyReport(scopeParams(selectedMonths))
  if (name === 'cost') return getCostReport(scopeParams(selectedMonths))
  return getDepositReport()
}

const loadTab = async (name, selectedMonths = scope.value, { force = false } = {}) => {
  const state = getState(name, selectedMonths)
  if (state.loaded && !state.error && !force) {
    if (tab.value === name && scope.value === selectedMonths) {
      await nextTick()
      renderActive()
      resizeActive()
    }
    return
  }

  const version = ++state.requestVersion
  state.loading = true
  state.error = null
  try {
    const data = await fetchReport(name, selectedMonths)
    if (!mounted.value || state.requestVersion !== version) return
    state.data = data || emptyData(name)
    state.loaded = true
    // 只有当前活跃 tab 才初始化图表，避免异步响应回来时对隐藏/已卸载容器 init。
    if (tab.value === name && scope.value === selectedMonths) {
      await nextTick()
      if (state.requestVersion !== version || !mounted.value) return
      renderActive()
      resizeActive()
    }
  } catch (e) {
    if (mounted.value && state.requestVersion === version) {
      state.error = e
      state.loaded = false
    }
  } finally {
    if (state.requestVersion === version) state.loading = false
  }
}

const loadAll = async () => loadTab(tab.value, scope.value, { force: true })

const onTabChange = async (name) => {
  const selectedMonths = scope.value
  await loadTab(name, selectedMonths)
}

// 导出走 blob 下载，后端生成要几秒：期间重复点击会并发生成多份文件
const exporting = ref(false)
const exportIncome = async () => {
  if (exporting.value) return
  exporting.value = true
  const params = scopeParams(scope.value)
  const name = ['收入报表', courtyardName.value, rangeLabel.value.replace(/\s/g, '')].filter(Boolean).join('_')
  try {
    const blob = await exportIncomeReport(params)
    saveBlob(blob, `${name}.xlsx`)
  } catch {
    // 请求层已解析并提示后端错误（含 blob 响应里的中文 message）
  } finally {
    exporting.value = false
  }
}

onMounted(() => {
  mounted.value = true
  // 地址栏带的是「维修成本」但当前不是管理员：回到收入统计（那个接口只给管理员）
  if (tab.value === 'cost' && !isAdmin.value) tab.value = 'income'
  loadTab(tab.value, scope.value)
})
onBeforeUnmount(() => {
  mounted.value = false
  for (const state of Object.values(reportStates)) state.requestVersion += 1
})
</script>

<style scoped>
/* 收入构成：单根堆叠条 + 下方图例。堆叠高度天然等于三项之和，
   所以不再单画一根「合计」线（原型的做法就是不用它）。零值段自动消失。 */
.composition-bar { display: flex; height: 30px; gap: var(--sp-05); margin: var(--sp-2) 0 var(--sp-15); }
/* 整根条从左往右一起长出来（不是三段各长各的）；之后换范围时各段宽度平滑过去 */
.composition-bar { animation: app-draw var(--dur-draw) var(--ease-out) both; }
.composition-bar i { display: block; border-radius: var(--radius-xs); min-width: 4px; transition: flex-grow var(--dur-draw) var(--ease-out); }
.seg-rent { background: var(--primary); }
/* 与趋势图的系列色板同一组（墨绿 → 蓝灰 → 中性灰）：success 和 primary 都是绿，叠在一起分不出两段 */
.seg-utility { background: var(--info); }
.seg-other { background: var(--neutral); }
.composition-legend { display: grid; gap: var(--sp-1); }
.composition-legend span { display: flex; align-items: center; gap: var(--sp-1); font-size: var(--fs-xs); color: var(--text-secondary); }
.composition-legend i { width: 9px; height: 9px; border-radius: var(--radius-xs); flex-shrink: 0; }
.composition-legend b { margin-left: auto; color: var(--text-title); font-weight: 650; }


.report-tabs { margin-bottom: var(--sp-3); }
.report-section { display: grid; grid-template-columns: minmax(0, 1fr); min-width: 0; gap: var(--sp-3); }
.report-section > * { min-width: 0; }
.report-stats { margin-bottom: var(--sp-0); }
/* 收入摘要有 8 格：固定每行 4 张（正好 2 行），而不是按最小宽度塞满一行——
   一行 8 张每张只剩 ~170px，十几位的金额放不下（金额是固定 17px，不随格子缩）。
   窄带现在是 grid（全局），所以这里的列数是真能生效的。 */
.income-stats { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.cost-stats { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.deposit-stats { grid-template-columns: repeat(5, minmax(0, 1fr)); }
.occupancy-stats { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.vacancy-stats { grid-template-columns: repeat(3, minmax(0, 1fr)); }
/* 「比上月」的升降色：这一格是普通 span，不经 AmountValue，要压过下面给摘要数字定的标题色 */
.report-stats .report-stat-value.tone-ok { color: var(--success); }
.report-stats .report-stat-value.tone-bad { color: var(--danger); }
/* 固定列数时最后一行填不满（5 格排 2 列），窄带右侧会空一块米色，看着像坏掉的格子：
   下面各断点让最后一项跨到末列把整行填满。格数是偶数的（收入 8 格、入住率 4 格）不需要。 */
.income-overpaid-note { margin-bottom: var(--sp-15); }
/* 到账月实收独占一块。形态归全局 .key-panel（白底、圆角、无投影），
   这里只写这一块自己的排版。 */
.report-hero { display: grid; gap: var(--sp-05); }
/* grid 子项默认 min-width:auto：内容最小宽度比格子宽时，它不缩而是把格子撑破。
   这块面板在 320px 下只有 238px，「实收（到账月）」+「近 12 个月」最小宽度就有 241px */
.report-hero > * { min-width: 0; }
.report-hero-head { display: flex; align-items: baseline; justify-content: space-between; gap: var(--sp-2); flex-wrap: wrap; }
.report-hero-label { font-size: var(--fs-sm); font-weight: 600; }
.report-hero-range { font-size: var(--fs-xs); color: var(--text-muted); }
.report-hero-value { display: block; font-size: var(--fs-hero); font-weight: 650; letter-spacing: -.03em; line-height: 1.15; color: var(--text-title); font-variant-numeric: tabular-nums; }
.report-hero-note { font-size: var(--fs-xs); line-height: 1.6; color: var(--text-muted); }
.report-hero-change { font-size: var(--fs-sm); color: var(--text-secondary); }
.report-hero-change b { margin-left: var(--sp-05); font-weight: 650; color: var(--text-title); }
.report-hero-change b.tone-ok { color: var(--success); }
.report-hero-change b.tone-bad { color: var(--danger); }
/* 月份是下钻入口：看起来仍是表格里的一个数，悬停和聚焦时才露出它能点 */
.month-link { padding: var(--sp-0); background: none; border: 0; color: var(--primary-ink); font: inherit; cursor: pointer; text-decoration: underline; text-decoration-color: transparent; text-underline-offset: 3px; transition: text-decoration-color var(--dur-fast) var(--ease-out); }
.month-link:hover, .month-link:focus-visible { text-decoration-color: currentColor; }
.bill-link, .stat-link { color: var(--primary-ink); text-decoration: underline; text-decoration-color: transparent; text-underline-offset: 3px; transition: text-decoration-color var(--dur-fast) var(--ease-out); }
.bill-link:hover, .bill-link:focus-visible, .stat-link:hover, .stat-link:focus-visible { text-decoration-color: currentColor; }
.stat-link { display: inline-block; margin-top: var(--sp-05); font-size: var(--fs-xs); font-weight: 600; }
/* container-type 让金额字号可以按「卡片自己的宽度」缩放（下面的 cqi），金额再长也不会撑出方框 */
.report-stats .stat { min-width: 0; padding: var(--sp-15) var(--sp-25); background: var(--card); border: 0; border-radius: 0; }
/* 概览条的金额不走容器查询字号：container-type: inline-size 在 flex 子项上
   会与「按宽度算字号」互相牵制，实测金额会缩到几乎看不见。
   这里直接给定档位，长金额靠 .stat-value 的省略兜底。 */
.report-stats .stat-label { display: block; color: var(--text-secondary); font-size: var(--fs-xs); line-height: 1.35; white-space: normal; }
/* 十几位的金额比任何「每行 4 格」的排布都宽：允许它自己撑开格子，
   一行放不下就换行，而不是让相邻两格的数字叠在一起。 */
.report-stats .report-stat-value { display: block; font-size: var(--fs-section); font-weight: 700; letter-spacing: -.02em; line-height: 1.25; color: var(--text-title); white-space: nowrap; font-variant-numeric: tabular-nums; }
.report-stat-value { display: block; max-width: 100%; overflow: visible; overflow-wrap: anywhere; font-size: min(var(--fs-title), 8.5cqi); font-variant-numeric: tabular-nums; font-weight: 700; line-height: 1.25; letter-spacing: -.02em; }
.income-formula { margin: calc(var(--sp-1) * -1) 0 0; font-size: var(--fs-xs); line-height: 1.6; }
.stat-note { display: block; font-size: var(--fs-2xs); }
.report-section :deep(.business-td .amount-value) { display: inline-block; min-width: max-content; }
/* 内容区 = 窗口宽 − 侧边栏，窗口 1280 以下一行 4 张每张只剩 ~190px，字号被压得太小，改一行 2 张 */
@media (max-width: 1280px) {
  .income-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 992px) {
  .cost-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .deposit-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  /* 5 格排 2 列，最后一项占满整行，右侧不留空地 */
  .deposit-stats .stat:last-child { grid-column: 1 / -1; }
  .cost-stats .stat:last-child { grid-column: 1 / -1; }
  .occupancy-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .vacancy-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .vacancy-stats .stat:last-child { grid-column: 1 / -1; }
}
.report-chart-panel { padding: var(--sp-2); background: var(--card); border: 1px solid var(--line); border-radius: var(--radius); box-shadow: var(--shadow-card); }
/* 图表卡的标题行比全局 .panel-header 紧凑 */
.panel-header { gap: var(--sp-1); margin-bottom: var(--sp-1); }
.panel-header h2 { line-height: 1.35; }
.report-chart { width: 100%; }
.report-chart-lg { min-height: 18rem; }
.report-chart-md { min-height: 15rem; }
.info-callout { padding: var(--sp-15) var(--sp-2); color: var(--text-secondary); background: var(--fill); border: 1px solid var(--line); border-radius: var(--radius); }
.progress-value { display: flex; align-items: center; gap: var(--sp-1); min-width: 10rem; }
.progress-track { flex: 1; height: var(--sp-05); overflow: hidden; background: var(--fill-hover); border-radius: 999px; }
.progress-track span { display: block; height: 100%; background: var(--primary); border-radius: inherit; transition: width var(--dur-draw) var(--ease-out); }
.room-stack { display: flex; flex-direction: column; gap: var(--sp-05); }
.report-count-note { margin-bottom: var(--sp-1); }
@media (max-width: 767px) {
  .report-tabs { margin-bottom: var(--sp-2); }
  /* 固定两列，不用 auto-fit：auto-fit 会折叠空轨道，和「最后一项跨列」的规则相冲 */
  .report-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .report-stats .stat:last-child { grid-column: 1 / -1; }
  /* 偶数格的两条不跨：8 格、4 格排两列正好填满 */
  .income-stats .stat:last-child, .occupancy-stats .stat:last-child { grid-column: auto; }
  .cost-stats { grid-template-columns: 1fr; }
  .report-stats .stat { padding: var(--sp-15); }
  .report-stat-value { font-size: min(var(--fs-section), 8.5cqi); }
  .report-section { gap: var(--sp-2); }
}
@media (max-width: 430px) {
  .deposit-stats, .income-stats { grid-template-columns: 1fr; }
  :global(html.font-max) .report-stats { grid-template-columns: 1fr; }
}
</style>
