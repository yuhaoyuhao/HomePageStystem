<template>
  <div class="page-card">
    <div class="flex-between mb-16">
      <el-tabs v-model="tab" style="flex:1">
        <el-tab-pane label="收入统计" name="income" />
        <el-tab-pane label="入住率" name="occupancy" />
        <el-tab-pane label="空置分析" name="vacancy" />
        <el-tab-pane label="维修成本" name="cost" />
        <el-tab-pane label="押金台账" name="deposit" />
      </el-tabs>
      <div class="flex gap-12">
        <el-select v-model="months" style="width:110px" @change="loadAll">
          <el-option label="近 6 个月" :value="6" />
          <el-option label="近 12 个月" :value="12" />
          <el-option label="近 24 个月" :value="24" />
        </el-select>
        <el-button v-if="tab === 'income'" @click="exportIncome"><el-icon><Download /></el-icon>&nbsp;导出</el-button>
      </div>
    </div>

    <!-- 收入统计 -->
    <LoadFailed :error="loadError" description="报表数据加载失败，请检查网络后重试" @retry="loadAll" />

    <div v-show="tab === 'income' && !loadError">
      <el-row :gutter="16" class="mb-16">
        <el-col v-for="card in incomeCards" :key="card.label" :xs="12" :sm="8" :md="4">
          <div class="income-card" :style="{ '--accent': card.color }">
            <div class="text-13" style="color:var(--text-secondary)">{{ card.label }}</div>
            <div class="num kpi-num">{{ money(card.value) }}</div>
          </div>
        </el-col>
      </el-row>
      <div ref="incomeChartRef" style="height: 300px"></div>
      <el-table :data="income.rows" size="small" stripe class="mt-16" show-summary :summary-method="incomeSummary">
        <el-table-column prop="month" label="月份" width="100" />
        <el-table-column label="应收" align="right"><template #default="{ row }"><span class="num">{{ money(row.due) }}</span></template></el-table-column>
        <el-table-column label="实收" align="right"><template #default="{ row }"><span class="num fw-600">{{ money(row.received) }}</span></template></el-table-column>
        <el-table-column label="租金" align="right"><template #default="{ row }"><span class="num">{{ money(row.rent_received) }}</span></template></el-table-column>
        <el-table-column label="水电" align="right"><template #default="{ row }"><span class="num">{{ money(row.utility_received) }}</span></template></el-table-column>
        <el-table-column label="其他" align="right"><template #default="{ row }"><span class="num">{{ money(row.other_received) }}</span></template></el-table-column>
        <el-table-column label="维修成本" align="right">
          <template #default="{ row }">
            <span class="num" :style="{ color: row.cost > 0 ? 'var(--warning)' : 'var(--text-muted)' }">
              {{ row.cost > 0 ? '-' + money(row.cost).slice(1) : '—' }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="净收入" align="right">
          <template #default="{ row }"><span class="num fw-600">{{ money(row.net) }}</span></template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 入住率 -->
    <div v-show="tab === 'occupancy' && !loadError">
      <div ref="occupancyChartRef" style="height: 320px"></div>
      <el-table :data="occupancy.rows" size="small" stripe class="mt-16">
        <el-table-column prop="month" label="月份" width="100" />
        <el-table-column label="入住率" align="right">
          <template #default="{ row }">
            <el-progress :percentage="row.rate || 0" :stroke-width="10" :color="row.rate >= 80 ? SEMANTIC.success : row.rate >= 60 ? SEMANTIC.info : SEMANTIC.warning" style="width:220px" />
          </template>
        </el-table-column>
        <el-table-column label="在租房间·天" align="right"><template #default="{ row }"><span class="num">{{ row.occupied_room_days }}</span></template></el-table-column>
        <el-table-column label="总房间·天" align="right"><template #default="{ row }"><span class="num">{{ row.total_room_days }}</span></template></el-table-column>
      </el-table>
    </div>

    <!-- 空置分析 -->
    <div v-show="tab === 'vacancy' && !loadError">
      <el-alert type="info" :closable="false" class="mb-16"
        :title="`统计窗口：最近 ${months} 个月（共 ${vacancy.window_days} 天），空置损失 = 空置天数 × 月租 ÷ 30`" />
      <el-table :data="vacancy.rows" size="small" stripe v-loading="loading">
        <el-table-column label="房间" min-width="130">
          <template #default="{ row }">
            <span class="fw-600">{{ row.room_no }}</span>
            <span class="text-12 text-muted inline-sub">{{ row.courtyard_name }}</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <StatusTag :map="ROOM_STATUS" :status="row.status" size="small" />
          </template>
        </el-table-column>
        <el-table-column label="月租" min-width="90" align="right">
          <template #default="{ row }"><span class="num">{{ money(row.rent_price, 0) }}</span></template>
        </el-table-column>
        <el-table-column label="在租天数" min-width="100" align="right">
          <template #default="{ row }"><span class="num">{{ row.occupied_days }}</span></template>
        </el-table-column>
        <el-table-column label="空置天数" min-width="100" align="right">
          <template #default="{ row }"><span class="num">{{ row.vacant_days }}</span></template>
        </el-table-column>
        <el-table-column label="空置率" min-width="150">
          <template #default="{ row }">
            <el-progress :percentage="row.vacancy_rate" :stroke-width="10" :color="row.vacancy_rate <= 20 ? SEMANTIC.success : row.vacancy_rate <= 50 ? SEMANTIC.warning : SEMANTIC.danger" />
          </template>
        </el-table-column>
        <el-table-column label="空置损失估算" min-width="130" align="right" sortable :sort-by="'estimated_loss'">
          <template #default="{ row }">
            <span class="num" :style="{ color: row.estimated_loss > 0 ? 'var(--danger)' : 'var(--success)', fontWeight: 600 }">{{ money(row.estimated_loss) }}</span>
          </template>
        </el-table-column>
      </el-table>
    </div>
    <!-- 维修成本 -->
    <div v-show="tab === 'cost' && !loadError">
      <el-row :gutter="16" class="mb-16">
        <el-col :xs="24" :sm="8">
          <div class="income-card" :style="{ '--accent': SEMANTIC.danger }">
            <div class="text-13" style="color:var(--text-secondary)">房东承担合计</div>
            <div class="num kpi-num">{{ money(cost.total) }}</div>
          </div>
        </el-col>
        <el-col :xs="24" :sm="8">
          <div class="income-card" :style="{ '--accent': SEMANTIC.warning }">
            <div class="text-13" style="color:var(--text-secondary)">已转租客承担</div>
            <div class="num kpi-num">{{ money(cost.tenant_billed) }}</div>
          </div>
        </el-col>
        <el-col :xs="24" :sm="8">
          <div class="income-card" :style="{ '--accent': SEMANTIC.primary }">
            <div class="text-13" style="color:var(--text-secondary)">已完成工单</div>
            <div class="num kpi-num">{{ cost.order_count || 0 }}</div>
          </div>
        </el-col>
      </el-row>
      <div ref="costChartRef" style="height: 280px"></div>
      <el-table :data="cost.by_category" size="small" stripe class="mt-16" empty-text="所选时间范围内没有已完成的维修工单">
        <el-table-column prop="label" label="分类" min-width="120" />
        <el-table-column label="工单数" align="right" min-width="100">
          <template #default="{ row }"><span class="num">{{ row.count }}</span></template>
        </el-table-column>
        <el-table-column label="费用合计" align="right" min-width="130">
          <template #default="{ row }"><span class="num fw-600">{{ money(row.amount) }}</span></template>
        </el-table-column>
        <el-table-column label="占比" min-width="180">
          <template #default="{ row }">
            <el-progress :percentage="cost.total ? Math.round((row.amount / cost.total) * 100) : 0" :stroke-width="10" />
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 押金台账 -->
    <div v-show="tab === 'deposit' && !loadError">
      <el-alert
        type="info"
        :closable="false"
        class="mb-16"
        title="押金是押在手里的负债，不计入经营收入。「在手押金」= 累计收取 − 累计退还。"
      />
      <el-row :gutter="16" class="mb-16">
        <el-col :xs="12" :sm="6">
          <div class="income-card" :style="{ '--accent': SEMANTIC.success }">
            <div class="text-13" style="color:var(--text-secondary)">累计收取</div>
            <div class="num kpi-num">{{ money(deposit.summary?.collected) }}</div>
          </div>
        </el-col>
        <el-col :xs="12" :sm="6">
          <div class="income-card" :style="{ '--accent': SEMANTIC.info }">
            <div class="text-13" style="color:var(--text-secondary)">累计退还</div>
            <div class="num kpi-num">{{ money(deposit.summary?.refunded) }}</div>
          </div>
        </el-col>
        <el-col :xs="12" :sm="6">
          <div class="income-card" :style="{ '--accent': SEMANTIC.primary }">
            <div class="text-13" style="color:var(--text-secondary)">在手押金</div>
            <div class="num kpi-num">{{ money(deposit.summary?.holding) }}</div>
          </div>
        </el-col>
        <el-col :xs="12" :sm="6">
          <div class="income-card" :style="{ '--accent': deposit.summary?.pending_refund > 0 ? SEMANTIC.danger : SEMANTIC.muted }">
            <div class="text-13" style="color:var(--text-secondary)">待退给租客</div>
            <div class="num kpi-num">{{ money(deposit.summary?.pending_refund) }}</div>
          </div>
        </el-col>
      </el-row>
      <el-table :data="deposit.rows" size="small" stripe empty-text="还没有押金收付记录">
        <el-table-column label="方向" width="80">
          <template #default="{ row }">
            <el-tag :type="row.kind === '退还' ? 'warning' : 'success'" size="small" effect="light">{{ row.kind }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="bill_no" label="单号" min-width="140">
          <template #default="{ row }"><span class="num text-12">{{ row.bill_no }}</span></template>
        </el-table-column>
        <el-table-column label="房间 / 租客" min-width="160">
          <template #default="{ row }">
            <span class="fw-600">{{ row.room_no }}</span>
            <span class="text-12 text-muted inline-sub">{{ row.courtyard_name }} · {{ row.tenant_name }}</span>
          </template>
        </el-table-column>
        <el-table-column label="金额" align="right" min-width="110">
          <template #default="{ row }"><span class="num">{{ money(row.amount_due) }}</span></template>
        </el-table-column>
        <el-table-column label="已收/已退" align="right" min-width="110">
          <template #default="{ row }"><span class="num fw-600">{{ money(row.amount_received) }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <StatusTag :map="BILL_STATUS" :status="row.status" size="small" />
          </template>
        </el-table-column>
        <el-table-column prop="due_date" label="日期" min-width="110">
          <template #default="{ row }"><span class="num text-12">{{ row.due_date }}</span></template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { getIncomeReport, getOccupancyReport, getVacancyReport, getCostReport, getDepositReport, exportIncomeReport } from '../api'
import { money, BILL_STATUS, ROOM_STATUS, SEMANTIC } from '../utils/format'
import echarts from '../utils/echarts'
import StatusTag from '../components/StatusTag.vue'
import LoadFailed from '../components/LoadFailed.vue'
import { chartTokens, baseTooltip, axisX, axisY, legend, emptyChartOption, bindThemeChange, withAlpha } from '../utils/echarts'

const tab = ref('income')
const months = ref(12)
const loading = ref(false)
const loadError = ref(null)
const income = ref({ rows: [], total: {} })
const occupancy = ref({ rows: [] })
const vacancy = ref({ rows: [], window_days: 0 })
const cost = ref({ by_category: [], by_month: [], months: [], total: 0, tenant_billed: 0, order_count: 0 })
const deposit = ref({ summary: {}, rows: [] })

watch(tab, (name) => onTabChange(name))

const incomeCards = computed(() => {
  const t = income.value.total || {}
  return [
    { label: '累计应收', value: t.due || 0, color: SEMANTIC.primary },
    { label: '累计实收', value: t.received || 0, color: SEMANTIC.success },
    { label: '租金收入', value: t.rent || 0, color: SEMANTIC.info },
    { label: '水电收入', value: t.utility || 0, color: SEMANTIC.warning },
    { label: '维修成本', value: t.cost || 0, color: SEMANTIC.danger },
    { label: '净收入', value: t.net || 0, color: SEMANTIC.title },
  ]
})

let chart1 = null
let chart2 = null
let chart3 = null
const incomeChartRef = ref()
const occupancyChartRef = ref()
const costChartRef = ref()

const incomeSummary = ({ columns, data }) =>
  columns.map((col, i) => {
    if (i === 0) return '合计'
    const key = ['month', 'due', 'received', 'rent_received', 'utility_received', 'other_received', 'cost', 'net'][i]
    return i === 1 ? '—' : money(data.reduce((s, row) => s + (row[key] || 0), 0))
  })

const renderIncome = () => {
  if (chart1) chart1.dispose()
  chart1 = echarts.init(incomeChartRef.value)
  const t = chartTokens()
  const rows = income.value.rows
  if (!rows.length) {
    chart1.setOption(emptyChartOption(t, '所选时间范围内暂无数据'))
    return
  }
  chart1.setOption({
    tooltip: { trigger: 'axis', ...baseTooltip(t), valueFormatter: (v) => '¥' + Number(v).toLocaleString() },
    legend: legend(t),
    grid: { left: 60, right: 16, top: 24, bottom: 46 },
    xAxis: axisX(t, rows.map((r) => r.month)),
    yAxis: axisY(t, { formatter: (v) => (v >= 10000 ? v / 10000 + 'w' : v) }),
    series: [
      { name: '应收', type: 'bar', barWidth: 14, data: rows.map((r) => r.due), itemStyle: { color: t.primarySoft, borderRadius: [5, 5, 0, 0] } },
      { name: '租金实收', type: 'bar', barWidth: 14, data: rows.map((r) => r.rent_received), itemStyle: { color: t.primary, borderRadius: [5, 5, 0, 0] } },
      { name: '水电实收', type: 'bar', barWidth: 14, data: rows.map((r) => r.utility_received), itemStyle: { color: t.success, borderRadius: [5, 5, 0, 0] } },
      { name: '实收合计', type: 'line', smooth: true, symbolSize: 6, data: rows.map((r) => r.received), itemStyle: { color: t.warning } },
    ],
  })
}

const renderOccupancy = () => {
  if (chart2) chart2.dispose()
  chart2 = echarts.init(occupancyChartRef.value)
  const t = chartTokens()
  const rows = occupancy.value.rows
  if (!rows.length) {
    chart2.setOption(emptyChartOption(t, '所选时间范围内暂无数据'))
    return
  }
  chart2.setOption({
    tooltip: { trigger: 'axis', ...baseTooltip(t), valueFormatter: (v) => v + '%' },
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
  })
}

const renderCost = () => {
  if (chart3) chart3.dispose()
  chart3 = echarts.init(costChartRef.value)
  const t = chartTokens()
  const months = cost.value.months || []
  if (!months.length || !cost.value.total) {
    chart3.setOption(emptyChartOption(t, '所选时间范围内没有维修支出'))
    return
  }
  chart3.setOption({
    tooltip: { trigger: 'axis', ...baseTooltip(t), valueFormatter: (v) => '¥' + Number(v).toLocaleString() },
    grid: { left: 60, right: 16, top: 24, bottom: 40 },
    xAxis: axisX(t, months),
    yAxis: axisY(t),
    series: [
      {
        name: '维修支出',
        type: 'bar',
        barWidth: 16,
        data: cost.value.by_month,
        itemStyle: { color: t.danger, borderRadius: [5, 5, 0, 0] },
      },
    ],
  })
}

const loadedTabs = new Set()
const loadTab = async (name) => {
  loading.value = true
  loadError.value = null
  try {
    if (name === 'income') {
      income.value = await getIncomeReport({ months: months.value })
      await nextTick()
      renderIncome()
    } else if (name === 'occupancy') {
      occupancy.value = await getOccupancyReport({ months: months.value })
      await nextTick()
      renderOccupancy()
    } else if (name === 'vacancy') {
      vacancy.value = await getVacancyReport({ months: months.value })
    } else if (name === 'cost') {
      cost.value = await getCostReport({ months: months.value })
      await nextTick()
      renderCost()
    } else {
      deposit.value = await getDepositReport()
    }
    loadedTabs.add(name)
    // 容器在 v-show 隐藏期间初始化会得到 0 尺寸，展示后补一次 resize
    await nextTick()
    if (name === 'income') chart1?.resize()
    if (name === 'occupancy') chart2?.resize()
    if (name === 'cost') chart3?.resize()
  } catch (e) {
    // 报表失败要能就地重试，否则只剩一个空白页，用户不知道是网络还是没数据
    loadError.value = e
  } finally { loading.value = false }
}

const loadAll = async () => {
  loadedTabs.clear()
  await loadTab(tab.value)
}

const onTabChange = async (name) => {
  if (!loadedTabs.has(name)) await loadTab(name)
  await nextTick()
  if (name === 'income') chart1?.resize()
  if (name === 'occupancy') chart2?.resize()
  if (name === 'cost') chart3?.resize()
}

const onResize = () => { chart1?.resize(); chart2?.resize(); chart3?.resize() }

const exportIncome = async () => {
  const blob = await exportIncomeReport(months.value)
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `收入报表_近${months.value}个月.xlsx`
  a.click()
  URL.revokeObjectURL(url)
}

let unbindTheme = null
onMounted(() => {
  loadTab(tab.value)
  window.addEventListener('resize', onResize)
  unbindTheme = bindThemeChange(() => {
    if (chart1) renderIncome()
    if (chart2) renderOccupancy()
    if (chart3) renderCost()
  })
})
onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  unbindTheme?.()
  chart1?.dispose()
  chart2?.dispose()
  chart3?.dispose()
})
</script>

<style scoped>
.income-card {
  background: var(--bg);
  border-radius: 10px;
  padding: 14px 18px;
  border-left: 4px solid var(--accent);
  margin-bottom: 10px;
}
/* KPI 数字随字号档走，六张卡并排时也不撑破 */
.kpi-num {
  font-size:var(--fs-kpi);
  font-weight: 700;
  color: var(--text-title);
  line-height: 1.25;
  white-space: nowrap;
}
@media (max-width: 992px) {
  .kpi-num { font-size:var(--fs-title); }
}
</style>
