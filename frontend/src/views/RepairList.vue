<template>
  <section class="repair-page page-stack">
    <PageHeader title="报修工单" :description="`待处理 ${summary.open_count || 0} 单 · 房东累计承担维修费 ${money(summary.landlord_cost_total)}`">
      <template #actions>
        <UButton color="primary" icon="i-lucide-plus" @click="openCreate">登记报修</UButton>
      </template>
    </PageHeader>

    <div class="view-bar">
      <FilterTabs v-model="query.status" :items="statusTabs" @update:model-value="reload" />
      <div class="view-switch" role="tablist" aria-label="视图">
        <button type="button" role="tab" :aria-selected="viewMode === 'list'" :class="{ active: viewMode === 'list' }" @click="viewMode = 'list'">列表</button>
        <button type="button" role="tab" :aria-selected="viewMode === 'board'" :class="{ active: viewMode === 'board' }" @click="openBoard">看板</button>
      </div>
    </div>

    <div class="filter-bar panel-card">
      <UFormField label="院落" name="courtyard_id">
        <USelect v-model="query.courtyard_id" :items="courtyardItems" value-key="value" placeholder="全部院落" @update:model-value="reload" />
      </UFormField>
      <UFormField label="问题分类" name="category">
        <USelect v-model="query.category" :items="categoryItems" value-key="value" placeholder="全部分类" @update:model-value="reload" />
      </UFormField>
      <UFormField label="搜索" name="keyword" class="keyword-field">
        <UInput v-model="query.keyword" class="w-full" icon="i-lucide-search" placeholder="工单号 / 问题 / 报修人" @keydown.enter="onPlainEnter($event, reload)" />
      </UFormField>
      <div class="filter-actions">
        <UButton color="neutral" variant="ghost" @click="resetFilters">重置</UButton>
        <UButton color="primary" @click="reload">查询</UButton>
      </div>
    </div>
    <div v-if="query.room_id" class="active-filter" role="status">
      <span>仅显示房间 <strong class="num">{{ roomFilterLabel }}</strong> 的报修工单</span>
      <UButton color="neutral" variant="ghost" size="sm" icon="i-lucide-x" @click="clearRoomFilter">清除房间筛选</UButton>
    </div>

    <!-- 已有数据时筛选 / 翻页不把整张表换成骨架（滚动位置会丢，D-17），表格自己显示加载中 -->
    <LoadState
      v-if="viewMode === 'list' && (error || !items.length)"
      :error="error"
      :loading="loading"
      shape="table"
      :empty="loaded && !loading && !items.length"
      error-description="报修工单加载失败，请检查网络后重试"
      empty-description="暂无报修工单"
      @retry="load"
    />
    <template v-else>
      <!-- 看板不受 .desktop-only 约束：看板本来就有 1023px 单列规则（.kanban），
           窄屏三列会折成一列。被 .desktop-only 包住等于窄屏点「看板」一屏空白。 -->
      <div v-if="viewMode === 'board'" class="kanban" aria-label="工单看板">
        <section v-for="col in boardCols" :key="col.key" class="kanban-col">
          <header class="kanban-head">
            <i class="kdot" :class="col.dot" aria-hidden="true" />
            <h3>{{ col.label }}</h3>
            <span class="kcount">{{ board[col.key].total }}</span>
          </header>
          <button v-for="row in board[col.key].rows" :key="row.id" type="button" class="kcard" @click="openHandle(row)">
            <span class="kcard-top">
              <span class="kcard-no">{{ row.order_no }} · {{ row.room?.room_no || row.room_no || '—' }}</span>
              <span class="kcard-cost">{{ row.cost == null ? '待估价' : money(row.cost) }}</span>
            </span>
            <span class="kcard-title">{{ row.title || '—' }}</span>
            <span class="kcard-meta">{{ row.handler?.name || row.handler_name || '未指派' }} · {{ row.created_at || '—' }}</span>
          </button>
          <p v-if="!board[col.key].rows.length" class="kanban-empty">{{ board[col.key].loading ? '加载中…' : '这一列是空的' }}</p>
        </section>
      </div>

      <div class="desktop-only">
      <DataTable v-if="viewMode === 'list'" :rows="items" :columns="columns" :loading="loading" empty-label="暂无报修工单">
        <template #order_no="{ row }"><span class="num order-no">{{ row.order_no }}</span></template>
        <template #room="{ row }">
          <div class="room-cell">
            <RoomCode :code="row.room_no" />
            <span class="text-muted">{{ row.courtyard_name || '—' }}</span>
            <span v-if="row.reporter" class="text-muted">报修：{{ row.reporter }}</span>
          </div>
        </template>
        <template #category="{ row }"><span class="category-chip">{{ row.category_label || row.category || '—' }}</span></template>
        <template #title="{ row }"><span class="problem-title">{{ row.title }}</span></template>
        <template #handler="{ row }"><span>{{ row.handler_name || '—' }}</span></template>
        <template #cost="{ row }">
          <div v-if="Number(row.cost) > 0" class="cost-cell">
            <AmountValue :value="row.cost" strong />
            <span :class="row.cost_bearer === 'tenant' ? 'tone-warning' : 'text-muted'">{{ row.cost_bearer_label || costBearerLabel(row.cost_bearer) }}</span>
          </div>
          <span v-else class="text-muted">—</span>
        </template>
        <template #status="{ row }"><StatusBadge :map="REPAIR_STATUS" :status="row.status" /></template>
        <template #created_at="{ row }"><span class="num text-muted">{{ (row.created_at || '').slice(0, 10) }}</span></template>
        <template #actions="{ row }">
          <div class="row-actions" @click.stop>
            <UButton color="primary" variant="solid" size="sm" @click="openHandle(row)">处理</UButton>
            <UButton v-if="isAdmin && !row.bill_id" color="error" variant="ghost" size="sm" @click="remove(row)">删除</UButton>
          </div>
        </template>
      </DataTable>
      </div>

      <div class="mobile-only stack-cards">
        <article v-for="row in items" :key="row.id" class="stack-card">
          <button type="button" class="mobile-card-main" @click="openHandle(row)">
            <span class="mobile-card-head">
              <span class="room-cell-inline"><RoomCode :code="row.room_no" /><span class="text-muted">{{ row.courtyard_name }}</span></span>
              <StatusBadge :map="REPAIR_STATUS" :status="row.status" />
            </span>
            <strong>{{ row.title }}</strong>
          </button>
          <div class="mobile-card-foot">
            <span class="text-muted">{{ row.category_label }} · {{ (row.created_at || '').slice(0, 10) }}</span>
            <span class="mobile-card-actions">
              <AmountValue v-if="Number(row.cost) > 0" :value="row.cost" strong />
              <UButton v-if="isAdmin && !row.bill_id" color="error" variant="ghost" size="sm" aria-label="删除报修工单" @click="remove(row)">删除</UButton>
            </span>
          </div>
        </article>
      </div>
    </template>

    <div class="list-footer">
      <ListPagination v-model:page="query.page" v-model:page-size="query.page_size" :total="total" @change="load" />
    </div>

    <DialogPanel v-model="createVisible" title="登记报修" description="填写房间和问题信息，登记后可继续补充处理结果" width="620px" :busy="creating">
      <div class="form-stack">
        <UFormField label="房间" name="room_id" required>
          <div class="room-picker">
            <UInput v-model="roomKeyword" icon="i-lucide-search" aria-label="搜索房间号、租客姓名或电话" placeholder="输入房间号、租客姓名或电话" @update:model-value="searchRooms" />
            <div v-if="roomsLoading && !rooms.length" class="picker-state">正在加载房间…</div>
            <div v-else-if="roomsError && !rooms.length" class="picker-state error">房间加载失败 <UButton color="error" variant="ghost" size="sm" @click="loadRooms">重试</UButton></div>
            <div v-else-if="rooms.length" class="room-options">
              <button v-for="roomOption in rooms" :key="roomOption.id" type="button" :aria-pressed="createForm.room_id === roomOption.id" :class="{ selected: createForm.room_id === roomOption.id }" @click="createForm.room_id = roomOption.id">
                <RoomCode :code="roomOption.room_no" /><span>{{ roomOption.courtyard_name }}<template v-if="roomOption.current_lease"> · {{ roomOption.current_lease.tenant_name }}</template></span>
              </button>
            </div>
            <div v-else class="picker-state">暂无匹配房间</div>
            <div v-if="rooms.length < roomsTotal" class="picker-more"><UButton color="primary" variant="ghost" size="sm" :loading="roomsLoading" @click="loadMoreRooms">加载更多房间</UButton></div>
          </div>
        </UFormField>
        <UFormField label="问题分类" name="category">
          <USelect v-model="createForm.category" :items="categoryItems.slice(1)" value-key="value" />
        </UFormField>
        <UFormField label="问题摘要" name="title" required><UInput v-model="createForm.title" maxlength="100" placeholder="如：厨房水龙头漏水" /></UFormField>
        <UFormField label="详细描述" name="description"><UTextarea v-model="createForm.description" :rows="3" maxlength="1000" placeholder="补充位置、现象和紧急程度" /></UFormField>
        <UFormField label="报修人" name="reporter"><UInput v-model="createForm.reporter" placeholder="留空则自动取在租租客" /></UFormField>
      </div>
      <template #footer>
        <UButton color="neutral" variant="outline" :disabled="creating" @click="createVisible = false">取消</UButton>
        <UButton color="primary" :loading="creating" @click="submitCreate">登记</UButton>
      </template>
    </DialogPanel>

    <DialogPanel v-model="handleVisible" title="处理工单" description="更新处理进度、费用承担方和维修结果" drawer width="480px" :busy="saving">
      <div v-if="current" class="form-stack">
        <div class="repair-summary">
          <div class="summary-line"><strong>{{ current.room_no }} · {{ current.courtyard_name }}</strong><span class="num text-muted">{{ current.order_no }}</span></div>
          <h3>{{ current.title }}</h3>
          <p v-if="current.description">{{ current.description }}</p>
          <small>{{ current.category_label }} · 报修人 {{ current.reporter || '—' }} · {{ (current.created_at || '').slice(0, 16) }}</small>
          <div v-if="current.bill_id" class="bill-note">已按租客承担生成维修费账单，可在账单管理收款。账单已生成，金额不可改。</div>
        </div>
        <UFormField label="工单状态" name="status">
          <div class="radio-grid status-radios">
            <label v-for="option in statusOptions" :key="option.value" :class="{ selected: handleForm.status === option.value, disabled: isClosed && ['done', 'cancelled'].includes(option.value) }">
              <input v-model="handleForm.status" type="radio" :value="option.value" :disabled="isClosed && ['done', 'cancelled'].includes(option.value)" />{{ option.label }}
            </label>
          </div>
          <span v-if="isClosed && !reopening" class="form-hint">工单已结束，保存不会改变它。如需修改，请先选择「{{ REPAIR_STATUS.pending.label }}」或「{{ REPAIR_STATUS.processing.label }}」重新打开。</span>
          <span v-else-if="reopening" class="form-hint tone-warning">保存后工单将重新打开为「{{ REPAIR_STATUS[handleForm.status]?.label }}」。</span>
        </UFormField>
        <UFormField label="处理人" name="handler_name"><UInput v-model="handleForm.handler_name" placeholder="维修师傅 / 自己" /></UFormField>
        <UFormField label="维修费用" name="cost"><UInputNumber v-model="handleForm.cost" :min="0" :step="50" :step-snapping="false" :max="limits.moneyMax" :disabled="!!current.bill_id" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" /></UFormField>
        <UFormField label="费用承担" name="cost_bearer">
          <div class="radio-grid bearer-radios">
            <label v-for="option in bearerOptions" :key="option.value" :class="{ selected: handleForm.cost_bearer === option.value, disabled: !!current.bill_id }">
              <input v-model="handleForm.cost_bearer" type="radio" :value="option.value" :disabled="!!current.bill_id" />{{ option.label }}
            </label>
          </div>
        </UFormField>
        <UFormField label="处理结果" name="result"><UTextarea v-model="handleForm.result" :rows="3" maxlength="500" placeholder="换了什么件、花了多久" /></UFormField>
        <div v-if="willBill" class="form-hint tone-warning">保存后会向租客生成一张 {{ money(handleForm.cost) }} 的维修费账单。</div>
        <div v-else-if="billBlocked" class="form-hint tone-danger">该房间报修时无在租合同，无法向租客收费，请改为房东承担。</div>
      </div>
      <template #footer>
        <UButton color="neutral" variant="outline" :disabled="saving" @click="handleVisible = false">取消</UButton>
        <UButton color="primary" :loading="saving" :disabled="isClosed && !reopening" @click="submitHandle">{{ reopening ? '重新打开并保存' : '保存' }}</UButton>
      </template>
    </DialogPanel>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { listRepairs, createRepair, updateRepair, deleteRepair, listRooms } from '../api'
