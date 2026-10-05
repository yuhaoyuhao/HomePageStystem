<template>
  <div class="room-detail-page">
    <LoadState :error="error" :loading="loading" :empty="!detail.room" error-description="房间详情加载失败，请检查网络后重试" empty-description="暂无房间详情" @retry="load" />
    <template v-if="!loading && !error && detail.room">
        <div class="detail-back"><UButton color="neutral" variant="ghost" icon="i-lucide-arrow-left" @click="router.push('/rooms')">返回房间列表</UButton></div>
        <PageHeader :title="detail.room.room_no" :description="detail.room.courtyard_name || '房间详情'">
          <template #actions>
            <div class="actions">
              <UButton v-if="canSignLease" color="primary" icon="i-lucide-file-plus-2" @click="goSignLease">新签合同</UButton>
              <UButton color="neutral" variant="outline" icon="i-lucide-file-text" :disabled="!detail.room.current_lease" @click="goCurrentLease">查看合同</UButton>
              <UButton v-if="paymentCandidates.length === 1" color="primary" icon="i-lucide-circle-dollar-sign" @click="openPayment(paymentCandidates[0])">登记收款</UButton>
              <UButton v-else color="neutral" variant="outline" icon="i-lucide-list-checks" @click="paymentCandidates.length > 1 ? paymentChooserVisible = true : goBills()">{{ paymentCandidates.length > 1 ? '选择待收账单' : '查看待收账单' }}</UButton>
            </div>
          </template>
        </PageHeader>

        <section class="page-card room-summary-card">
          <div class="room-summary-head">
            <div class="room-summary-title"><RoomCode :code="detail.room.room_no" /><StatusBadge :map="ROOM_STATUS" :status="detail.room.status" /></div>
            <span class="room-summary-note text-muted" :title="detail.room.remark || '暂无房间备注'">{{ detail.room.remark || '暂无房间备注' }}</span>
          </div>
          <div class="kpi-strip room-kpis">
            <div class="kpi-item"><UIcon name="i-lucide-wallet" /><span>月租</span><AmountValue :value="detail.room.rent_price" strong /></div>
            <div class="kpi-item"><UIcon name="i-lucide-maximize-2" /><span>面积</span><strong class="num">{{ detail.room.area ? `${detail.room.area} m²` : '—' }}</strong></div>
            <div class="kpi-item"><UIcon name="i-lucide-droplets" /><span>水费</span><strong>按人计</strong><small>每月</small></div>
            <div class="kpi-item"><UIcon name="i-lucide-zap" /><span>电价</span><AmountValue :value="detail.room.effective_electric_price ?? detail.room.electric_price" /><small>/ 度</small></div>
            <div class="kpi-item facilities-kpi"><UIcon name="i-lucide-sofa" /><span>设施</span><strong :title="detail.room.facilities?.length ? detail.room.facilities.join(' / ') : '—'">{{ detail.room.facilities?.length ? detail.room.facilities.join(' / ') : '—' }}</strong></div>
          </div>
        </section>

        <div class="detail-grid room-content-grid">
          <div class="room-records-column">
            <section class="page-card records-panel">
              <nav class="detail-tabs" aria-label="房间记录" role="group">
                <button v-for="item in tabs" :key="item.value" type="button" :aria-pressed="tab === item.value" :class="{ active: tab === item.value }" @click="tab = item.value">
                  <UIcon :name="item.icon" />{{ item.label }}
                </button>
              </nav>

              <div v-if="tab === 'leases'" class="record-section">
                <div class="panel-header"><h2>租约历史</h2><span class="text-muted">共 {{ detail.leases.length }} 份</span></div>
                <DataTable :rows="detail.leases" :columns="leaseColumns" empty-label="暂无租约记录">
                  <template #lease_no="{ row }"><span class="num fw-600">{{ row.lease_no }}</span></template>
                  <template #tenant_name="{ row }">{{ row.tenant_name || '—' }}</template>
                  <template #period="{ row }"><span class="num">{{ row.start_date }} 至 {{ row.end_date }}</span></template>
                  <template #rent_price="{ row }"><AmountValue :value="row.rent_price" /></template>
                  <template #deposit="{ row }"><span class="deposit-cell"><AmountValue :value="row.deposit" /><small v-if="row.electric_deposit !== null && row.electric_deposit !== undefined" class="text-muted num">电费 {{ money(row.electric_deposit) }}</small></span></template>
                  <template #status="{ row }"><StatusBadge :map="LEASE_STATUS" :status="row.status" /></template>
                  <template #actions="{ row }"><UButton color="primary" variant="outline" @click="router.push(`/leases/${row.id}`)">查看</UButton></template>
                </DataTable>
              </div>

              <div v-else-if="tab === 'bills'" class="record-section">
                <div class="panel-header"><div><h2>账单记录</h2><p class="text-muted">仅显示最近 {{ BILL_LIMIT }} 条账单</p></div><UButton color="neutral" variant="outline" @click="goBills">查看待收账单</UButton></div>
                <DataTable :rows="detail.bills" :columns="billColumns" empty-label="暂无账单记录">
                  <template #bill_no="{ row }"><span class="num fw-600">{{ row.bill_no }}</span></template>
                  <template #type="{ row }">{{ row.type_label || billTypeLabelOf(row) }}</template>
                  <template #water="{ row }"><AmountValue :value="row.detail?.water" /></template>
                  <template #electric="{ row }"><AmountValue :value="row.detail?.electric" /></template>
                  <template #period="{ row }"><span class="num">{{ row.period }}</span></template>
                  <template #amount_due="{ row }"><AmountValue :value="row.amount_due" strong /></template>
                  <template #amount_received="{ row }">
                  <div class="received-cell">
                    <AmountValue :value="row.amount_received" tone="ok" />
                    <small v-if="billOverpaid(row) > 0" class="overpaid-note" data-test="overpaid-note">{{ overpaidNote(billOverpaid(row)) }}</small>
                  </div>
                </template>
                  <template #status="{ row }"><StatusBadge :map="BILL_STATUS" :status="row.effective_status || row.status" :label="row.effective_status_label || row.status_label" :strong="(row.effective_status || row.status) === 'overdue'" /></template>
                  <template #due_date="{ row }"><span class="num">{{ row.due_date || '—' }}</span></template>
                  <template #actions="{ row }"><UButton v-if="isPayableBill(row)" color="primary" variant="ghost" size="sm" @click="openPayment(row)">收款</UButton></template>
                </DataTable>
              </div>

              <div v-else-if="tab === 'repairs'" class="record-section">
                <div class="panel-header"><div><h2>报修记录</h2><p class="text-muted">仅显示最近 20 条报修记录 · 共 {{ detail.repairs_total ?? detail.repairs?.length ?? 0 }} 条</p></div><UButton color="neutral" variant="outline" @click="router.push({ path: '/repairs', query: { room_id: detail.room.id } })">查看全部报修</UButton></div>
                <DataTable :rows="detail.repairs || []" :columns="repairColumns" empty-label="暂无报修记录">
                  <template #order_no="{ row }"><span class="num fw-600">{{ row.order_no }}</span></template>
                  <template #title="{ row }">{{ row.title || '—' }}</template>
                  <template #category="{ row }">{{ REPAIR_CATEGORY[row.category] || row.category || '—' }}</template>
                  <template #status="{ row }"><StatusBadge :map="REPAIR_STATUS" :status="row.status" /></template>
                  <template #cost="{ row }"><AmountValue :value="row.cost" /></template>
                  <template #cost_bearer="{ row }">{{ REPAIR_BEARER[row.cost_bearer] || row.cost_bearer || '—' }}</template>
                  <template #handler_name="{ row }">{{ row.handler_name || '—' }}</template>
                  <template #created_at="{ row }"><span class="num">{{ row.created_at || '—' }}</span></template>
                </DataTable>
              </div>

              <div v-else class="record-section">
                <div class="panel-header"><div><h2>抄表记录</h2><p class="text-muted">仅显示最近 {{ READING_LIMIT }} 条抄表记录</p></div><UButton color="neutral" variant="outline" @click="router.push({ path: '/meters', query: { room_id: detail.room.id, courtyard_id: detail.room.courtyard_id } })">去抄表录入</UButton></div>
                <DataTable :rows="detail.readings" :columns="readingColumns" empty-label="暂无抄表记录">
                  <template #billing_month="{ row }"><span class="num">{{ row.billing_month }}</span></template>
                  <template #meter_type="{ row }"><span class="meter-kind" :class="row.meter_type">{{ row.meter_type === 'water' ? '水表' : '电表' }}</span></template>
                  <template #previous_reading="{ row }"><span class="num">{{ row.previous_reading ?? '—' }}</span></template>
                  <template #reading="{ row }"><span class="num fw-600">{{ row.reading }}</span></template>
                  <template #usage_amount="{ row }"><span class="num">{{ row.usage_amount ?? '首次' }}</span></template>
                  <template #amount="{ row }"><AmountValue :value="row.amount" /></template>
                  <template #reading_date="{ row }"><span class="num">{{ row.reading_date }}</span></template>
                </DataTable>
              </div>
            </section>
          </div>

          <aside class="room-side-column">
            <section class="context-panel" v-if="detail.room.current_lease">
              <div class="panel-header"><h2>当前租客</h2><UButton color="neutral" variant="outline" icon="i-lucide-pencil" @click="goCurrentLease">编辑</UButton></div>
              <div class="tenant-summary"><span class="tenant-avatar"><UIcon name="i-lucide-user-round" /></span><div><strong>{{ detail.room.current_lease.tenant_name || '未命名租客' }}</strong><StatusBadge :map="LEASE_STATUS" :status="detail.room.current_lease.status" /></div></div>
              <dl class="detail-list">
                <div class="detail-row"><dt>电话</dt><dd>{{ detail.room.current_lease.tenant_phone || '—' }}</dd></div>
                <div class="detail-row"><dt>合同期限</dt><dd class="num">{{ detail.room.current_lease.start_date }} 至 {{ detail.room.current_lease.end_date }}</dd></div>
              </dl>
            </section>
            <section class="context-panel">
              <div class="panel-header"><h2>房间信息</h2><UButton color="primary" variant="ghost" icon="i-lucide-house" @click="router.push('/rooms')">返回房源</UButton></div>
              <dl class="detail-list">
                <div class="detail-row"><dt>所属院落</dt><dd>{{ detail.room.courtyard_name || '—' }}</dd></div>
                <div class="detail-row"><dt>房间号</dt><dd class="num">{{ detail.room.room_no }}</dd></div>
                <div class="detail-row"><dt>设施</dt><dd>{{ detail.room.facilities?.length ? detail.room.facilities.join('、') : '—' }}</dd></div>
                <div class="detail-row"><dt>备注</dt><dd>{{ detail.room.remark || '—' }}</dd></div>
              </dl>
            </section>
          </aside>
        </div>
        <DialogPanel v-model="paymentChooserVisible" title="选择待收账单" description="当前房间有多笔未结清账单，请选择要登记的账单" width="560px">
          <div class="payment-choices">
            <button v-for="bill in paymentCandidates" :key="bill.id" type="button" class="payment-choice" @click="openPayment(bill)">
              <span><strong class="num">{{ bill.bill_no }}</strong><small>{{ bill.period || '—' }} · {{ bill.type_label || billTypeLabelOf(bill) }}</small></span>
              <AmountValue :value="billRemaining(bill)" tone="bad" strong />
            </button>
          </div>
          <template #footer><UButton color="neutral" variant="outline" @click="paymentChooserVisible = false">取消</UButton></template>
        </DialogPanel>
        <PaymentDrawer v-model="payVisible" :bill-id="payTarget" @success="load" />
      </template>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getRoomDetail } from '../api'
