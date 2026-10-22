<template>
  <div class="page-card reports-page">
    <PageHeader title="统计报表" description="按收入、入住与押金分别核对经营情况">
      <template #actions>
        <!-- 押金台账是全量历史，不按时间范围：在押金页隐藏，免得以为筛选生效了 -->
        <USelect v-if="tab !== 'deposit'" v-model="months" :items="monthItems" value-key="value" aria-label="统计时间范围" @update:model-value="loadAll" />
        <UButton v-if="tab === 'income'" color="neutral" variant="outline" icon="i-lucide-download" :loading="exporting" @click="exportIncome">导出报表</UButton>
      </template>
    </PageHeader>

    <FilterTabs v-model="tab" :items="reportTabs" label="报表类型" class="report-tabs" />

    <LoadState v-if="loadError" :error="loadError" error-description="报表数据加载失败，请检查网络后重试" @retry="loadAll" />
    <LoadState v-else-if="loading && !activeState.loaded" :loading="true" />

    <template v-else>
      <section v-show="tab === 'income'" class="report-section">
        <!-- 深色 centerpiece：到账月实收是这一屏的结论，单独占一块深色面，其余七项留在白底窄带。
             全屏只此一块深色（深色 centerpiece 规则）。
             口径写在面板里：到账月 ≠ 账期，房东对账要的是「这个月实际收到多少」。 -->
        <section class="key-panel report-hero">
          <div class="report-hero-head">
            <span class="key-label report-hero-label">实收（到账月）</span>
            <span class="report-hero-range">近 {{ months }} 个月</span>
          </div>
          <AmountValue class="report-hero-value" :value="incomeHero.value" strong />
          <p class="report-hero-note">按收款发生的月份计入，不是账期口径；窄带里的「账期实收」才是按账单所属账期算的。</p>
        </section>
        <div class="kpi-strip report-kpis income-kpis" aria-label="收入摘要">
          <div v-for="card in incomeCards" :key="card.label" class="kpi-item">
            <span class="kpi-label">{{ card.label }}</span>
            <AmountValue class="report-kpi-value" :value="card.value" :tone="card.label === '维修成本' ? 'bad' : card.label === '净收入' ? netTone(card.value) : 'default'" strong />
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
          <div class="panel-header"><h2>收入趋势</h2><span class="text-muted">近 {{ months }} 个月</span></div>
          <div ref="incomeChartRef" class="report-chart report-chart-lg" role="img" :aria-label="income.rows.length ? '收入趋势，月度金额明细列在下方表格' : '所选时间范围暂无收入记录'" />
        </div>
        <div v-if="overpaidReturnedTotal > 0" class="info-callout income-overpaid-note">退租时退回给租客的多缴不是收入，已在退租当月从租金中冲减（合计 {{ money(overpaidReturnedTotal) }}），「退回多缴」列单列便于对账。</div>
        <DataTable :rows="income.rows" :columns="incomeColumns" :loading="loading" :footer-row="incomeFooter" empty-label="所选时间范围内暂无收入数据">
          <template #month="{ row }"><span class="num">{{ row.month }}</span></template>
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

      <section v-show="tab === 'occupancy'" class="report-section">
        <div class="report-chart-panel"><div class="panel-header"><h2>入住率趋势</h2><span class="text-muted">近 {{ months }} 个月</span></div><div ref="occupancyChartRef" class="report-chart report-chart-lg" role="img" aria-label="入住率趋势，月度入住率明细列在下方表格" /></div>
        <DataTable :rows="occupancy.rows" :columns="occupancyColumns" :loading="loading" empty-label="所选时间范围内暂无入住率数据">
          <template #month="{ row }"><span class="num">{{ row.month }}</span></template>
          <template #rate="{ row }"><div class="progress-value"><div class="progress-track"><span :style="{ width: `${barWidth(row.rate)}%` }" /></div><span class="num">{{ percentText(row.rate) }}</span></div></template>
          <template #occupied="{ row }"><span class="num">{{ row.occupied_room_days }}</span></template>
          <template #total="{ row }"><span class="num">{{ row.total_room_days }}</span></template>
        </DataTable>
      </section>

      <section v-show="tab === 'vacancy'" class="report-section">
        <div class="info-callout">统计窗口：最近 {{ months }} 个月（共 {{ vacancy.window_days }} 天），截至今天；每间房从建档或最早起租日起计，「统计天数」可能少于窗口。空置损失 = 空置天数 × 月租 ÷ 30</div>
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

      <section v-if="isAdmin" v-show="tab === 'cost'" class="report-section">
        <div class="kpi-strip report-kpis cost-kpis" aria-label="维修成本摘要">
          <div class="kpi-item"><span class="kpi-label">房东承担合计</span><AmountValue class="report-kpi-value" :value="cost.total" tone="bad" strong /></div>
          <div class="kpi-item"><span class="kpi-label">已转租客承担</span><AmountValue class="report-kpi-value" :value="cost.tenant_billed" tone="default" strong /></div>
          <div class="kpi-item"><span class="kpi-label">已完成工单</span><span class="num report-kpi-value">{{ cost.order_count || 0 }}</span></div>
        </div>
        <div class="report-chart-panel"><div class="panel-header"><h2>维修支出</h2><span class="text-muted">近 {{ months }} 个月</span></div><div ref="costChartRef" class="report-chart report-chart-md" role="img" aria-label="维修支出趋势，下方表格列出成本分类汇总" /></div>
        <DataTable :rows="cost.by_category" :columns="costColumns" :loading="loading" empty-label="所选时间范围内没有已完成的维修工单">
          <template #label="{ row }">{{ row.label }}</template>
          <template #count="{ row }"><span class="num">{{ row.count }}</span></template>
          <template #amount="{ row }"><AmountValue :value="row.amount" strong /></template>
          <template #share="{ row }"><div class="progress-value"><div class="progress-track"><span :style="{ width: `${cost.total ? Math.round((row.amount / cost.total) * 100) : 0}%` }" /></div><span class="num">{{ cost.total ? Math.round((row.amount / cost.total) * 100) : 0 }}%</span></div></template>
        </DataTable>
      </section>

      <section v-show="tab === 'deposit'" class="report-section">
        <div class="info-callout">押金是押在手里的负债，不计入经营收入。「在手押金」= 累计收取 − 累计退还押金 − 抵扣欠缴；退租时押金抵扣欠缴的部分已转为收入。</div>
        <div class="kpi-strip report-kpis deposit-kpis" aria-label="押金摘要">
          <div class="kpi-item"><span class="kpi-label">累计收取</span><AmountValue class="report-kpi-value" :value="deposit.summary?.collected" tone="ok" strong /></div>
          <div class="kpi-item"><span class="kpi-label">累计退还押金</span><AmountValue class="report-kpi-value" :value="deposit.summary?.refunded" strong /><span v-if="deposit.summary?.refunded_overpaid" class="text-muted kpi-note">另有多缴退还 {{ money(deposit.summary.refunded_overpaid) }}（未含在上数）</span></div>
          <div class="kpi-item"><span class="kpi-label">抵扣欠缴</span><AmountValue class="report-kpi-value" :value="deposit.summary?.applied ?? 0" strong /><span class="text-muted kpi-note">退租结算用押金核销的欠缴</span></div>
          <div class="kpi-item"><span class="kpi-label">在手押金</span><AmountValue class="report-kpi-value" :value="deposit.summary?.holding" tone="default" strong /></div>
          <div class="kpi-item"><span class="kpi-label">待退给租客</span><AmountValue class="report-kpi-value" :value="deposit.summary?.pending_refund" :tone="deposit.summary?.pending_refund > 0 ? 'bad' : 'muted'" strong /><span v-if="deposit.summary?.pending_overpaid" class="text-muted kpi-note">另有多缴待退 {{ money(deposit.summary.pending_overpaid) }}（未含在上数）</span></div>
        </div>
        <div v-if="deposit.total_count > deposit.rows.length" class="text-muted report-count-note">共 {{ deposit.total_count }} 条记录，当前显示最近 {{ deposit.rows.length }} 条；上方汇总为全量金额</div>
        <DataTable :rows="depositRows" :columns="depositColumns" :loading="loading" empty-label="还没有押金收付记录">
          <template #kind="{ row }"><StatusBadge :map="DEPOSIT_KIND" :status="row.kind" /></template>
          <template #billNo="{ row }"><span class="num">{{ row.bill_no }}</span></template>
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
import { money, percentText, ROOM_STATUS, SEMANTIC } from '../utils/format'
import { saveBlob } from '../utils/download'
import echarts from '../utils/echarts'
import PageHeader from '../components/ui/PageHeader.vue'
import FilterTabs from '../components/ui/FilterTabs.vue'
import DataTable from '../components/ui/DataTable.vue'
import LoadState from '../components/ui/LoadState.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import StatusBadge from '../components/ui/StatusBadge.vue'
import RoomCode from '../components/ui/RoomCode.vue'
import { chartTokens, baseTooltip, axisX, axisY, legend, emptyChartOption, bindThemeChange, withAlpha } from '../utils/echarts'