import { notify, confirmAction } from '../services/feedback'
import { money, REPAIR_CATEGORY, REPAIR_STATUS, REPAIR_BEARER } from '../utils/format'
import { onPlainEnter } from '../utils/keyboard'
import { useListPage } from '../composables/useListPage'
import { useUserStore } from '../stores/user'
import { useMetaStore } from '../stores/meta'
import AmountValue from '../components/ui/AmountValue.vue'
import DataTable from '../components/ui/DataTable.vue'
import DialogPanel from '../components/ui/DialogPanel.vue'
import FilterTabs from '../components/ui/FilterTabs.vue'
import ListPagination from '../components/ui/ListPagination.vue'
import LoadState from '../components/ui/LoadState.vue'
import PageHeader from '../components/ui/PageHeader.vue'
import RoomCode from '../components/ui/RoomCode.vue'
import StatusBadge from '../components/ui/StatusBadge.vue'

const route = useRoute()
const userStore = useUserStore()
const isAdmin = computed(() => userStore.isAdmin)
const meta = useMetaStore()
const limits = computed(() => meta.limits || {})
const courtyards = computed(() => meta.courtyards || [])
const courtyardItems = computed(() => [{ label: '全部院落', value: null }, ...courtyards.value.map((item) => ({ label: item.name, value: item.id }))])
const categoryItems = computed(() => [{ label: '全部分类', value: null }, ...Object.entries(REPAIR_CATEGORY).map(([value, label]) => ({ label, value }))])
const statusOptions = computed(() => Object.entries(REPAIR_STATUS).map(([value, entry]) => ({ value, label: entry.label })))
const bearerOptions = computed(() => Object.entries(REPAIR_BEARER).map(([value, label]) => ({ value, label })))
const statusTabs = computed(() => [
  { label: '全部', value: '', count: tabCount('') },
  // 工作台「未处理报修」跳来时 status=open：后端按 待受理+处理中 过滤
  { label: '未处理', value: 'open', count: summary.value.open_count },
  { label: REPAIR_STATUS.pending.label, value: 'pending', count: tabCount('pending') },
  { label: REPAIR_STATUS.processing.label, value: 'processing', count: tabCount('processing') },
  { label: REPAIR_STATUS.done.label, value: 'done', count: tabCount('done') },
  { label: REPAIR_STATUS.cancelled.label, value: 'cancelled', count: tabCount('cancelled') },
])