import { BILL_STATUS, billOverpaid, billRemaining, billTypeLabelOf, LEASE_STATUS, money, overpaidNote, periodStr, REPAIR_BEARER, REPAIR_CATEGORY, REPAIR_STATUS, ROOM_STATUS } from '../utils/format'
import PageHeader from '../components/ui/PageHeader.vue'
import LoadState from '../components/ui/LoadState.vue'
import DataTable from '../components/ui/DataTable.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import DialogPanel from '../components/ui/DialogPanel.vue'
import StatusBadge from '../components/ui/StatusBadge.vue'
import RoomCode from '../components/ui/RoomCode.vue'
import PaymentDrawer from '../components/PaymentDrawer.vue'

const route = useRoute()
const router = useRouter()
const BILL_LIMIT = 30
const READING_LIMIT = 24
const detail = ref({})
const tab = ref('leases')
const loading = ref(true)
const error = ref(null)
const tabs = [
  { label: '租约记录', value: 'leases', icon: 'i-lucide-clipboard-list' },
  { label: '账单记录', value: 'bills', icon: 'i-lucide-wallet-cards' },
  { label: '报修记录', value: 'repairs', icon: 'i-lucide-wrench' },
  { label: '抄表记录', value: 'readings', icon: 'i-lucide-droplets' },
]
const leaseColumns = [
  { key: 'lease_no', label: '合同编号', width: '156px' },
  { key: 'tenant_name', label: '租客', width: '96px' },
  { key: 'period', label: '租期' },
  { key: 'rent_price', label: '月租', align: 'right', width: '110px' },
  { key: 'deposit', label: '押金（房屋 / 电费）', align: 'right', width: '140px' },
  { key: 'status', label: '状态', width: '112px' },
  { key: 'actions', label: '操作', align: 'right', width: '88px' },
]
const billColumns = [
  { key: 'bill_no', label: '账单编号', width: '156px' },
  { key: 'type', label: '类型', width: '116px' },
  { key: 'water', label: '水费', align: 'right', width: '92px' },
  { key: 'electric', label: '电费', align: 'right', width: '92px' },
  { key: 'period', label: '账期', width: '94px' },
  { key: 'amount_due', label: '应收', align: 'right', width: '110px' },
  { key: 'amount_received', label: '已收', align: 'right', width: '110px' },
  { key: 'status', label: '状态', width: '116px' },
  { key: 'due_date', label: '应缴日', width: '112px' },
  { key: 'actions', label: '操作', align: 'right', width: '88px' },
]
const repairColumns = [
  { key: 'order_no', label: '工单号', width: '142px' },
  { key: 'title', label: '问题' },
  { key: 'category', label: '类别', width: '96px' },
  { key: 'status', label: '状态', width: '112px' },
  { key: 'cost', label: '费用', align: 'right', width: '100px' },
  { key: 'cost_bearer', label: '承担方', width: '100px' },
  { key: 'handler_name', label: '处理人', width: '100px' },
  { key: 'created_at', label: '登记时间', width: '160px' },
]

