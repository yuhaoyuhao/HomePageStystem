<template>
  <section class="lease-list page-stack">
    <PageHeader title="合同管理" description="跟踪租期、付款周期与到期处理">
      <template #actions>
        <UButton color="primary" icon="i-lucide-plus" @click="router.push('/leases/create')">新签合同</UButton>
      </template>
    </PageHeader>

    <FilterTabs v-model="query.status" :items="statusTabs" @update:model-value="reload" />

    <div class="filter-bar panel-card">
      <UFormField label="院落" name="courtyard_id">
        <USelect
          v-model="query.courtyard_id"
          :items="courtyardItems"
          value-key="value"
          placeholder="全部院落"
          @update:model-value="reload"
        />
      </UFormField>
      <UFormField label="房间 / 租客" name="keyword" class="filter-keyword">
        <UInput
          v-model="query.keyword"
          placeholder="搜索房间号、租客姓名或合同号"
          icon="i-lucide-search"
          @keyup.enter="reload"
        />
      </UFormField>
      <UFormField label="到期范围" name="expiring_within">
        <USelect
          v-model="query.expiring_within"
          :items="expiryItems"
          value-key="value"
          placeholder="全部租期"
          @update:model-value="reload"
        />
      </UFormField>
      <div class="filter-actions">
        <UButton color="neutral" variant="outline" @click="resetFilters">重置</UButton>
        <UButton color="primary" @click="reload">查询</UButton>
      </div>
    </div>

    <div class="kpi-strip" aria-label="合同摘要">
      <div class="kpi-item">
        <span class="kpi-label">履行中</span>
        <strong class="num">{{ activeCount }}</strong>
        <span class="kpi-unit">当前列表</span>
      </div>
      <div class="kpi-item">
        <span class="kpi-label">{{ reminderDays }}天内到期</span>
        <strong class="num tone-warning">{{ expiringCount }}</strong>
        <span class="kpi-unit">当前列表</span>
      </div>
      <div class="kpi-item">
        <span class="kpi-label">到期待退租</span>
        <strong class="num tone-danger">{{ expiredCount }}</strong>
        <span class="kpi-unit">仍占用房间</span>
      </div>
    </div>

    <LoadState
      v-if="error || loading || (loaded && !items.length)"
      :error="error"
      :loading="loading"
      :empty="loaded && !items.length"
      error-description="合同加载失败，请重试"
      :empty-description="query.status ? '该状态下暂无合同' : '暂无合同，先签一份新合同吧'"
      @retry="load"
    />
    <DataTable
      v-else
      :rows="items"
      :columns="columns"
      selectable
      :loading="loading"
      :empty-label="query.status ? '该状态下暂无合同' : '暂无合同'"
      @select="openDetail"
    >
        <template #lease_no="{ row }">
          <span class="num lease-no">{{ row.lease_no }}</span>
        </template>
        <template #room="{ row }">
          <div class="room-cell">
            <RoomCode :code="row.room_no" />
            <span class="text-muted">{{ row.courtyard_name || '—' }}</span>
          </div>
        </template>
        <template #tenant="{ row }">
          <div class="tenant-cell">
            <strong>{{ row.tenant_name || '—' }}</strong>
            <span class="num text-muted">{{ row.tenant_phone || '—' }}</span>
          </div>
        </template>
        <template #term="{ row }">
          <span class="num">{{ row.start_date }} <span class="text-muted">→</span> {{ row.end_date }}</span>
        </template>
        <template #rent="{ row }">
          <AmountValue :value="row.rent_price" strong />
        </template>
        <template #unpaid="{ row }">
          <AmountValue v-if="Number(row.unpaid_amount) > 0" :value="row.unpaid_amount" tone="bad" strong />
          <span v-else class="text-muted">—</span>
        </template>
        <template #cycle="{ row }">
          <span>{{ row.payment_cycle_label || PAY_CYCLE[row.payment_cycle] || row.payment_cycle || '—' }}</span>
        </template>
        <template #status="{ row }">
          <div class="status-cell">
            <StatusBadge :map="LEASE_STATUS" :status="row.status" />
            <span v-if="row.status === 'expired'" class="text-danger">仍占用</span>
          </div>
        </template>
        <template #actions="{ row }">
          <div class="row-actions" @click.stop>
            <UButton color="primary" variant="ghost" size="sm" @click="openDetail(row)">详情</UButton>
            <UButton
              v-if="canRenew(row)"
              color="neutral"
              variant="ghost"
              size="sm"
              @click="openRenew(row)"
            >续约</UButton>
            <UButton
              v-if="canCheckout(row)"
              color="error"
              variant="ghost"
              size="sm"
              @click="openCheckout(row)"
            >退租</UButton>
            <UButton
              v-if="row.status === 'pending'"
              color="error"
              variant="ghost"
              size="sm"
              :loading="cancelling && cancelTarget === row.id"
              @click="cancelPending(row)"
            >取消合同</UButton>
          </div>
        </template>
    </DataTable>

    <div class="list-footer">
      <ListPagination v-model:page="query.page" v-model:page-size="query.page_size" :total="total" @change="load" />
    </div>

    <CheckoutDialog v-model="checkoutVisible" :lease="checkoutTarget" @success="load" />
    <RenewDialog v-model="renewVisible" :lease="renewTarget" @success="load" />
  </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { listLeases } from '../api'