const tab = ref('income')
const months = ref(12)
const reportStates = reactive({})
const mounted = ref(false)

// 「维修成本」是管理员接口（reports/cost 带 require_admin）。tab 不加 v-if 时，
// 房管员一点就 403 → loadError → 整页变「网络失败」，而每个 pane 都 v-show
// "当前 tab && !loadError"，另外四个 tab 一起被藏，「重新加载」必然再 403 死循环。
const userStore = useUserStore()
const isAdmin = computed(() => userStore.isAdmin)

const monthItems = [
  { label: '近 6 个月', value: 6 },
  { label: '近 12 个月', value: 12 },
  { label: '近 24 个月', value: 24 },
]
const reportTabs = computed(() => [
  { label: '收入统计', value: 'income' },
  { label: '入住率', value: 'occupancy' },
  { label: '空置分析', value: 'vacancy' },
  ...(isAdmin.value ? [{ label: '维修成本', value: 'cost' }] : []),
  { label: '押金台账', value: 'deposit' },
])

const incomeColumns = [
  { key: 'month', label: '月份', width: '7rem' },
  { key: 'due', label: '应收（元）', align: 'right' },
  { key: 'periodReceived', label: '应收账期实收（元）', align: 'right' },
  { key: 'received', label: '实收到账月（元）', align: 'right' },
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
  if (name === 'vacancy') return { rows: [], window_days: 0 }
  if (name === 'cost') return { by_category: [], by_month: [], months: [], total: 0, tenant_billed: 0, order_count: 0 }
  return { summary: {}, rows: [], total_count: 0 }
}