const payVisible = ref(false)
const payTarget = ref(null)
const paymentChooserVisible = ref(false)
const isPayableBill = (bill) => !bill?.is_refund && !['paid', 'voided'].includes(bill?.status) && Number(bill?.amount_due) > Number(bill?.amount_received)
// 待收按分计算，见 utils/format.billRemaining
const unpaidBills = computed(() => (detail.value.bills || []).filter(isPayableBill))
const paymentCandidates = computed(() => {
  const current = unpaidBills.value.filter((bill) => bill.period === periodStr())
  return current.length ? current : unpaidBills.value
})
const readingColumns = [
  { key: 'billing_month', label: '账期', width: '96px' },
  { key: 'meter_type', label: '表类型', width: '96px' },
  { key: 'previous_reading', label: '上次读数', align: 'right', width: '112px' },
  { key: 'reading', label: '本次读数', align: 'right', width: '112px' },
  { key: 'usage_amount', label: '用量', align: 'right', width: '96px' },
  { key: 'amount', label: '金额', align: 'right', width: '108px' },
  { key: 'reading_date', label: '抄表日期', width: '116px' },
]

let loadVersion = 0
const load = async () => {
  const version = ++loadVersion
  const id = route.params.id
  loading.value = true
  error.value = null
  try {
    const data = await getRoomDetail(id)
    if (version === loadVersion) detail.value = data
  } catch (loadError) {
    if (version === loadVersion) error.value = loadError
  } finally {
    if (version === loadVersion) loading.value = false
  }
}
// 可否签约以后端 occupancy.is_rentable 为准（空置或已预订——已预订的房可签不重叠时段）；
// 旧版后端没有该字段时退回只认空置
const canSignLease = computed(() => {
  const rentable = detail.value.rentable ?? detail.value.room?.rentable
  return typeof rentable === 'boolean' ? rentable : detail.value.room?.status === 'vacant'
})
const goSignLease = () => { if (detail.value.room?.id) router.push({ path: '/leases/create', query: { room_id: String(detail.value.room.id) } }) }
const goCurrentLease = () => { if (detail.value.room?.current_lease?.id) router.push(`/leases/${detail.value.room.current_lease.id}`) }
const goBills = () => router.push({ path: '/bills', query: { room_id: String(detail.value.room?.id || ''), status: 'unpaid' } })
const openPayment = (bill) => {
  if (!bill?.id) return
  paymentChooserVisible.value = false
  payTarget.value = bill.id
  payVisible.value = true
}