import { LEASE_STATUS, PAY_CYCLE } from '../utils/format'
import { useListPage } from '../composables/useListPage'
import { useMetaStore } from '../stores/meta'
import CheckoutDialog from '../components/CheckoutDialog.vue'
import RenewDialog from '../components/RenewDialog.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import DataTable from '../components/ui/DataTable.vue'
import FilterTabs from '../components/ui/FilterTabs.vue'
import ListPagination from '../components/ui/ListPagination.vue'
import LoadState from '../components/ui/LoadState.vue'
import PageHeader from '../components/ui/PageHeader.vue'
import RoomCode from '../components/ui/RoomCode.vue'
import StatusBadge from '../components/ui/StatusBadge.vue'
import { useLeaseCancel } from '../composables/useLeaseCancel'

const route = useRoute()
const router = useRouter()
const meta = useMetaStore()
const courtyards = computed(() => meta.courtyards || [])

const statusTabs = computed(() => [
  { label: '全部', value: '', count: statusCounts.value[''] },
  { label: LEASE_STATUS.pending.label, value: 'pending', count: statusCounts.value.pending },
  { label: LEASE_STATUS.active.label, value: 'active', count: statusCounts.value.active },
  { label: LEASE_STATUS.expiring.label, value: 'expiring', count: statusCounts.value.expiring, color: 'var(--warning)' },
  { label: LEASE_STATUS.expired.label, value: 'expired', count: statusCounts.value.expired, color: 'var(--danger)' },
  { label: LEASE_STATUS.terminated.label, value: 'terminated', count: statusCounts.value.terminated },
])

const courtyardItems = computed(() => [
  { label: '全部院落', value: null },
  ...courtyards.value.map((courtyard) => ({ label: courtyard.name, value: courtyard.id })),
])
const expiryItems = [
  { label: '全部租期', value: null },
  { label: '30天内到期', value: 30 },
  { label: '60天内到期', value: 60 },
  { label: '90天内到期', value: 90 },
]

const {
  items,
  total,
  summary,
  loading,
  loaded,
  error,
  query,
  load,
  reload,
} = useListPage(listLeases, {
  status: route.query.status || (route.query.expiring ? 'expiring' : ''),
  keyword: route.query.keyword || '',
  courtyard_id: route.query.courtyard_id ? Number(route.query.courtyard_id) : null,
  expiring_within: route.query.expiring_within ? Number(route.query.expiring_within) : null,
})

const statusCounts = computed(() => summary.value.status_counts || {})
const reminderDays = computed(() => summary.value.reminder_days || 30)

const columns = [
  { key: 'lease_no', label: '合同编号', width: '150px' },
  { key: 'room', label: '院落 · 房间', width: '150px' },
  { key: 'tenant', label: '租客', width: '150px' },
  { key: 'term', label: '租期', width: '235px' },
  { key: 'rent', label: '月租（元）', align: 'right', width: '120px' },
  { key: 'unpaid', label: '欠款', align: 'right', width: '110px' },
  { key: 'cycle', label: '付款周期', width: '110px' },
  { key: 'status', label: '状态', width: '140px' },
  { key: 'actions', label: '操作', align: 'right', width: '190px' },
]

const activeCount = computed(() => statusCounts.value.active || 0)
const expiringCount = computed(() => statusCounts.value.expiring || 0)
const expiredCount = computed(() => statusCounts.value.expired || 0)

