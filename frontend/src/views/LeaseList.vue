<template>
  <section class="lease-list page-stack">
    <PageHeader title="合同管理" description="跟踪租期、付款周期与到期处理">
      <template #actions>
        <UButton color="primary" icon="i-lucide-plus" @click="router.push('/leases/create')">新签合同</UButton>
      </template>
    </PageHeader>

    <FilterTabs v-model="query.status" :items="statusTabs" @update:model-value="reload" />

    <!-- 到期时间轴：横轴是未来 12 个月，条越长剩得越久。只取到期窗口内的合同，不受分页影响 -->
    <section v-if="timeline.length" class="gantt" aria-label="合同到期时间轴">
      <div class="gantt-head">
        <div class="gantt-cap">合同 / 租客</div>
        <div class="gantt-months">
          <span v-for="m in timelineMonths" :key="m.key" class="gantt-month">{{ m.label }}</span>
        </div>
      </div>
      <div
        v-for="row in timeline"
        :key="row.id"
        class="gantt-row"
        role="button"
        tabindex="0"
        @click="router.push(`/leases/${row.id}`)"
        @keydown.enter="router.push(`/leases/${row.id}`)"
        @keydown.space.prevent="router.push(`/leases/${row.id}`)"
      >
        <div class="gantt-label">
          <strong>{{ row.lease_no }} · {{ row.tenant_name || '—' }}</strong>
          <small>{{ row.room_no || '—' }} · {{ row.end_date }} · {{ row.daysLeft }} 天</small>
        </div>
        <div class="gantt-track">
          <i class="gantt-grid" aria-hidden="true"><i v-for="n in 12" :key="n" /></i>
          <i class="gantt-bar" :class="row.tone" :style="{ width: row.width }" />
        </div>
      </div>
    </section>

    <!-- 筛选条与摘要条连成一张卡：包一层，避开 page-stack 的 flex gap（D-06） -->
    <div class="filter-summary">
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
          class="w-full"
          placeholder="搜索房间号、租客姓名或合同号"
          icon="i-lucide-search"
          @keydown.enter="onPlainEnter($event, reload)"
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
        <UButton color="neutral" variant="ghost" @click="resetFilters">重置</UButton>
        <UButton color="primary" @click="reload">查询</UButton>
      </div>
    </div>

    <!-- 数据条：数的是下面这张列表。0 不上色——「到期待退租 0」标红是假警报 -->
    <div class="stat-strip" aria-label="合同摘要">
      <div class="stat">
        <strong class="stat-value num">{{ activeCount }}<small>份</small></strong>
        <span class="stat-label">履行中 · 当前列表</span>
      </div>
      <div class="stat" :class="{ 'is-warn': expiringCount > 0 }">
        <strong class="stat-value num">{{ expiringCount }}<small>份</small></strong>
        <span class="stat-label">{{ reminderDays }}天内到期 · 当前列表</span>
      </div>
      <div class="stat" :class="{ 'is-alert': expiredCount > 0 }">
        <strong class="stat-value num">{{ expiredCount }}<small>份</small></strong>
        <span class="stat-label">到期待退租 · 仍占用房间</span>
      </div>
    </div>
    </div>

    <!-- 已有数据时筛选 / 翻页不把整张表换成骨架（滚动位置会丢，D-17），表格自己显示加载中 -->
    <LoadState
      v-if="error || !items.length"
      :error="error"
      :loading="loading"
      shape="table"
      :empty="loaded && !loading && !items.length"
      error-description="合同加载失败，请重试"
      :empty-description="query.status ? '该状态下暂无合同' : '暂无合同，先签一份新合同吧'"
      @retry="load"
    />
    <template v-else>
    <div class="desktop-only">
    <DataTable
      :rows="items"
      :columns="columns"
      selectable
      :loading="loading"
      :empty-label="query.status ? '该状态下暂无合同' : '暂无合同'"
      @select="openLeaseDrawer"
    >
        <template #lease_no="{ row }">
          <span class="num lease-no">{{ row.lease_no }}</span>
        </template>
        <template #room="{ row }">
          <div class="room-cell">
            <RoomCode :code="row.room_no" data-shared="code" />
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
          <AmountValue :value="row.rent_price" strong data-shared="amount" />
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
            <UButton color="neutral" variant="outline" size="sm" @click="openDetail(row)">详情</UButton>
            <UButton
              v-if="canRenew(row)"
              color="primary"
              variant="solid"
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
              v-if="canCancel(row)"
              color="error"
              variant="ghost"
              size="sm"
              :loading="cancelling && cancelTarget === row.id"
              @click="cancelPending(row)"
            >取消合同</UButton>
          </div>
        </template>
    </DataTable>
    </div>

    <!-- 手机上 9 列宽表只能横滑：改成卡片（D-11，DESIGN「高频列表保留移动卡片」） -->
    <div class="mobile-only stack-cards">
      <article v-for="row in items" :key="row.id" class="stack-card lease-card">
        <button type="button" class="lease-card-main" @click="openLeaseDrawer(row)">
          <span class="flex-between">
            <span class="room-cell-inline"><RoomCode :code="row.room_no" /><span class="text-muted">{{ row.courtyard_name || '—' }}</span></span>
            <StatusBadge :map="LEASE_STATUS" :status="row.status" />
          </span>
          <span class="flex-between">
            <strong>{{ row.tenant_name || '—' }}</strong>
            <AmountValue :value="row.rent_price" strong />
          </span>
          <span class="num text-muted">{{ row.start_date }} → {{ row.end_date }}</span>
          <span v-if="Number(row.unpaid_amount) > 0" class="flex-between"><span class="text-muted">待缴</span><AmountValue :value="row.unpaid_amount" tone="bad" strong /></span>
        </button>
        <div class="row-actions">
          <UButton v-if="canRenew(row)" color="primary" variant="solid" size="sm" @click="openRenew(row)">续约</UButton>
          <UButton v-if="canCheckout(row)" color="error" variant="ghost" size="sm" @click="openCheckout(row)">退租</UButton>
          <UButton v-if="canCancel(row)" color="error" variant="ghost" size="sm" :loading="cancelling && cancelTarget === row.id" @click="cancelPending(row)">取消合同</UButton>
        </div>
      </article>
    </div>
    </template>

    <div class="list-footer">
      <ListPagination v-model:page="query.page" v-model:page-size="query.page_size" :total="total" @change="load" />
    </div>

    <!-- 点行出抽屉：这份合同的要点都在行数据里，看一眼不用跳页；要办续约、退租或看账单再进合同页 -->
    <DialogPanel v-model="leaseDrawerVisible" :title="leaseDrawer ? `合同 ${leaseDrawer.lease_no}` : '合同'" description="租客、房间、租期与欠款" drawer width="424px">
      <template v-if="leaseDrawer">
        <div class="drawer-head" data-test="lease-drawer">
          <StatusBadge :map="LEASE_STATUS" :status="leaseDrawer.status" />
          <span v-if="leaseDrawer.status === 'expired'" class="text-danger">仍占用</span>
          <AmountValue :value="leaseDrawer.rent_price" strong data-shared-target="amount" /><span class="text-muted">/ 月</span>
        </div>
        <h3 class="drawer-group">租客与房间</h3>
        <dl class="detail-list compact">
          <div class="detail-row"><dt>租客</dt><dd>{{ leaseDrawer.tenant_name || '—' }}</dd></div>
          <div class="detail-row"><dt>电话</dt><dd class="num">{{ leaseDrawer.tenant_phone || '—' }}</dd></div>
          <div class="detail-row"><dt>房间</dt><dd><RoomCode :code="leaseDrawer.room_no" data-shared-target="code" /> {{ leaseDrawer.courtyard_name || '' }}</dd></div>
        </dl>
        <h3 class="drawer-group">租期与欠款</h3>
        <dl class="detail-list compact">
          <div class="detail-row"><dt>起租日</dt><dd class="num">{{ leaseDrawer.start_date }}</dd></div>
          <div class="detail-row"><dt>到期日</dt><dd class="num">{{ leaseDrawer.end_date }}</dd></div>
          <div class="detail-row"><dt>待缴</dt><dd><AmountValue v-if="Number(leaseDrawer.unpaid_amount) > 0" :value="leaseDrawer.unpaid_amount" tone="bad" strong /><span v-else class="text-muted">没有欠款</span></dd></div>
        </dl>
      </template>
      <template #footer>
        <UButton v-if="leaseDrawer && canCheckout(leaseDrawer)" color="error" variant="ghost" @click="fromDrawer(openCheckout)">退租</UButton>
        <UButton v-if="leaseDrawer && canRenew(leaseDrawer)" color="neutral" variant="outline" @click="fromDrawer(openRenew)">续约</UButton>
        <UButton v-if="leaseDrawer" color="primary" @click="openDetail(leaseDrawer)">打开合同</UButton>
      </template>
    </DialogPanel>

    <CheckoutDialog v-model="checkoutVisible" :lease="checkoutTarget" @success="load" />
    <RenewDialog v-model="renewVisible" :lease="renewTarget" @success="load" />
  </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { listLeases } from '../api'
