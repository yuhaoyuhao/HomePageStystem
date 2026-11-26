<template>
  <div class="room-detail-page">
    <LoadState :error="error" :loading="loading" shape="stats" :empty="!detail.room" error-description="房间详情加载失败，请检查网络后重试" empty-description="暂无房间详情" @retry="load" />
    <template v-if="!loading && !error && detail.room">
        <!-- 返回：从哪来回哪去（房态看板、账单、院落与房间都会进来），直接打开的链接回到这间房所在的院落 -->
        <div class="detail-back"><UButton color="neutral" variant="ghost" icon="i-lucide-arrow-left" @click="goBack">返回</UButton></div>
        <PageHeader :title="detail.room.room_no" :description="detail.room.courtyard_name || '房间详情'">
          <template #actions>
            <div class="actions">
              <UButton v-if="canSignLease" color="primary" icon="i-lucide-file-plus-2" @click="goSignLease">新签合同</UButton>
              <!-- 没合同就不摆「打开合同」，没欠款就不摆「收款」：灰着的按钮不说为什么，只让人疑惑 -->
              <UButton v-if="detail.room.current_lease" color="neutral" variant="outline" icon="i-lucide-file-text" @click="goCurrentLease">打开合同</UButton>
              <UButton v-if="paymentCandidates.length" :color="canSignLease ? 'neutral' : 'primary'" :variant="canSignLease ? 'outline' : 'solid'" icon="i-lucide-circle-dollar-sign" data-test="collect" @click="collect">{{ paymentCandidates.length > 1 ? `收款（${paymentCandidates.length} 笔）` : '收款' }}</UButton>
            </div>
          </template>
        </PageHeader>

        <!-- 房间摘要：状态与备注一行，定价四项一条数据条。
             设施不进数据条——它是一串文字不是一个数，右侧「房间信息」里已经有完整的一行 -->
        <section class="room-summary">
          <div class="room-summary-head">
            <div class="room-summary-title"><RoomCode :code="detail.room.room_no" /><StatusBadge :map="ROOM_STATUS" :status="detail.room.status" /></div>
            <span class="room-summary-note text-muted" :title="detail.room.remark || '暂无房间备注'">{{ detail.room.remark || '暂无房间备注' }}</span>
          </div>
          <div class="stat-strip room-stats">
            <div class="stat"><AmountValue :value="detail.room.rent_price" strong /><span class="stat-label">月租</span></div>
            <div class="stat"><strong class="stat-value num">{{ detail.room.area ? `${detail.room.area} m²` : '—' }}</strong><span class="stat-label">面积</span></div>
            <div class="stat"><strong class="stat-value">按人计</strong><span class="stat-label">水费 · 每月</span></div>
            <div class="stat"><AmountValue :value="detail.room.effective_electric_price ?? detail.room.electric_price" strong /><span class="stat-label">电价 · 每度</span></div>
          </div>
        </section>

        <div class="detail-grid room-content-grid">
          <div class="room-records-column">
            <section class="page-card records-panel">
              <SectionTabs v-model="tab" :items="tabs" label="房间记录" />

              <div v-if="tab === 'leases'" class="record-section">
                <div class="panel-header"><h2>租约历史</h2><span class="text-muted">共 {{ detail.leases.length }} 份</span></div>
                <DataTable :rows="detail.leases" :columns="leaseColumns" empty-label="暂无租约记录">
                  <template #lease_no="{ row }"><span class="num fw-600">{{ row.lease_no }}</span></template>
                  <template #tenant_name="{ row }">{{ row.tenant_name || '—' }}</template>
                  <template #period="{ row }"><span class="num lease-period">{{ row.start_date }} 至 {{ row.end_date }}</span></template>
                  <template #rent_price="{ row }"><AmountValue :value="row.rent_price" /></template>
                  <template #deposit="{ row }"><span class="deposit-cell"><AmountValue :value="row.deposit" /><small v-if="row.electric_deposit !== null && row.electric_deposit !== undefined" class="text-muted num">电费 {{ money(row.electric_deposit) }}</small></span></template>
                  <template #status="{ row }"><StatusBadge :map="LEASE_STATUS" :status="row.status" /></template>
                  <template #actions="{ row }"><UButton color="neutral" variant="outline" @click="router.push(`/leases/${row.id}`)">查看</UButton></template>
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
                  <template #actions="{ row }"><UButton v-if="isPayableBill(row)" color="primary" variant="solid" size="sm" @click="openPayment(row)">收款</UButton></template>
                </DataTable>
              </div>

              <div v-else-if="tab === 'repairs'" class="record-section">
                <div class="panel-header"><div><h2>报修记录</h2><p class="text-muted">仅显示最近 20 条报修记录 · 共 {{ detail.repairs_total ?? detail.repairs?.length ?? 0 }} 条</p></div><div class="actions"><UButton color="neutral" variant="outline" @click="router.push({ path: '/repairs', query: { room_id: detail.room.id, room_no: detail.room.room_no } })">查看全部报修</UButton><UButton color="neutral" variant="outline" icon="i-lucide-plus" @click="router.push({ path: '/repairs', query: { room_id: detail.room.id, room_no: detail.room.room_no, create: '1' } })">登记报修</UButton></div></div>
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
            <section class="page-card context-panel" v-if="detail.room.current_lease">
              <div class="panel-header"><h2>{{ currentLeaseHeading }}</h2><UButton color="neutral" variant="outline" icon="i-lucide-file-text" @click="goCurrentLease">打开合同</UButton></div>
              <div class="tenant-summary"><span class="tenant-avatar"><UIcon name="i-lucide-user-round" /></span><div><strong>{{ detail.room.current_lease.tenant_name || '未命名租客' }}</strong><StatusBadge :map="LEASE_STATUS" :status="detail.room.current_lease.status" /></div></div>
              <p v-if="currentLeasePending" class="lease-not-yet-live" data-test="lease-not-yet-live">合同待生效，租客尚未入住</p>
              <dl class="detail-list compact">
                <div class="detail-row"><dt>电话</dt><dd>{{ detail.room.current_lease.tenant_phone || '—' }}</dd></div>
                <div class="detail-row"><dt>合同期限</dt><dd class="num">{{ detail.room.current_lease.start_date }} 至 {{ detail.room.current_lease.end_date }}</dd></div>
              </dl>
            </section>
            <section v-if="accountSummary" class="page-card context-panel account-summary" data-test="account-summary">
              <div class="panel-header">
                <div>
                  <h2>本户明白账</h2>
                  <p class="text-muted">{{ accountSummary.period }} · {{ currentLeasePending ? '预订租客，尚未入住' : '当前租客' }}</p>
                </div>
                <span v-if="!accountSummary.period_has_bill" class="account-status">本月未出账</span>
              </div>
              <p v-if="!accountSummary.period_has_bill" class="account-note">本月账单还没生成，生成后这里会显示应交和已交。</p>
              <div class="account-lines">
                <div class="account-line"><span>本月应交</span><AmountValue :value="accountSummary.period_due" strong /></div>
                <div class="account-line"><span>本月已交</span><AmountValue :value="accountSummary.period_received" tone="ok" /></div>
                <div class="account-line account-line-total"><span>本月还差</span><AmountValue :value="accountSummary.period_remaining" tone="bad" strong /></div>
                <div class="account-line"><span>各账期合计未交</span><AmountValue :value="accountSummary.remaining_total" tone="bad" /></div>
              </div>
              <div v-if="accountSummary.predecessor_arrears?.length" class="account-predecessors" data-test="predecessor-arrears">
                <p>续约前还有未交</p>
                <div v-for="item in accountSummary.predecessor_arrears" :key="item.lease_id" class="predecessor-line">
                  <span><span class="num">{{ item.lease_no }}</span><small>续约前合同</small></span>
                  <AmountValue :value="item.remaining" tone="bad" />
                  <UButton color="neutral" variant="outline" size="sm" @click="goAccountBills('unpaid', item.lease_id)">去收这笔</UButton>
                </div>
              </div>
              <div class="account-deposit">
                <div class="account-line"><span>实收押金</span><AmountValue :value="accountSummary.deposit_received" tone="ok" strong /></div>
                <small class="text-muted">房屋 {{ money(accountSummary.house_deposit_received) }} + 电费 {{ money(accountSummary.electric_deposit_received) }}，押金单独记账，不计经营收入</small>
              </div>
              <div class="account-actions">
                <UButton color="neutral" variant="outline" @click="goAccountBills()">查看费用明细</UButton>
                <!-- 能就地收就就地收；最近 30 张以外还有没收齐的（老欠款），才去账单管理 -->
                <UButton v-if="currentRemainingTotal > 0" color="primary" @click="paymentCandidates.length ? collect() : goAccountBills('unpaid')">收款</UButton>
              </div>
            </section>
            <section class="page-card context-panel">
              <div class="panel-header"><h2>房间信息</h2></div>
              <dl class="detail-list compact">
                <div class="detail-row"><dt>所属院落</dt><dd>{{ detail.room.courtyard_name || '—' }}</dd></div>
                <div class="detail-row"><dt>房间号</dt><dd class="num">{{ detail.room.room_no }}</dd></div>
                <div class="detail-row"><dt>设施</dt><dd>{{ detail.room.facilities?.length ? detail.room.facilities.join('、') : '—' }}</dd></div>
                <div class="detail-row"><dt>备注</dt><dd>{{ detail.room.remark || '—' }}</dd></div>
              </dl>
            </section>
          </aside>
        </div>
        <DialogPanel v-model="paymentChooserVisible" title="收哪一笔" description="这间房有几笔没收齐，最早该交的排在最前面；收完一笔，收据上可以接着收下一笔" width="560px">
          <div class="payment-choices">
            <button v-for="bill in paymentCandidates" :key="bill.id" type="button" class="payment-choice" @click="openPayment(bill)">
              <span><strong class="num">{{ bill.bill_no }}</strong><small>{{ bill.period || '—' }} · {{ bill.type_label || billTypeLabelOf(bill) }}</small></span>
              <AmountValue :value="billRemaining(bill)" tone="bad" strong />
            </button>
          </div>
          <template #footer><UButton color="neutral" variant="outline" @click="paymentChooserVisible = false">取消</UButton></template>
        </DialogPanel>
        <PaymentDrawer v-model="payVisible" :bill-id="payTarget" :next-bill-id="nextPayTarget" @success="load({ silent: true })" @next="(id) => openPayment({ id })" @reopen="(id) => openPayment({ id })" />
      </template>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getRoomDetail } from '../api'