const checkoutVisible = ref(false)
const checkoutTarget = ref(null)
const openCheckout = (row) => {
  checkoutTarget.value = row
  checkoutVisible.value = true
}

const renewVisible = ref(false)
const renewTarget = ref(null)
const openRenew = (row) => {
  renewTarget.value = row
  renewVisible.value = true
}

const canRenew = (row) => ['active', 'expiring', 'expired'].includes(row.status)
// 待生效合同只能取消（后端 /cancel），退租结算会被拒绝
const canCheckout = (row) => ['active', 'expiring', 'expired'].includes(row.status)
const { cancelling, cancelPendingLease } = useLeaseCancel()
const cancelTarget = ref(null)
const cancelPending = async (row) => {
  cancelTarget.value = row.id
  if (await cancelPendingLease(row)) load()
}
const openDetail = (row) => router.push(`/leases/${row.id}`)
const resetFilters = () => {
  query.status = ''
  query.courtyard_id = null
  query.keyword = ''
  query.expiring_within = null
  reload()
}

watch(
  () => [route.query.status, route.query.expiring, route.query.keyword, route.query.courtyard_id, route.query.expiring_within],
  ([status, expiring, keyword, courtyardId, expiringWithin]) => {
    const next = {
      status: status || (expiring ? 'expiring' : ''),
      keyword: keyword || '',
      courtyard_id: courtyardId ? Number(courtyardId) : null,
      expiring_within: expiringWithin ? Number(expiringWithin) : null,
    }
    if (query.status === next.status && query.keyword === next.keyword && query.courtyard_id === next.courtyard_id && query.expiring_within === next.expiring_within) return
    Object.assign(query, next)
    reload()
  },
)

onMounted(() => meta.ensure())

defineExpose({ loaded, items, total, query, load, reload, openCheckout, openRenew, canRenew, canCheckout })
</script>

<style scoped>
.page-stack { display: flex; flex-direction: column; gap: var(--sp-2); }
.panel-card { background: var(--card); border: 1px solid var(--line); border-radius: var(--radius); box-shadow: var(--shadow-card); }
.filter-bar { display: grid; grid-template-columns: minmax(150px, 1fr) minmax(240px, 1.6fr) minmax(150px, 1fr) auto; align-items: end; gap: var(--sp-15); padding: var(--sp-2) var(--sp-25); }
.filter-keyword { min-width: 0; }
.filter-actions, .row-actions { display: flex; align-items: center; gap: var(--sp-05); }
.filter-actions { justify-content: flex-end; }
.kpi-strip { display: grid; grid-template-columns: repeat(3, 1fr); overflow: hidden; background: var(--card); border: 1px solid var(--line); border-radius: var(--radius); box-shadow: var(--shadow-card); }
.kpi-item { display: flex; align-items: baseline; gap: var(--sp-1); min-height: var(--sp-5); padding: var(--sp-15) var(--sp-25); }
.kpi-item + .kpi-item { border-left: 1px solid var(--line-soft); }
.kpi-label { color: var(--text-secondary); font-size: var(--fs-sm); }
.kpi-item strong { margin-left: auto; color: var(--text-title); font-size: var(--fs-kpi); line-height: 1; }
.kpi-unit { color: var(--text-muted); font-size: var(--fs-xs); }
.tone-warning { color: var(--warning) !important; }
.tone-danger { color: var(--danger) !important; }
.room-cell, .tenant-cell, .status-cell { display: flex; flex-direction: column; gap: var(--sp-05); }
.tenant-cell strong, .lease-no { color: var(--text-title); }
.status-cell { align-items: flex-start; }
.text-danger { color: var(--danger); font-size: var(--fs-xs); }
.list-footer { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); padding: 0 var(--sp-05); }

@media (max-width: 900px) {
  .filter-bar { grid-template-columns: 1fr 1fr; }
  .filter-keyword { grid-column: span 2; }
  .filter-actions { justify-content: flex-start; }
}

@media (max-width: 640px) {
  .kpi-strip { grid-template-columns: 1fr; }
  .kpi-item + .kpi-item { border-top: 1px solid var(--line-soft); border-left: 0; }
  .filter-bar { grid-template-columns: 1fr; padding: var(--sp-2); }
  .filter-keyword { grid-column: auto; }
  .list-footer { align-items: flex-start; flex-direction: column; }
}
</style>