const rooms = ref([])
const roomsLoading = ref(false)
const roomsError = ref(null)
const roomsTotal = ref(0)
const roomPage = ref(1)
const roomKeyword = ref('')
let roomRequest = 0
let roomTimer = null
const loadRooms = async () => {
  const version = ++roomRequest
  const page = roomPage.value
  roomsLoading.value = true
  roomsError.value = null
  try {
    const data = await listRooms({ page, page_size: 50, keyword: roomKeyword.value })
    if (version !== roomRequest) return
    rooms.value = page === 1 ? data.items : [...rooms.value, ...data.items]
    roomsTotal.value = data.total
  } catch (error) {
    if (version === roomRequest) roomsError.value = error
  } finally {
    if (version === roomRequest) roomsLoading.value = false
  }
}
const searchRooms = (keyword) => {
  clearTimeout(roomTimer)
  ++roomRequest
  roomKeyword.value = keyword
  roomPage.value = 1
  rooms.value = []
  roomTimer = setTimeout(loadRooms, 250)
}
const loadMoreRooms = () => {
  if (roomsLoading.value || rooms.value.length >= roomsTotal.value) return
  roomPage.value = Math.floor(rooms.value.length / 50) + 1
  loadRooms()
}
onBeforeUnmount(() => { ++roomRequest; clearTimeout(roomTimer) })

