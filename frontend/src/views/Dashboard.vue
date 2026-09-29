<template>
  <div>
    <!-- 数据一致性告警：不变量自检发现账务/房态被破坏时置顶提示（修复前别做资金操作） -->
    <el-alert
      v-if="ready && stats.integrity && !stats.integrity.ok"
      type="error"
      :closable="false"
      show-icon
      class="mb-16"
      title="数据一致性检查未通过"
    >
      <div class="text-13">以下不变量被破坏，修复前请勿做收款、退租等资金操作，并联系管理员核查：</div>
      <div v-for="(label, i) in stats.integrity.broken" :key="i" class="text-13">· {{ label }}</div>
    </el-alert>

    <!-- KPI 卡片行（首屏骨架屏；列数随字号档自适应，见 index.css 的 .kpi-grid） -->
    <div class="kpi-grid mb-16">
      <template v-if="stats.loadError">
        <div class="page-card" style="grid-column: 1 / -1">
          <el-empty description="工作台数据加载失败，请检查网络后重试">
            <el-button type="primary" @click="retryLoad">重新加载</el-button>
          </el-empty>
        </div>
      </template>
      <template v-else-if="!ready">
        <div v-for="i in 6" :key="'sk' + i" class="page-card kpi-skeleton">
          <el-skeleton animated :rows="2" />
        </div>
      </template>
      <template v-else>
        <div v-for="card in kpiCards" :key="card.label" class="kpi-card" :class="{ 'is-alert': card.alert }" :style="{ '--accent': card.accent }" @click="card.to && $router.push(card.to)">
          <div>
            <div class="kpi-value-row">
              <span class="kpi-value num">{{ card.value }}</span>
              <span v-if="card.delta != null" class="kpi-delta" :class="card.delta >= 0 ? 'up' : 'down'">
                <el-icon :size="11"><Top v-if="card.delta >= 0" /><Bottom v-else /></el-icon>
                {{ Math.abs(card.delta) }}%
              </span>
            </div>
            <div class="kpi-label">{{ card.label }}</div>
            <div class="kpi-sub">{{ card.sub }}</div>
            <div v-if="card.meter != null" class="kpi-meter">
              <i :style="{ width: Math.min(card.meter, 100) + '%', background: card.accent }"></i>
            </div>
          </div>
          <div class="kpi-icon"><el-icon><component :is="card.icon" /></el-icon></div>
        </div>
      </template>
    </div>

    <!-- 图表行 -->
    <el-row :gutter="16">
      <el-col :md="16" :sm="24" class="mb-16">
        <div class="page-card">
          <div class="flex-between mb-16">
            <div>
              <div class="section-title">近 12 个月收入趋势</div>
              <div class="text-12 text-muted">按收款流水统计（租金 / 水电 / 其他）</div>
            </div>
            <el-radio-group v-model="trendMode" size="small">
              <el-radio-button value="stack">堆叠</el-radio-button>
              <el-radio-button value="total">总额</el-radio-button>
            </el-radio-group>
          </div>
          <div v-if="ready" ref="trendRef" class="chart" style="height: 300px"></div>
          <el-skeleton v-else animated style="height: 300px" />
        </div>
      </el-col>
      <el-col :md="8" :sm="24" class="mb-16">
        <div class="page-card">
          <div class="section-title mb-16">房间状态分布</div>
          <div v-if="ready" ref="roomRef" class="chart" style="height: 300px"></div>
          <el-skeleton v-else animated style="height: 300px" />
        </div>
      </el-col>
    </el-row>

    <!-- 列表行 -->
    <el-row :gutter="16">
      <el-col :md="12" :sm="24" class="mb-16">
        <div class="page-card">
          <div class="flex-between mb-16">
            <div class="section-title">
              <StateDot color="var(--warning)" />90 天内到期合同
            </div>
            <el-button text type="primary" @click="$router.push('/leases')">全部合同</el-button>
          </div>
          <el-table v-if="ready" :data="stats.expiring_leases" size="small" :show-header="true" empty-text="暂无即将到期的合同">
            <el-table-column label="房间" min-width="110">
              <template #default="{ row }">
                <span class="fw-600">{{ row.room_no }}</span>
                <span class="text-12 text-muted inline-sub">{{ row.courtyard_name }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="tenant_name" label="租客" min-width="70" />
            <el-table-column prop="tenant_phone" label="电话" min-width="115" />
            <el-table-column label="到期日" width="105">
              <template #default="{ row }"><span class="num">{{ row.end_date }}</span></template>
            </el-table-column>
            <el-table-column label="剩余" width="96" align="right">
              <template #default="{ row }">
                <el-tag v-if="row.status === 'expired'" type="danger" size="small" effect="dark">已到期</el-tag>
                <el-tag v-else :type="row.days_left <= 30 ? 'warning' : 'info'" size="small" effect="light">{{ row.days_left }} 天</el-tag>
              </template>
            </el-table-column>
          </el-table>
          <el-skeleton v-else animated :rows="4" />
        </div>
      </el-col>
      <el-col :md="12" :sm="24" class="mb-16">
        <div class="page-card">
          <div class="flex-between mb-16">
            <div class="section-title">
              <StateDot color="var(--danger)" />逾期账单
              <el-tag v-if="ready && stats.kpi" size="small" type="danger" effect="light" style="margin-left:8px">
                共 {{ money(stats.kpi.overdue_amount) }}
              </el-tag>
            </div>
            <el-button text type="primary" @click="$router.push('/bills?status=overdue')">去催缴</el-button>
          </div>
          <el-table v-if="ready" :data="stats.overdue_bills" size="small" empty-text="没有逾期账单，继续保持 👍">
            <el-table-column label="房间 / 租客" min-width="130">
              <template #default="{ row }">
                <span class="fw-600">{{ row.room_no }}</span>
                <span class="text-12 text-muted inline-sub">{{ row.tenant_name }}</span>
              </template>
            </el-table-column>
            <el-table-column label="类型" width="70">
              <template #default="{ row }">{{ billTypeLabel(row.type) }}</template>
            </el-table-column>
            <el-table-column label="欠缴" width="95" align="right">
              <template #default="{ row }"><span class="num" style="color:var(--danger)">{{ money(row.amount_remaining) }}</span></template>
            </el-table-column>
            <el-table-column label="逾期" width="86" align="right">
              <template #default="{ row }">
                <el-tag type="danger" size="small" effect="light">{{ row.days_overdue }} 天</el-tag>
              </template>
            </el-table-column>
          </el-table>
          <el-skeleton v-else animated :rows="4" />
        </div>
      </el-col>
    </el-row>

    <!-- 报修待办 -->
    <el-row v-if="ready && stats.open_repairs?.length" :gutter="16">
      <el-col :span="24" class="mb-16">
        <div class="page-card">
          <div class="flex-between mb-16">
            <div class="section-title">
              <StateDot color="var(--warning)" />未处理报修
            </div>
            <el-button text type="primary" @click="$router.push('/repairs')">全部工单</el-button>
          </div>
          <el-table :data="stats.open_repairs" size="small" empty-text="没有待处理的报修">
            <el-table-column prop="order_no" label="工单号" min-width="130">
              <template #default="{ row }"><span class="num text-12">{{ row.order_no }}</span></template>
            </el-table-column>
            <el-table-column label="房间" min-width="120">
              <template #default="{ row }">
                <span class="fw-600">{{ row.room_no }}</span>
                <span class="text-12 text-muted inline-sub">{{ row.courtyard_name }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="title" label="问题" min-width="200" show-overflow-tooltip />
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <StatusTag :map="REPAIR_STATUS" :status="row.status" size="small" />
              </template>
            </el-table-column>
            <el-table-column label="登记" width="110">
              <template #default="{ row }"><span class="num text-12">{{ (row.created_at || '').slice(0, 10) }}</span></template>
            </el-table-column>
          </el-table>
        </div>
      </el-col>
    </el-row>

    <!-- 收款动态 + 应收实收 -->
    <el-row :gutter="16">
      <el-col :md="12" :sm="24" class="mb-16">
        <div class="page-card">
          <div class="section-title mb-16">近 6 个月应收 vs 实收</div>
          <div v-if="ready" ref="dueRef" class="chart" style="height: 240px"></div>
          <el-skeleton v-else animated style="height: 240px" />
        </div>
      </el-col>
      <el-col :md="12" :sm="24" class="mb-16">
        <div class="page-card">
          <div class="section-title mb-16">最近收款</div>
          <template v-if="ready">
            <div v-if="!stats.recent_payments?.length" class="text-muted text-13">暂无收款记录</div>
            <div v-for="p in stats.recent_payments" :key="p.id" class="pay-row">
              <el-icon :color="p.direction === 'out' ? SEMANTIC.warning : SEMANTIC.success" :size="18">
                <Bottom v-if="p.direction === 'out'" /><CircleCheckFilled v-else />
              </el-icon>
              <div class="pay-info">
                <span class="fw-600" :style="{ color: p.direction === 'out' ? 'var(--warning)' : undefined }">
                  {{ p.direction === 'out' ? '-' : '' }}{{ money(p.amount) }}
                </span>
                <span class="text-12 text-muted">
                  {{ p.room_no }} · {{ payMethodLabel(p.pay_method) }}{{ p.direction === 'out' ? ' · 退押金' : '' }}
                </span>
              </div>
              <span class="text-12 text-muted num">{{ (p.paid_at || '').replace('T', ' ').slice(5, 16) }}</span>
            </div>
          </template>
          <el-skeleton v-else animated :rows="4" />
        </div>
      </el-col>
    </el-row>
  </div>
</template>

<script setup>
import { computed, markRaw, onBeforeUnmount, onMounted, reactive, ref, watch, nextTick } from 'vue'
import { Top, Bottom, Wallet, Money, DataLine, HomeFilled, AlarmClock, WarningFilled, CircleCheckFilled, Tools } from '@element-plus/icons-vue'
import { getDashboardStats } from '../api'
import { money, moneyShort, BILL_TYPE, PAY_METHOD, REPAIR_STATUS, ROOM_STATUS, SEMANTIC } from '../utils/format'
import echarts from '../utils/echarts'
import StatusTag from '../components/StatusTag.vue'
import StateDot from '../components/StateDot.vue'
import { chartTokens, baseTooltip, axisX, axisY, legend, emptyChartOption, bindThemeChange, withAlpha } from '../utils/echarts'

const stats = reactive({})
const trendMode = ref('stack')
const ready = ref(false)

const billTypeLabel = (t) => BILL_TYPE[t] || t
const payMethodLabel = (m) => PAY_METHOD[m] || m

// 环比：due_vs_received 的最后两个账期（应收/已收按月对比）
const monthDelta = (key) => {
  const d = stats.due_vs_received
  if (!d?.months?.length || d.months.length < 2) return null
  const cur = Number(d[key][d[key].length - 1] || 0)
  const prev = Number(d[key][d[key].length - 2] || 0)
  if (!prev) return null
  return Math.round((cur - prev) / prev * 1000) / 10
}

const kpiCards = computed(() => {
  const k = stats.kpi || {}
  const rented = stats.room_status?.rented ?? 0
  const dueDelta = monthDelta('due')
  const receivedDelta = monthDelta('received')
  return [
    {
      label: '本月应收', value: moneyShort(k.month_due), sub: '本账期账单合计',
      icon: markRaw(Wallet), accent: SEMANTIC.primary, to: '/bills',
      delta: dueDelta,
    },
    {
      label: '本月已收', value: moneyShort(k.month_received), sub: '本账期已收金额',
      icon: markRaw(Money), accent: SEMANTIC.success, to: '/bills?status=paid',
      delta: receivedDelta,
    },
    {
      label: '回收率', value: k.recovery_rate == null ? '—' : k.recovery_rate + '%',
      sub: k.recovery_rate == null ? '暂无应收' : k.recovery_rate >= 95 ? '健康 ≥95%' : '低于 95%，注意催缴',
      icon: markRaw(DataLine),
      accent: k.recovery_rate == null ? SEMANTIC.muted : k.recovery_rate >= 95 ? SEMANTIC.success : SEMANTIC.warning,
      meter: k.recovery_rate,
    },
    {
      label: '入住率', value: k.occupancy_rate == null ? '—' : k.occupancy_rate + '%',
      sub: `在租 ${rented} / ${k.total_rooms || '-'} 间（空置 ${k.vacant_rooms ?? '-'}）`,
      icon: markRaw(HomeFilled), accent: SEMANTIC.info, to: '/board',
      meter: k.occupancy_rate,
    },
    {
      label: `${k.reminder_days ?? 30} 天内到期`,
      value: k.expiring_30 ?? '—',
      sub: k.expired_pending ? `另有 ${k.expired_pending} 份已到期未退租` : '需跟进续约/退租',
      icon: markRaw(AlarmClock),
      accent: k.expired_pending ? SEMANTIC.danger : SEMANTIC.warning,
      alert: !!k.expired_pending,
      to: '/leases?expiring=30',
    },
    { label: '逾期欠款', value: moneyShort(k.overdue_amount), sub: `${k.overdue_count ?? 0} 笔待催缴`, icon: markRaw(WarningFilled), accent: SEMANTIC.danger, alert: (k.overdue_count ?? 0) > 0, to: '/bills?status=overdue' },
    {
      label: '未处理报修',
      value: k.repair_open ?? '—',
      sub: `今年维修支出 ${moneyShort(k.repair_year_cost)}`,
      icon: markRaw(Tools),
      accent: k.repair_open ? SEMANTIC.warning : SEMANTIC.muted,
      alert: !!k.repair_open,
      to: '/repairs?status=open',
    },
    {
      label: '待退押金',
      value: moneyShort(k.deposit_refund_pending),
      sub: k.deposit_refund_pending > 0 ? '退租已结算，钱还没退给租客' : '没有待退押金',
      icon: markRaw(Wallet),
      accent: k.deposit_refund_pending > 0 ? SEMANTIC.danger : SEMANTIC.muted,
      alert: k.deposit_refund_pending > 0,
      to: '/bills?status=refund',
    },
  ]
})

let charts = []
const trendRef = ref()
const roomRef = ref()
const dueRef = ref()

const renderCharts = () => {
  charts.forEach((c) => c.dispose())
  charts = []
  const t = chartTokens()

  // 收入趋势
  const d = stats.income_trend || { months: [], rent: [], utility: [], other: [] }
  const hasTrend = d.months.length > 0 && [...d.rent, ...d.utility, ...d.other].some((v) => Number(v) > 0)
  const trendChart = echarts.init(trendRef.value)
  if (!hasTrend) {
    trendChart.setOption(emptyChartOption(t))
  } else {
    const totalSeries = d.months.map((m, i) => Number(d.rent[i]) + Number(d.utility[i]) + Number(d.other[i]))
    trendChart.setOption({
      tooltip: { trigger: 'axis', ...baseTooltip(t), valueFormatter: (v) => '¥' + Number(v).toLocaleString() },
      legend: legend(t),
      grid: { left: 56, right: 16, top: 24, bottom: 44 },
      xAxis: axisX(t, d.months),
      yAxis: axisY(t, { formatter: (v) => (v >= 10000 ? v / 10000 + 'w' : v) }),
      series: trendMode.value === 'stack'
        ? [
            { name: '租金', type: 'line', smooth: true, symbol: 'circle', symbolSize: 6, data: d.rent, itemStyle: { color: t.primary }, areaStyle: { color: withAlpha(t.primary, 0.1) }, stack: 'x' },
            { name: '水电', type: 'line', smooth: true, symbol: 'circle', symbolSize: 6, data: d.utility, itemStyle: { color: t.success }, areaStyle: { color: withAlpha(t.success, 0.1) }, stack: 'x' },
            { name: '其他', type: 'line', smooth: true, symbol: 'circle', symbolSize: 6, data: d.other, itemStyle: { color: t.warning }, areaStyle: { color: withAlpha(t.warning, 0.1) }, stack: 'x' },
          ]
        : [{ name: '总收入', type: 'bar', barWidth: 18, data: totalSeries, itemStyle: { color: t.primary, borderRadius: [6, 6, 0, 0] } }],
    })
  }
  charts.push(trendChart)

  // 房态分布（环心显示总房间数）
  const rs = stats.room_status || {}
  const roomData = Object.entries(rs).map(([k, v]) => ({ name: ROOM_STATUS[k]?.label || k, value: v, itemStyle: { color: ROOM_STATUS[k]?.color } })).filter((d2) => d2.value > 0)
  const roomChart = echarts.init(roomRef.value)
  if (!roomData.length) {
    roomChart.setOption(emptyChartOption(t, '暂无房间，先去录入房源'))
  } else {
    const totalRooms = roomData.reduce((s, x) => s + x.value, 0)
    roomChart.setOption({
      tooltip: { trigger: 'item', ...baseTooltip(t), formatter: '{b}: {c} 间（{d}%）' },
      legend: legend(t),
      title: {
        text: String(totalRooms), subtext: '总房间', left: 'center', top: '33%',
        textStyle: { fontSize: Math.round(t.font * 1.7), fontWeight: 700, color: t.title },
        subtextStyle: { fontSize: t.font, color: t.muted },
      },
      series: [
        {
          type: 'pie', radius: ['52%', '74%'], center: ['50%', '44%'],
          label: { show: false },
          itemStyle: { borderColor: t.tooltipBg, borderWidth: 3, borderRadius: 6 },
          data: roomData,
        },
      ],
    })
  }
  charts.push(roomChart)

  // 应收 vs 实收
  const dd = stats.due_vs_received || { months: [], due: [], received: [] }
  const hasDue = dd.months.length > 0 && [...dd.due, ...dd.received].some((v) => Number(v) > 0)
  const dueChart = echarts.init(dueRef.value)
  if (!hasDue) {
    dueChart.setOption(emptyChartOption(t))
  } else {
    dueChart.setOption({
      tooltip: { trigger: 'axis', ...baseTooltip(t), valueFormatter: (v) => '¥' + Number(v).toLocaleString() },
      legend: legend(t),
      grid: { left: 56, right: 16, top: 20, bottom: 40 },
      xAxis: axisX(t, dd.months),
      yAxis: axisY(t),
      series: [
        { name: '应收', type: 'bar', barWidth: 14, data: dd.due, itemStyle: { color: t.primarySoft, borderRadius: [6, 6, 0, 0] } },
        { name: '实收', type: 'bar', barWidth: 14, data: dd.received, itemStyle: { color: t.primary, borderRadius: [6, 6, 0, 0] } },
      ],
    })
  }
  charts.push(dueChart)
}

watch(trendMode, () => renderCharts())

let unbindTheme = null
const retryLoad = () => {
  stats.loadError = false
  ready.value = false
  onMountedLoad()
}
const onMountedLoad = async () => {
  try {
    const data = await getDashboardStats()
    Object.assign(stats, data)
  } catch (e) {
    // 网络失败：进入失败态（错误卡 + 重试），不让骨架屏永久卡住
    stats.loadError = true
  }
  ready.value = true
  await nextTick()
  renderCharts()
}
onMounted(async () => {
  await onMountedLoad()
  window.addEventListener('resize', onResize)
  unbindTheme = bindThemeChange(() => ready.value && renderCharts())
})
const onResize = () => charts.forEach((c) => c.resize())
onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  unbindTheme?.()
  charts.forEach((c) => c.dispose())
})
</script>

<style scoped>
.chart { width: 100%; }
.kpi-skeleton { padding: 18px 20px; }
.kpi-value-row { display: flex; align-items: baseline; gap: 8px; }
.pay-row {
  display: flex; align-items: center; gap: 10px;
  padding: 9px 4px;
  border-bottom: 1px dashed var(--line-soft);
}
.pay-row:last-child { border-bottom: none; }
.pay-info { flex: 1; display: flex; flex-direction: column; }
</style>