const stateKey = (name, selectedMonths = months.value) => `${name}:${selectedMonths}`
const getState = (name, selectedMonths = months.value) => {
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

const activeState = computed(() => getState(tab.value, months.value))
const loading = computed(() => activeState.value.loading)
const loadError = computed(() => activeState.value.error)
const income = computed(() => getState('income', months.value).data)
const occupancy = computed(() => getState('occupancy', months.value).data)
const vacancy = computed(() => getState('vacancy', months.value).data)
const cost = computed(() => getState('cost', months.value).data)
const deposit = computed(() => getState('deposit', months.value).data)

const depositRows = computed(() => deposit.value.rows || [])

watch(tab, (name) => onTabChange(name))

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
    { label: '租金收入', value: t.rent || 0, color: SEMANTIC.info },
    { label: '水电收入', value: t.utility || 0, color: SEMANTIC.warning },
    { label: '其他收入', value: t.other || 0, color: SEMANTIC.muted },
    { label: '维修成本', value: t.cost || 0, color: SEMANTIC.danger },
    { label: '净收入', value: t.net || 0, color: SEMANTIC.title },
  ]
})
// 到账月实收：整页的结论，单独一块深色面板（模板里的 .report-hero）
const incomeHero = computed(() => ({ value: income.value.total?.received || 0 }))
const netTone = (value) => Number(value) < 0 ? 'bad' : 'ok'
// 入住率 / 空置率：总房日为 0 时后端给 null，显示「—」而不是 0%（U-31）
const hasRate = (value) => value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value))
const barWidth = (value) => (hasRate(value) ? Math.min(100, Math.max(0, Number(value))) : 0)