// 房态看板、房间详情、工作台会带 status / keyword / room_id 跳过来，这里负责接住
const queryId = (value) => {
  const parsed = Number(Array.isArray(value) ? value[0] : value)
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null
}
const queryText = (value) => String((Array.isArray(value) ? value[0] : value) ?? '')
const filtersFromRoute = () => ({
  status: queryText(route.query.status),
  keyword: queryText(route.query.keyword),
  room_id: queryId(route.query.room_id),
})
const { items, total, summary, loading, loaded, error, query, load, reload } = useListPage(listRepairs, { category: null, courtyard_id: null, ...filtersFromRoute() })
watch(() => [route.query.status, route.query.keyword, route.query.room_id], () => {
  const next = filtersFromRoute()
  if (next.status === query.status && next.keyword === query.keyword && next.room_id === query.room_id) return
  Object.assign(query, next)
  reload()
})
const roomFilterLabel = computed(() => items.value.find((row) => row.room_id === query.room_id)?.room_no || `编号 ${query.room_id}`)
const clearRoomFilter = () => { query.room_id = null; reload() }
// 与账单页同一口径：计数没加载返回 undefined（不画徽标），加载了就显示数字，0 也显示（D-14）
const tabCount = (key) => {
  const counts = summary.value.status_counts
  if (!counts) return undefined
  if (key === '') return Object.values(counts).reduce((sum, count) => sum + count, 0)
  return counts[key] ?? 0
}
const resetFilters = () => { query.status = ''; query.category = null; query.courtyard_id = null; query.keyword = ''; query.room_id = null; reload() }
const costBearerLabel = (value) => REPAIR_BEARER[value] || value || '—'
const columns = [
  { key: 'order_no', label: '工单号', width: '140px' }, { key: 'room', label: '房间 / 租客', width: '210px' },
  { key: 'category', label: '分类', width: '90px' }, { key: 'title', label: '问题', width: '190px' },
  { key: 'handler', label: '处理人', width: '125px' }, { key: 'cost', label: '费用', align: 'right', width: '135px' },
  { key: 'status', label: '状态', width: '100px' }, { key: 'created_at', label: '登记时间', width: '120px' }, { key: 'actions', label: '操作', align: 'right', width: '145px' },
]