import { LEASE_STATUS, PAY_CYCLE, daysBetween, todayStr } from '../utils/format'
import { sharedElementTransition } from '../utils/motion'
import { onPlainEnter } from '../utils/keyboard'
import { courtyardOptions } from '../utils/options'
import { useListPage } from '../composables/useListPage'
import { useMetaStore } from '../stores/meta'
import CheckoutDialog from '../components/CheckoutDialog.vue'
import RenewDialog from '../components/RenewDialog.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import DataTable from '../components/ui/DataTable.vue'
import DialogPanel from '../components/ui/DialogPanel.vue'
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

const courtyardItems = computed(() => courtyardOptions(courtyards.value, { all: true }))
// 「N 天内到期」不含已续约的合同，与工作台计数同一口径（后端 succession.needs_renewal_follow_up）。
// 从工作台点进来带的是提醒天数，不在固定档位里时补一档，下拉框才显示得出来
const expiryItems = computed(() => {
  const days = [30, 60, 90]
  const current = query.expiring_within
  if (current && !days.includes(current)) days.push(current)
  return [
    { label: '全部租期', value: null },
    ...days.sort((a, b) => a - b).map((n) => ({ label: `${n}天内到期`, value: n })),
  ]
})

// 时间轴单独取一遍：分页只给当前 20 份，而「谁先到期」要看全部
const timeline = ref([])
const timelineMonths = computed(() => {
  const base = new Date()
  return Array.from({ length: 12 }, (_, i) => {
    const d = new Date(base.getFullYear(), base.getMonth() + i, 1)
    return { key: `${d.getFullYear()}-${d.getMonth() + 1}`, label: String(d.getMonth() + 1).padStart(2, '0') + '月' }
  })
})