watch(() => route.params.id, () => {
  detail.value = {}
  tab.value = 'leases'
  payVisible.value = false
  paymentChooserVisible.value = false
  payTarget.value = null
  load()
}, { immediate: true })
onBeforeUnmount(() => { ++loadVersion })
</script>

<style scoped>
.room-summary-card { margin-top: var(--sp-2); }
.detail-back { margin-bottom: var(--sp-1); }
.room-summary-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--sp-2); margin-bottom: var(--sp-2); }
.room-summary-title { display: flex; align-items: center; gap: var(--sp-1); }
.room-summary-note { min-width: 0; max-width: min(45ch, 100%); overflow-wrap: anywhere; text-align: end; }
.room-kpis { grid-template-columns: repeat(5, minmax(0, 1fr)); margin-top: 0; }
.room-kpis .kpi-item { position: relative; min-width: 0; border-right: 1px solid var(--line-soft); }
.room-kpis .kpi-item:last-child { border-right: 0; }
.room-kpis .kpi-item > svg, .room-kpis .kpi-item > :deep(.iconify) { color: var(--primary); }
.kpi-item { display: flex; align-items: baseline; gap: var(--sp-05); }
.kpi-item > span { color: var(--text-muted); font-size: var(--fs-sm); }
.kpi-item > strong, .kpi-item > :deep(.amount-value) { color: var(--text-title); font-size: var(--fs-md); }
.kpi-item small { color: var(--text-muted); font-size: var(--fs-xs); }
.facilities-kpi { flex: 1.5; }
.facilities-kpi strong { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.room-content-grid { align-items: start; margin-top: var(--sp-2); }
.room-records-column, .room-content-grid .records-panel { min-width: 0; }
.records-panel { min-width: 0; padding-top: var(--sp-0); }
.detail-tabs { display: flex; flex-wrap: wrap; gap: var(--sp-1) var(--sp-2); border-bottom: 1px solid var(--line-soft); }
.detail-tabs button { display: inline-flex; min-height: var(--control-height); align-items: center; gap: var(--sp-05); flex-shrink: 0; border: 0; border-bottom: 2px solid transparent; background: transparent; padding: var(--sp-2) var(--sp-05) var(--sp-15); color: var(--text-muted); font-size: var(--fs-md); cursor: pointer; }
.detail-tabs button:hover, .detail-tabs button.active { border-bottom-color: var(--primary); color: var(--primary); }
.record-section { padding-top: var(--sp-2); }
.record-section .panel-header { align-items: flex-start; flex-wrap: wrap; margin-bottom: var(--sp-15); }
.record-section .panel-header > :first-child { min-width: 0; }
.panel-header { display: flex; align-items: baseline; justify-content: space-between; gap: var(--sp-2); }
.panel-header h2 { margin: 0; color: var(--text-title); font-size: var(--fs-section, var(--fs-md)); text-wrap: balance; }
.panel-header p { margin: var(--sp-05) 0 0; font-size: var(--fs-sm); }
.room-side-column { display: grid; gap: var(--sp-2); }
.context-panel { border: 1px solid var(--line); border-radius: var(--radius); background: var(--card); box-shadow: var(--shadow-card); padding: var(--sp-2); }
.context-panel .panel-header { margin-bottom: var(--sp-2); }
.context-panel .panel-header h2 { font-size: var(--fs-section, var(--fs-md)); }
.tenant-summary { display: flex; align-items: center; gap: var(--sp-1); border-top: 1px solid var(--line-soft); border-bottom: 1px solid var(--line-soft); padding: var(--sp-15) 0; }
.tenant-summary > div { display: flex; min-width: 0; align-items: center; gap: var(--sp-1); flex-wrap: wrap; }
.tenant-summary strong { min-width: 0; color: var(--text-title); font-size: var(--fs-md); overflow-wrap: anywhere; }
.tenant-avatar { display: inline-flex; width: 42px; height: 42px; align-items: center; justify-content: center; border-radius: 50%; background: var(--primary-light); color: var(--primary); }
.detail-list { margin: 0; }
.detail-row { display: grid; grid-template-columns: 76px minmax(0, 1fr); gap: var(--sp-1); border-bottom: 1px solid var(--line-soft); padding: var(--sp-1) 0; }
.detail-row:last-child { border-bottom: 0; }
.detail-row dt { color: var(--text-muted); font-size: var(--fs-sm); }
.detail-row dd { min-width: 0; margin: 0; color: var(--text-body); font-size: var(--fs-sm); text-align: right; overflow-wrap: anywhere; }
.meter-kind { display: inline-flex; align-items: center; border-radius: 999px; background: var(--primary-light); padding: var(--sp-05) var(--sp-1); color: var(--primary); font-size: var(--fs-xs); }
.meter-kind.electric { background: var(--warning-soft, var(--fill)); color: var(--warning); }
.payment-choices { display: grid; gap: var(--sp-1); }
.payment-choice { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); width: 100%; border: 1px solid var(--line); border-radius: var(--radius-control); background: var(--card); padding: var(--sp-15) var(--sp-2); color: var(--text-body); text-align: left; }
.payment-choice:hover, .payment-choice:focus-visible { border-color: var(--primary); background: var(--primary-light); }
.payment-choice > span { display: grid; gap: var(--sp-05); }
.payment-choice small { color: var(--text-muted); font-size: var(--fs-xs); }

@media (max-width: 900px) {
  .room-kpis { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .room-kpis .kpi-item { border-right: 0; }
  .room-kpis .facilities-kpi { grid-column: 1 / -1; }
  .room-content-grid { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 600px) {
  .room-summary-head { align-items: flex-start; flex-direction: column; }
  .room-summary-note { max-width: none; text-align: start; }
}
.deposit-cell { display: inline-flex; flex-direction: column; align-items: flex-end; gap: var(--sp-05); }
.deposit-cell small { font-size: var(--fs-xs); }
.received-cell { display: flex; flex-direction: column; align-items: flex-end; gap: var(--sp-05); }
.overpaid-note { color: var(--text-muted); font-size: var(--fs-2xs); line-height: 1.4; white-space: normal; text-align: right; }
</style>