const createVisible = ref(false)
const creating = ref(false)
const createForm = reactive({ room_id: null, category: 'other', title: '', description: '', reporter: '' })
// 看板：三列各取一次（后端只给合并后的 open_count，分开计数只能各自请求）
const viewMode = ref('list')
const boardCols = [
  { key: 'pending', label: '待受理', dot: 'kdot--amber' },
  { key: 'processing', label: '处理中', dot: 'kdot--blue' },
  { key: 'done', label: '已完成', dot: 'kdot--green' },
]
const board = reactive({
  pending: { rows: [], total: 0, loading: false },
  processing: { rows: [], total: 0, loading: false },
  done: { rows: [], total: 0, loading: false },
})

async function openBoard() {
  viewMode.value = 'board'
  const keys = ['pending', 'processing', 'done']
  await Promise.all(keys.map(async (key) => {
    board[key].loading = true
    try {
      const res = await listRepairs({ status: key, page: 1, page_size: 8 })
      board[key].rows = res?.items || []
      board[key].total = res?.total ?? board[key].rows.length
    } catch {
      board[key].rows = []
      board[key].total = 0
    } finally {
      board[key].loading = false
    }
  }))
}

const openCreate = async () => {
  if (creating.value) return
  Object.assign(createForm, { room_id: null, category: 'other', title: '', description: '', reporter: '' })
  createVisible.value = true
  roomPage.value = 1
  roomKeyword.value = ''
  rooms.value = []
  await loadRooms()
}
const submitCreate = async () => {
  if (creating.value) return
  if (!createForm.room_id) return notify.warning('请选择房间')
  if (!createForm.title.trim()) return notify.warning('请填写问题摘要')
  creating.value = true
  try {
    await createRepair({ ...createForm, reporter: createForm.reporter || undefined })
    notify.success('已登记')
    createVisible.value = false
    reload()
    window.dispatchEvent(new CustomEvent('app:repairs-changed'))
  } finally { creating.value = false }
}