let chart1 = null
let chart2 = null
let chart3 = null
const incomeChartRef = ref()
const occupancyChartRef = ref()
const costChartRef = ref()
const chartNodes = { income: null, occupancy: null, cost: null }
let resizeObserver = null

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

const canRender = (name, chartRef) => mounted.value && tab.value === name && chartRef.value

const renderIncome = () => {
  if (!canRender('income', incomeChartRef)) return
  if (chart1 && chartNodes.income !== incomeChartRef.value) {
    chart1.dispose()
    chart1 = null
  }
  if (!chart1) chart1 = echarts.init(incomeChartRef.value)
  const t = chartTokens()
  const rows = income.value.rows
  if (!rows.length) {
    chart1.setOption(emptyChartOption(t, '所选时间范围内暂无数据'), { notMerge: true })
    return
  }
  chart1.setOption({
    animation: false, tooltip: { trigger: 'axis', ...baseTooltip(t), valueFormatter: money },
    legend: legend(t),
    grid: { left: 16, right: 16, top: 24, bottom: 46, containLabel: true },
    xAxis: axisX(t, rows.map((r) => r.month)),
    yAxis: axisY(t, { formatter: money }),
    series: [
      // 原来这里画「租金 + 水电」两根柱，再画一根「实收合计」线 —— 但合计含「其他」，
      // 图里没画其他，所以合计线永远比两根柱之和还高，用户对不上账。
      // 改成：实收三项堆叠（堆叠高度天然等于合计，不用再单画合计线），应收作为虚线目标压在上面。
      { name: '租金实收', type: 'bar', stack: 'received', barWidth: 22, data: rows.map((r) => r.rent_received), itemStyle: { color: t.primary } },
      { name: '水电实收', type: 'bar', stack: 'received', data: rows.map((r) => r.utility_received), itemStyle: { color: t.success } },
      { name: '其他实收', type: 'bar', stack: 'received', data: rows.map((r) => r.other_received), itemStyle: { color: t.muted } },
      { name: '应收', type: 'line', smooth: true, symbol: 'emptyCircle', symbolSize: 7, data: rows.map((r) => r.due), itemStyle: { color: t.primarySoft }, lineStyle: { type: 'dashed', width: 2 } },
    ],
  }, { notMerge: true })
}

const renderOccupancy = () => {
  if (!canRender('occupancy', occupancyChartRef)) return
  if (chart2 && chartNodes.occupancy !== occupancyChartRef.value) {
    chart2.dispose()
    chart2 = null
  }
  if (!chart2) chart2 = echarts.init(occupancyChartRef.value)
  const t = chartTokens()
  const rows = occupancy.value.rows
  if (!rows.length) {
    chart2.setOption(emptyChartOption(t, '所选时间范围内暂无数据'), { notMerge: true })
    return
  }
  chart2.setOption({
    animation: false, tooltip: { trigger: 'axis', ...baseTooltip(t), valueFormatter: (v) => v + '%' },
    grid: { left: 60, right: 24, top: 24, bottom: 40 },
    xAxis: axisX(t, rows.map((r) => r.month)),
    yAxis: { ...axisY(t), max: 100, axisLabel: { color: t.muted, fontSize: t.font, formatter: '{value}%' } },
    series: [{
      type: 'line', smooth: true, symbol: 'circle', symbolSize: 8,
      data: rows.map((r) => r.rate),
      itemStyle: { color: t.primary },
      lineStyle: { width: 3, color: t.primary },
      areaStyle: { color: withAlpha(t.primary, 0.12) },
      markLine: { data: [{ yAxis: 80, name: '健康线' }], lineStyle: { color: t.success, type: 'dashed' }, label: { formatter: '健康线 80%', color: t.success }, symbol: 'none' },
    }],
  }, { notMerge: true })
}