import { BILL_STATUS, billOverpaid, billRemaining, billTypeLabelOf, LEASE_STATUS, money, overpaidNote, REPAIR_BEARER, REPAIR_CATEGORY, REPAIR_STATUS, ROOM_STATUS } from '../utils/format'
import PageHeader from '../components/ui/PageHeader.vue'
import LoadState from '../components/ui/LoadState.vue'
import DataTable from '../components/ui/DataTable.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import DialogPanel from '../components/ui/DialogPanel.vue'
import StatusBadge from '../components/ui/StatusBadge.vue'
import SectionTabs from '../components/ui/SectionTabs.vue'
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
  // 租期要给最小宽度：不给时这一列被两边挤到只剩一个字宽，日期会逐字竖排
  { key: 'period', label: '租期', width: '200px' },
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
const accountSummary = computed(() => detail.value.room?.current_lease?.account_summary || null)
const currentLeasePending = computed(() => detail.value.room?.current_lease?.status === 'pending')
const currentLeaseHeading = computed(() => currentLeasePending.value ? '预订租客' : '当前租客')
const currentRemainingTotal = computed(() => Number(accountSummary.value?.current_remaining_total ?? accountSummary.value?.remaining_total ?? 0))
const isPayableBill = (bill) => !bill?.is_refund && !['paid', 'voided'].includes(bill?.status) && Number(bill?.amount_due) > Number(bill?.amount_received)
// 待收按分计算，见 utils/format.billRemaining
const unpaidBills = computed(() => (detail.value.bills || []).filter(isPayableBill))
// 全部待收单都是候选，最早应缴的排前面：以前只要有当月单就只给当月单，更早的逾期被「登记收款」直接跳过（C-24）
const paymentCandidates = computed(() => [...unpaidBills.value].sort((a, b) => String(a.due_date || '').localeCompare(String(b.due_date || ''))))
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
// silent：收款成功后的刷新不切骨架屏。骨架屏会卸掉整页（连同收款弹窗与它随后弹出的电子收据），
// 收据链接生成了却永远弹不出来，滚动位置也丢了（C-04）
const load = async ({ silent = false } = {}) => {
  const version = ++loadVersion
  const id = route.params.id
  if (!silent) loading.value = true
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
// 收款：只有一笔就直接打开，几笔就先选
const collect = () => {
  if (paymentCandidates.value.length === 1) openPayment(paymentCandidates.value[0])
  else if (paymentCandidates.value.length > 1) paymentChooserVisible.value = true
}
// 收据上的「下一笔待收」：按最早该交的顺序往下
// 沿着打开收款那一刻记下的顺序走：收完一张页面会刷新，收清的单从候选里掉出去，拿实时列表就找不到下一张了
const payQueue = ref([])
const nextPayTarget = computed(() => {
  const at = payQueue.value.indexOf(payTarget.value)
  return at >= 0 ? payQueue.value[at + 1] ?? null : null
})
const goBack = () => {
  if (window.history.state?.back) return router.back()
  const courtyardId = detail.value.room?.courtyard_id
  router.push(courtyardId ? { path: '/rooms', query: { courtyard_id: String(courtyardId) } } : '/rooms')
}
const goSignLease = () => { if (detail.value.room?.id) router.push({ path: '/leases/create', query: { room_id: String(detail.value.room.id) } }) }
const goCurrentLease = () => { if (detail.value.room?.current_lease?.id) router.push(`/leases/${detail.value.room.current_lease.id}`) }
const goBills = () => router.push({ path: '/bills', query: { room_id: String(detail.value.room?.id || ''), status: 'unpaid' } })
const goAccountBills = (status = '', leaseId = detail.value.room?.current_lease?.id) => {
  if (!leaseId) return
  router.push({ path: '/bills', query: { lease_id: String(leaseId), status } })
}
const openPayment = (bill) => {
  if (!bill?.id) return
  paymentChooserVisible.value = false
  if (!payQueue.value.includes(bill.id)) payQueue.value = paymentCandidates.value.map((item) => item.id)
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
.room-summary { margin-top: var(--sp-2); }
.detail-back { margin-bottom: var(--sp-1); }
.room-summary-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--sp-2); margin-bottom: var(--sp-15); }
.room-summary-title { display: flex; align-items: center; gap: var(--sp-1); }
.room-summary-note { min-width: 0; max-width: min(45ch, 100%); overflow-wrap: anywhere; text-align: end; }
/* 数据条外观跟全局；下面紧接内容网格，自己不再留底边距 */
.room-stats { margin-bottom: var(--sp-0); }
.room-content-grid { align-items: start; margin-top: var(--sp-2); }
.room-records-column, .room-content-grid .records-panel { min-width: 0; }
.records-panel { min-width: 0; padding-top: var(--sp-0); }
.record-section { padding-top: var(--sp-2); }
.record-section .panel-header { align-items: flex-start; flex-wrap: wrap; margin-bottom: var(--sp-15); }
.record-section .panel-header > :first-child { min-width: 0; }
.panel-header { align-items: baseline; }
.room-side-column { display: grid; gap: var(--sp-2); }
/* .context-panel 是布局类，卡片外观交给全局 .page-card（原来在这里抄了一份，改令牌时不会跟着变） */
.context-panel { min-width: 0; }
.context-panel .panel-header { margin-bottom: var(--sp-2); }
.tenant-summary { display: flex; align-items: center; gap: var(--sp-1); border-top: 1px solid var(--line-soft); border-bottom: 1px solid var(--line-soft); padding: var(--sp-15) 0; }
.tenant-summary > div { display: flex; min-width: 0; align-items: center; gap: var(--sp-1); flex-wrap: wrap; }
.tenant-summary strong { min-width: 0; color: var(--text-title); font-size: var(--fs-md); overflow-wrap: anywhere; }
.tenant-avatar { display: inline-flex; width: 42px; height: 42px; align-items: center; justify-content: center; border-radius: 50%; background: var(--primary-light); color: var(--primary-ink); }
.detail-list.compact { --detail-label-width: 76px; }
.account-summary { display: grid; gap: var(--sp-15); }
.lease-not-yet-live { margin: 0; padding: var(--sp-1) var(--sp-15); border: 1px solid var(--info-border); border-radius: var(--radius-control); background: var(--info-soft); color: var(--info); font-size: var(--fs-sm); }
.account-summary .panel-header { margin-bottom: 0; }
.account-summary .panel-header p { margin: var(--sp-05) 0 0; }
.account-status { display: inline-flex; align-items: center; min-height: 2rem; padding: 0 var(--sp-1); border-radius: 999px; background: var(--warning-soft); color: var(--warning); font-size: var(--fs-xs); white-space: nowrap; }
.account-note { margin: 0; padding: var(--sp-1) var(--sp-15); border: 1px solid var(--warning-border); border-radius: var(--radius-control); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-sm); line-height: 1.5; }
.account-lines { display: grid; gap: 0; border-top: 1px solid var(--line-soft); }
.account-line { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); min-width: 0; padding: var(--sp-1) 0; border-bottom: 1px solid var(--line-soft); }
.account-line > span { color: var(--text-muted); }
.account-line-total > span { color: var(--text-title); font-weight: 600; }
.account-predecessors { display: grid; gap: var(--sp-05); padding: var(--sp-1) var(--sp-15); border: 1px solid var(--warning-border); border-radius: var(--radius-control); background: var(--warning-soft); }
.account-predecessors > p { margin: 0; color: var(--warning); font-size: var(--fs-sm); }
.predecessor-line { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center; gap: var(--sp-1); padding-top: var(--sp-05); border-top: 1px solid var(--warning-border); }
.predecessor-line > span { display: grid; min-width: 0; gap: var(--sp-05); }
.predecessor-line small { color: var(--text-muted); font-size: var(--fs-xs); }
.account-deposit { display: grid; gap: var(--sp-05); padding: var(--sp-1) var(--sp-15); border-radius: var(--radius-control); background: var(--success-soft); }
.account-deposit .account-line { padding: 0; border-bottom: 0; }
.account-actions { display: flex; flex-wrap: wrap; gap: var(--sp-1); }
.meter-kind { display: inline-flex; align-items: center; border-radius: 999px; background: var(--primary-light); padding: var(--sp-05) var(--sp-1); color: var(--primary-ink); font-size: var(--fs-xs); }
.meter-kind.electric { background: var(--warning-soft); color: var(--warning); }
.payment-choices { display: grid; gap: var(--sp-1); }
.payment-choice { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); width: 100%; border: 1px solid var(--line); border-radius: var(--radius-control); background: var(--card); padding: var(--sp-15) var(--sp-2); color: var(--text-body); text-align: left; }
.payment-choice:hover, .payment-choice:focus-visible { border-color: var(--primary-ink); background: var(--primary-light); }
.payment-choice > span { display: grid; gap: var(--sp-05); }
.payment-choice small { color: var(--text-muted); font-size: var(--fs-xs); }

@media (max-width: 900px) {
  .room-content-grid { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 600px) {
  .room-summary-head { align-items: flex-start; flex-direction: column; }
  .room-summary-note { max-width: none; text-align: start; }
  .predecessor-line { grid-template-columns: minmax(0, 1fr) auto; }
  .predecessor-line > :last-child { grid-column: 2; }
}
/* 日期区间不折行：折开会读成两个日期 */
.lease-period { white-space: nowrap; }
.deposit-cell { display: inline-flex; flex-direction: column; align-items: flex-end; gap: var(--sp-05); }
.deposit-cell small { font-size: var(--fs-xs); }
.overpaid-note { color: var(--text-muted); font-size: var(--fs-2xs); line-height: 1.4; white-space: normal; text-align: right; }
</style>