async function loadTimeline() {
  try {
    const res = await listLeases({ expiring_within: 365, page: 1, page_size: 200 })
    // 用 todayStr() 取业务时区的今天（与 LeaseDetail 等处一致），别直接 new Date()：
    // new Date('YYYY-MM-DD') 按 UTC 零点解析，和本地时间差一个时区偏移，
    // 「今天到期」的合同在非 UTC+8 浏览器上会显示成 -1 天。
    const today = todayStr()
    timeline.value = (res?.items || [])
      .map((row) => {
        const daysLeft = daysBetween(today, row.end_date)
        return {
          id: row.id,
          lease_no: row.lease_no,
          tenant_name: row.tenant_name,
          room_no: row.room_no,
          end_date: row.end_date,
          daysLeft,
          tone: daysLeft <= 30 ? 'is-urgent' : daysLeft <= 90 ? 'is-soon' : '',
          width: Math.max(4, Math.min(100, Math.round((daysLeft / 365) * 100))) + '%',
        }
      })
      .sort((a, b) => a.daysLeft - b.daysLeft)
      .slice(0, 12)
  } catch {
    timeline.value = []
  }
}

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
  status: route.query.status || '',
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

// 放不放续约 / 退租 / 取消入口由后端给（can_renew / can_checkout / can_cancel，
// 所有者 domain/occupancy.lease_actions），这里不列状态。待生效合同只能取消，不能退租结算
const canRenew = (row) => Boolean(row?.can_renew)
const canCheckout = (row) => Boolean(row?.can_checkout)
const canCancel = (row) => Boolean(row?.can_cancel)
const { cancelling, cancelPendingLease } = useLeaseCancel()
const cancelTarget = ref(null)
const cancelPending = async (row) => {
  cancelTarget.value = row.id
  if (await cancelPendingLease(row)) load()
}
const openDetail = (row) => router.push(`/leases/${row.id}`)

// 抽屉只存合同 id，内容从当前列表里取：续约、退租后列表刷新，抽屉里不会留一份旧副本
const leaseDrawerId = ref(null)
const leaseDrawer = computed(() => items.value.find((row) => row.id === leaseDrawerId.value) || null)
const leaseDrawerVisible = computed({
  get: () => leaseDrawer.value !== null,
  set: (open) => { if (!open) leaseDrawerId.value = null },
})
// source 是被点的那一行（表格才有）：房号和月租从行里移到抽屉里
const openLeaseDrawer = (row, source) => sharedElementTransition(source, () => { leaseDrawerId.value = row.id })
// 从抽屉里办续约 / 退租：先收起抽屉再开弹窗，两个浮层不叠在一起
const fromDrawer = (action) => {
  const row = leaseDrawer.value
  leaseDrawerId.value = null
  if (row) action(row)
}
const resetFilters = () => {
  query.status = ''
  query.courtyard_id = null
  query.keyword = ''
  query.expiring_within = null
  reload()
}

watch(
  () => [route.query.status, route.query.keyword, route.query.courtyard_id, route.query.expiring_within],
  ([status, keyword, courtyardId, expiringWithin]) => {
    const next = {
      status: status || '',
      keyword: keyword || '',
      courtyard_id: courtyardId ? Number(courtyardId) : null,
      expiring_within: expiringWithin ? Number(expiringWithin) : null,
    }
    if (query.status === next.status && query.keyword === next.keyword && query.courtyard_id === next.courtyard_id && query.expiring_within === next.expiring_within) return
    Object.assign(query, next)
    reload()
  },
)