const renderCost = () => {
  if (!canRender('cost', costChartRef)) return
  if (chart3 && chartNodes.cost !== costChartRef.value) {
    chart3.dispose()
    chart3 = null
  }
  if (!chart3) chart3 = echarts.init(costChartRef.value)
  const t = chartTokens()
  const months = cost.value.months || []
  if (!months.length || !cost.value.total) {
    chart3.setOption(emptyChartOption(t, '所选时间范围内没有维修支出'), { notMerge: true })
    return
  }
  chart3.setOption({
    animation: false, tooltip: { trigger: 'axis', ...baseTooltip(t), valueFormatter: money },
    grid: { left: 16, right: 16, top: 24, bottom: 40, containLabel: true },
    xAxis: axisX(t, months),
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
  }, { notMerge: true })
}

const renderActive = () => {
  if (!mounted.value) return
  if (tab.value === 'income' && getState('income').loaded) renderIncome()
  if (tab.value === 'occupancy' && getState('occupancy').loaded) renderOccupancy()
  if (tab.value === 'cost' && getState('cost').loaded) renderCost()
}

const resizeActive = () => {
  if (!mounted.value) return
  if (tab.value === 'income') chart1?.resize()
  if (tab.value === 'occupancy') chart2?.resize()
  if (tab.value === 'cost') chart3?.resize()
}

const disposeChart = (name) => {
  if (name === 'income') {
    chart1?.dispose()
    chart1 = null
  } else if (name === 'occupancy') {
    chart2?.dispose()
    chart2 = null
  } else if (name === 'cost') {
    chart3?.dispose()
    chart3 = null
  }
}

const chartInstance = (name) => name === 'income' ? chart1 : name === 'occupancy' ? chart2 : chart3

const chartEntries = [
  { name: 'income', ref: incomeChartRef, render: renderIncome },
  { name: 'occupancy', ref: occupancyChartRef, render: renderOccupancy },
  { name: 'cost', ref: costChartRef, render: renderCost },
]

// v-if 在错误态、初始加载态和权限变化时会替换图表节点。ECharts 实例必须跟着
// 节点生命周期释放，否则旧实例会继续监听已经不在文档中的 canvas。
const syncChartNode = (entry, node) => {
  const previous = chartNodes[entry.name]
  if (previous === node) {
    if (node) resizeObserver?.observe(node)
    return
  }
  if (previous) resizeObserver?.unobserve(previous)
  disposeChart(entry.name)
  chartNodes[entry.name] = node || null
  if (!node) return
  resizeObserver?.observe(node)
  if (!mounted.value || tab.value !== entry.name || !getState(entry.name, months.value).loaded) return
  nextTick(() => {
    if (mounted.value && chartNodes[entry.name] === node && tab.value === entry.name && getState(entry.name, months.value).loaded) {
      if (!chartInstance(entry.name)) entry.render()
      resizeActive()
    }
  })
}

for (const entry of chartEntries) {
  watch(entry.ref, (node) => syncChartNode(entry, node), { flush: 'post' })
}

const fetchReport = (name, selectedMonths) => {
  if (name === 'income') return getIncomeReport({ months: selectedMonths })
  if (name === 'occupancy') return getOccupancyReport({ months: selectedMonths })
  if (name === 'vacancy') return getVacancyReport({ months: selectedMonths })
  if (name === 'cost') return getCostReport({ months: selectedMonths })
  return getDepositReport()
}