const handleVisible = ref(false)
const saving = ref(false)
const current = ref(null)
const handleForm = reactive({ status: 'processing', handler_name: '', cost: 0, cost_bearer: 'landlord', result: '' })
const CLOSED_STATUSES = ['done', 'cancelled']
const isClosed = computed(() => CLOSED_STATUSES.includes(current.value?.status))
const willBill = computed(() => !isClosed.value && handleForm.status === 'done' && handleForm.cost_bearer === 'tenant' && handleForm.cost > 0 && !current.value?.bill_id && !!current.value?.lease_id)
const billBlocked = computed(() => !isClosed.value && handleForm.status === 'done' && handleForm.cost_bearer === 'tenant' && handleForm.cost > 0 && !current.value?.bill_id && !current.value?.lease_id)
// 已结束的工单只有用户明确选了「待受理/处理中」才算重开；默认保持原状态，保存不会悄悄重开
const reopening = computed(() => isClosed.value && !CLOSED_STATUSES.includes(handleForm.status))
const openHandle = (row) => {
  if (saving.value) return
  current.value = row
  // 待受理的工单打开即视为开始处理；已结束的保留原状态
  Object.assign(handleForm, { status: row.status === 'pending' ? 'processing' : row.status, handler_name: row.handler_name || '', cost: Number(row.cost) || 0, cost_bearer: row.cost_bearer || 'landlord', result: row.result || '' })
  handleVisible.value = true
}
const submitHandle = async () => {
  if (saving.value || !current.value) return
  if (isClosed.value && !reopening.value) return notify.info('工单已结束，如需修改请先选择重新打开')
  if (handleForm.status === 'done' && !handleForm.result.trim()) return notify.warning('完成工单请填写处理结果')
  if (reopening.value) {
    const label = REPAIR_STATUS[handleForm.status]?.label || handleForm.status
    const accepted = await confirmAction(`确定重新打开工单 ${current.value.order_no} 吗？工单将回到「${label}」状态。`, { title: '重新打开工单', confirmLabel: '重新打开', tone: 'warning' })
    if (!accepted) return
  }
  const statusChanged = handleForm.status !== current.value.status
  saving.value = true
  try {
    await updateRepair(current.value.id, { ...handleForm, status: statusChanged ? handleForm.status : undefined, cost: handleForm.cost ?? 0 })
    notify.success('已保存')
    handleVisible.value = false
    load()
    window.dispatchEvent(new CustomEvent('app:repairs-changed'))
  } finally { saving.value = false }
}
const remove = async (row) => {
  const accepted = await confirmAction(`确定删除工单 ${row.order_no} 吗？`, { title: '删除确认', confirmLabel: '删除', tone: 'danger' })
  if (!accepted) return
  await deleteRepair(row.id)
  notify.success('已删除')
  load()
  window.dispatchEvent(new CustomEvent('app:repairs-changed'))
}