onMounted(loadTimeline)
onMounted(() => meta.ensure())

defineExpose({ loaded, items, total, query, load, reload, openCheckout, openRenew, canRenew, canCheckout, openLeaseDrawer, leaseDrawer })
</script>

<style scoped>
.gantt { border: 1px solid var(--line); border-radius: var(--radius); background: var(--card); overflow: hidden; }
.gantt-head { display: grid; grid-template-columns: 236px minmax(0, 1fr); border-bottom: 1px solid var(--line); }
.gantt-cap { padding: var(--sp-1) var(--sp-2); font-size: var(--fs-2xs); color: var(--text-muted); }
.gantt-months { display: grid; grid-template-columns: repeat(12, minmax(0, 1fr)); }
.gantt-month { padding: var(--sp-1) var(--sp-0); border-left: 1px solid var(--line-soft); font-size: var(--fs-2xs); color: var(--text-muted); text-align: center; font-variant-numeric: tabular-nums; }
.gantt-row { display: grid; grid-template-columns: 236px minmax(0, 1fr); border-top: 1px solid var(--line-soft); cursor: pointer; }
.gantt-row:first-of-type { border-top: 0; }
.gantt-row:hover { background: var(--fill); }
.gantt-label { display: flex; flex-direction: column; gap: var(--sp-0); min-width: 0; padding: var(--sp-1) var(--sp-2); }
.gantt-label strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--fs-xs); font-weight: 500; color: var(--text-title); }
.gantt-label small { font-size: var(--fs-2xs); color: var(--text-muted); }
.gantt-track { position: relative; min-height: 44px; }
.gantt-grid { position: absolute; inset: 0; display: grid; grid-template-columns: repeat(12, minmax(0, 1fr)); pointer-events: none; }
.gantt-grid i { display: block; border-left: 1px solid var(--line-soft); }
.gantt-bar { position: absolute; top: var(--sp-15); display: block; height: 18px; border-radius: var(--radius-xs); background: var(--success); opacity: .9; }
.gantt-bar.is-soon { background: var(--warning); }
.gantt-bar.is-urgent { background: var(--danger); }
@media (max-width: 1023px) {
  .gantt-head, .gantt-row { grid-template-columns: 160px minmax(0, 1fr); }
}
</style>
<style scoped>
.filter-bar { display: grid; grid-template-columns: minmax(150px, 1fr) minmax(240px, 1.6fr) minmax(150px, 1fr) auto; align-items: end; gap: var(--sp-15); padding: var(--sp-2) var(--sp-25); }
.filter-keyword { min-width: 0; }
.filter-actions, .row-actions { display: flex; align-items: center; gap: var(--sp-05); }
.filter-actions { justify-content: flex-end; }
/* 筛选条与摘要条上下相连成一张卡：包在 .filter-summary 里，没有 gap，只留一条分隔线；阴影给整张卡 */
.filter-summary { border-radius: var(--radius); box-shadow: var(--shadow-card); }
.filter-summary .filter-bar { margin-bottom: var(--sp-0); border-bottom-left-radius: var(--sp-0); border-bottom-right-radius: var(--sp-0); box-shadow: none; }
.filter-summary .stat-strip { margin: var(--sp-0); border-top: 0; border-top-left-radius: var(--sp-0); border-top-right-radius: var(--sp-0); box-shadow: none; }
/* 外观全部跟全局 .stat-strip（列数、断点、分隔线都不在这里再写一份）：
   原先本页抄过边框和列数，scoped 特异性更高，全局 1100px 的两列断点对它失效。
   这里只把左右内边距对齐上面的筛选条。 */
.filter-summary .stat { padding-inline: var(--sp-25); }
.room-cell, .tenant-cell, .status-cell { display: flex; flex-direction: column; gap: var(--sp-05); }
.tenant-cell strong, .lease-no { color: var(--text-title); }
.status-cell { align-items: flex-start; }
.text-danger { font-size: var(--fs-xs); }
.list-footer { padding: 0 var(--sp-05); }
.lease-card { display: grid; gap: var(--sp-15); }
.lease-card-main { display: grid; gap: var(--sp-1); width: 100%; padding: 0; border: 0; background: transparent; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.lease-card .row-actions:empty { display: none; }

@media (max-width: 900px) {
  .filter-bar { grid-template-columns: 1fr 1fr; }
  .filter-keyword { grid-column: span 2; }
  .filter-actions { justify-content: flex-start; }
}

@media (max-width: 640px) {
  .filter-bar { grid-template-columns: 1fr; padding: var(--sp-2); }
  .filter-keyword { grid-column: auto; }
  .list-footer { align-items: flex-start; flex-direction: column; }
}
</style>