const loadTab = async (name, selectedMonths = months.value, { force = false } = {}) => {
  const state = getState(name, selectedMonths)
  if (state.loaded && !state.error && !force) {
    if (tab.value === name && months.value === selectedMonths) {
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
    if (tab.value === name && months.value === selectedMonths) {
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

const loadAll = async () => loadTab(tab.value, months.value, { force: true })

const onTabChange = async (name) => {
  const selectedMonths = months.value
  await loadTab(name, selectedMonths)
}

// 导出走 blob 下载，后端生成要几秒：期间重复点击会并发生成多份文件
const exporting = ref(false)
const exportIncome = async () => {
  if (exporting.value) return
  exporting.value = true
  const selectedMonths = months.value
  try {
    const blob = await exportIncomeReport(selectedMonths)
    saveBlob(blob, `收入报表_近${selectedMonths}个月.xlsx`)
  } catch {
    // 请求层已解析并提示后端错误（含 blob 响应里的中文 message）
  } finally {
    exporting.value = false
  }
}

let unbindTheme = null
onMounted(async () => {
  mounted.value = true
  await nextTick()
  if (typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(() => resizeActive())
  }
  for (const entry of chartEntries) syncChartNode(entry, entry.ref.value)
  unbindTheme = bindThemeChange(() => {
    if (!mounted.value) return
    nextTick(() => renderActive())
  })
  loadTab(tab.value, months.value)
})
onBeforeUnmount(() => {
  mounted.value = false
  for (const state of Object.values(reportStates)) state.requestVersion += 1
  resizeObserver?.disconnect()
  unbindTheme?.()
  disposeChart('income')
  disposeChart('occupancy')
  disposeChart('cost')
})
</script>

<style scoped>
/* 收入构成：单根堆叠条 + 下方图例。堆叠高度天然等于三项之和，
   所以不再单画一根「合计」线（原型的做法就是不用它）。零值段自动消失。 */
.composition-bar { display: flex; height: 30px; gap: var(--sp-05); margin: var(--sp-2) 0 var(--sp-15); }
.composition-bar i { display: block; border-radius: var(--radius-xs); min-width: 4px;
  transform-origin: left; animation: draw .8s cubic-bezier(.2,.7,.3,1) both; }
.seg-rent { background: var(--primary); }
.seg-utility { background: var(--success); }
.seg-other { background: var(--neutral); }
.composition-legend { display: grid; gap: var(--sp-1); }
.composition-legend span { display: flex; align-items: center; gap: var(--sp-1); font-size: var(--fs-xs); color: var(--text-secondary); }
.composition-legend i { width: 9px; height: 9px; border-radius: var(--radius-xs); flex-shrink: 0; }
.composition-legend b { margin-left: auto; color: var(--text-title); font-weight: 650; }
@media (prefers-reduced-motion: reduce) { .composition-bar i { animation: none; transform: none; } }


.report-tabs { margin-bottom: var(--sp-3); }
.report-section { display: grid; grid-template-columns: minmax(0, 1fr); min-width: 0; gap: var(--sp-3); }
.report-section > * { min-width: 0; }
.report-kpis { margin-bottom: var(--sp-0); }
/* 收入摘要有 7 格：固定每行 4 张（2 行），而不是按最小宽度塞满一行——
   一行 7 张每张只剩 ~190px，十几位的金额放不下（金额是固定 17px，不随格子缩）。
   窄带现在是 grid（全局），所以这里的列数是真能生效的。 */
.income-kpis { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.cost-kpis { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.deposit-kpis { grid-template-columns: repeat(5, minmax(0, 1fr)); }
/* 固定列数时最后一行往往填不满（7 格排 4 列 = 4 + 3），窄带右侧会空一块米色，
   看着像坏掉的格子。让最后一项跨到末列把整行填满——
   「净收入」是这一行的结论，占两格也是重要性编码，不是补丁。
   （全局窄带用 auto-fit 不需要这条：auto-fit 会自己折叠空轨道。） */
.income-kpis .kpi-item:last-child { grid-column: 3 / -1; }
.income-overpaid-note { margin-bottom: var(--sp-15); }
/* 深色 centerpiece：到账月实收独占一块。形态归全局 .key-panel（纯色、圆角、无投影），
   这里只写这一块自己的排版。 */
.report-hero { display: grid; gap: var(--sp-05); }
/* grid 子项默认 min-width:auto：内容最小宽度比格子宽时，它不缩而是把格子撑破。
   深色块在 320px 下只有 238px，「实收（到账月）」+「近 12 个月」最小宽度就有 241px */
.report-hero > * { min-width: 0; }
.report-hero-head { display: flex; align-items: baseline; justify-content: space-between; gap: var(--sp-2); flex-wrap: wrap; }
.report-hero-label { font-size: var(--fs-sm); font-weight: 600; }
.report-hero-range { font-size: var(--fs-xs); color: var(--key-ink-dim); }
.report-hero-value { display: block; font-size: var(--fs-hero); font-weight: 700; letter-spacing: -.02em; line-height: 1.15; color: var(--key-ink); font-variant-numeric: tabular-nums; }
.report-hero-note { font-size: var(--fs-xs); line-height: 1.6; color: var(--key-ink-dim); }
/* container-type 让金额字号可以按「卡片自己的宽度」缩放（下面的 cqi），金额再长也不会撑出方框 */
.report-kpis .kpi-item { min-width: 0; padding: var(--sp-15) var(--sp-25); background: var(--card); border: 0; border-radius: 0; }
/* 概览条的金额不走容器查询字号：container-type: inline-size 在 flex 子项上
   会与「按宽度算字号」互相牵制，实测金额会缩到几乎看不见。
   这里直接给定档位，长金额靠 .kpi-value 的省略兜底。 */
.report-kpis .kpi-label { display: block; color: var(--text-secondary); font-size: var(--fs-xs); line-height: 1.35; margin-bottom: var(--sp-05); white-space: normal; }
/* 十几位的金额比任何「每行 4 格」的排布都宽：允许它自己撑开格子，
   一行放不下就换行，而不是让相邻两格的数字叠在一起。 */
.report-kpis .report-kpi-value { display: block; font-size: var(--fs-section); font-weight: 700; letter-spacing: -.02em; line-height: 1.25; color: var(--text-title); white-space: nowrap; font-variant-numeric: tabular-nums; }
.report-kpi-value { display: block; max-width: 100%; overflow: visible; overflow-wrap: anywhere; font-size: min(var(--fs-title), 8.5cqi); font-variant-numeric: tabular-nums; font-weight: 700; line-height: 1.25; letter-spacing: -.02em; }
.income-formula { margin: calc(var(--sp-1) * -1) 0 0; font-size: var(--fs-xs); line-height: 1.6; }
.kpi-note { display: block; margin-top: var(--sp-05); font-size: var(--fs-2xs); }
.report-section :deep(.business-td .amount-value) { display: inline-block; min-width: max-content; }
/* 内容区 = 窗口宽 − 侧边栏，窗口 1280 以下一行 4 张每张只剩 ~190px，字号被压得太小，改一行 2 张 */
@media (max-width: 1280px) {
  .income-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  /* 两列时「跨到末列」就是跨满整行 */
  .income-kpis .kpi-item:last-child { grid-column: 1 / -1; }
}
@media (max-width: 992px) {
  .cost-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .deposit-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  /* 5 格排 2 列，最后一项占满整行，右侧不留空地 */
  .deposit-kpis .kpi-item:last-child { grid-column: 1 / -1; }
  .cost-kpis .kpi-item:last-child { grid-column: 1 / -1; }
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
.progress-track span { display: block; height: 100%; background: var(--primary); border-radius: inherit; }
.room-stack { display: flex; flex-direction: column; gap: var(--sp-05); }
.report-count-note { margin-bottom: var(--sp-1); }
@media (max-width: 767px) {
  .report-tabs { margin-bottom: var(--sp-2); }
  /* 固定两列，不用 auto-fit：auto-fit 会折叠空轨道，和「最后一项跨列」的规则相冲 */
  .report-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .report-kpis .kpi-item:last-child { grid-column: 1 / -1; }
  .cost-kpis { grid-template-columns: 1fr; }
  .report-kpis .kpi-item { padding: var(--sp-15); }
  .report-kpi-value { font-size: min(var(--fs-section), 8.5cqi); }
  .report-section { gap: var(--sp-2); }
}
@media (max-width: 430px) {
  .deposit-kpis, .income-kpis { grid-template-columns: 1fr; }
  :global(html.font-max) .report-kpis { grid-template-columns: 1fr; }
}
</style>