onMounted(() => meta.ensure())
defineExpose({ items, total, summary, loading, loaded, error, query, load, reload, rooms, roomsLoading, roomsError, roomsTotal, roomPage, roomKeyword, loadRooms, searchRooms, loadMoreRooms, openCreate, createVisible, creating, createForm, submitCreate, openHandle, handleVisible, current, handleForm, saving, willBill, billBlocked, isClosed, reopening, submitHandle, remove, clearRoomFilter })
</script>

<style scoped>
.view-bar { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); flex-wrap: wrap; }
.view-switch { display: inline-flex; gap: var(--sp-0); padding: var(--sp-05); border-radius: var(--radius-control); background: var(--fill); }
.view-switch button { height: 30px; padding: var(--sp-0) var(--sp-15); border: 0; border-radius: var(--radius-sm); background: transparent; font-size: var(--fs-sm); color: var(--text-secondary); }
.view-switch button.active { background: var(--card); color: var(--text-title); font-weight: 650; box-shadow: var(--shadow-hover); }

.kanban { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--sp-2); align-items: start; }
.kanban-col { background: var(--card); border: 1px solid var(--line); border-radius: var(--radius); overflow: hidden; }
.kanban-head { display: flex; align-items: center; gap: var(--sp-1); padding: var(--sp-15) var(--sp-2); border-bottom: 1px solid var(--line-soft); }
.kanban-head h3 { font-size: var(--fs-sm); font-weight: 650; }
.kcount { margin-inline-start: auto; padding: var(--sp-0) var(--sp-05); border-radius: var(--radius-xs); background: var(--fill); color: var(--text-secondary); font-size: var(--fs-2xs); font-variant-numeric: tabular-nums; }
.kdot { width: 7px; height: 7px; border-radius: 50%; flex: none; }
.kdot--amber { background: var(--warning); }
.kdot--blue { background: var(--info); }
.kdot--green { background: var(--success); }
.kcard { display: flex; flex-direction: column; gap: var(--sp-05); width: 100%; padding: var(--sp-15) var(--sp-2); border: 0; border-top: 1px solid var(--line-soft); background: var(--card); text-align: start; cursor: pointer; }
.kcard:first-of-type { border-top: 0; }
.kcard:hover { background: var(--fill); }
.kcard-top { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-1); }
.kcard-no { font-size: var(--fs-2xs); color: var(--text-muted); font-variant-numeric: tabular-nums; }
.kcard-cost { font-size: var(--fs-xs); font-weight: 650; font-variant-numeric: tabular-nums; }
.kcard-title { font-size: var(--fs-sm); font-weight: 500; color: var(--text-title); }
.kcard-meta { font-size: var(--fs-2xs); color: var(--text-muted); }
.kanban-empty { padding: var(--sp-2); font-size: var(--fs-xs); color: var(--text-muted); }
@media (max-width: 1023px) { .kanban { grid-template-columns: minmax(0, 1fr); } }
</style>
<style scoped>
.filter-bar { display: grid; grid-template-columns: minmax(150px, 1fr) minmax(150px, 1fr) minmax(220px, 1.5fr) auto; align-items: end; gap: var(--sp-15); padding: var(--sp-2) var(--sp-25); }
.keyword-field { min-width: 0; }
.filter-actions, .row-actions { display: flex; align-items: center; gap: var(--sp-05); }
.filter-actions { justify-content: flex-end; }
.room-cell, .cost-cell { display: flex; flex-direction: column; gap: var(--sp-05); }
.order-no, .problem-title { color: var(--text-title); }
.category-chip { display: inline-flex; width: fit-content; padding: var(--sp-05) var(--sp-1); border-radius: 999px; background: var(--fill); color: var(--text-secondary); font-size: var(--fs-xs); }
.mobile-card-main { display: flex; width: 100%; flex-direction: column; gap: var(--sp-1); padding: 0; border: 0; background: transparent; color: inherit; text-align: left; cursor: pointer; }
.mobile-card-main:focus-visible { outline: 2px solid var(--primary-ink); outline-offset: 3px; }
.mobile-card-actions { display: inline-flex; align-items: center; gap: var(--sp-1); }
.mobile-card-foot > .text-muted { min-width: 0; overflow-wrap: anywhere; }
.room-picker { display: flex; flex-direction: column; gap: var(--sp-1); }
.room-options { display: flex; max-height: 240px; flex-direction: column; overflow: auto; border: 1px solid var(--border); border-radius: var(--radius-control); }
.room-options button { display: flex; align-items: center; gap: var(--sp-1); min-height: var(--control-height); padding: 0 var(--sp-1); border: 0; border-bottom: 1px solid var(--line-soft); background: var(--card); color: var(--text-body); text-align: left; cursor: pointer; }
.room-options button:last-child { border-bottom: 0; }
.room-options button:hover, .room-options button.selected { background: var(--primary-light); color: var(--primary-ink); }
.picker-state { padding: var(--sp-1); color: var(--text-muted); font-size: var(--fs-xs); }
.picker-state.error { color: var(--danger); }
.picker-more { display: flex; justify-content: center; }
.repair-summary { padding: var(--sp-15); border: 1px solid var(--line); border-radius: var(--radius-control); background: var(--fill); }
.summary-line, .mobile-card-head, .mobile-card-foot { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-1); }
.repair-summary h3 { margin: var(--sp-1) 0 var(--sp-05); color: var(--text-title); font-size: var(--fs-md); }
.repair-summary p { margin: 0; color: var(--text-secondary); line-height: 1.6; }
.repair-summary small { display: block; margin-top: var(--sp-1); color: var(--text-muted); }
.bill-note { margin-top: var(--sp-1); padding: var(--sp-1); border-radius: var(--radius-control); background: var(--success-soft); color: var(--success); font-size: var(--fs-xs); line-height: 1.6; }
.radio-grid { display: flex; flex-wrap: wrap; gap: var(--sp-1); }
.radio-grid label { display: inline-flex; align-items: center; gap: var(--sp-05); min-height: var(--control-height); padding: 0 var(--sp-1); border: 1px solid var(--border); border-radius: var(--radius-control); color: var(--text-secondary); cursor: pointer; }
.radio-grid label.selected { border-color: var(--primary-ink); background: var(--primary-light); color: var(--primary-ink); }
.radio-grid label.disabled { cursor: not-allowed; opacity: .55; }
.radio-grid input { accent-color: var(--primary-ink); }
.form-hint { color: var(--text-muted); font-size: var(--fs-xs); line-height: 1.6; }
@media (max-width: 900px) { .filter-bar { grid-template-columns: 1fr 1fr; } .keyword-field { grid-column: span 2; } .filter-actions { justify-content: flex-start; } }
@media (max-width: 767px) { .filter-bar { grid-template-columns: 1fr; padding: var(--sp-2); } .keyword-field { grid-column: auto; } .list-footer { align-items: flex-start; flex-direction: column; } }
</style>
