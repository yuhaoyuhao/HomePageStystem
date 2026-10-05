<template>
  <div class="rooms-page">
    <PageHeader title="院落与房间" description="按照院落维护房间档案、定价与水电单价">
      <template #actions>
        <UButton color="primary" icon="i-lucide-plus" @click="openCourtyardDialog()">新增院落</UButton>
      </template>
    </PageHeader>

    <div ref="cyScroller" class="courtyard-grid" aria-label="院落列表">
      <article
        v-for="courtyard in courtyards"
        :key="courtyard.id"
        class="courtyard-card"
        :class="{ active: currentCourtyard === courtyard.id }"
      >
        <div class="courtyard-card-header">
          <button type="button" class="courtyard-card-title-button" :aria-pressed="currentCourtyard === courtyard.id" @click="currentCourtyard = courtyard.id">
            <span class="courtyard-card-title">
              <span class="courtyard-icon"><UIcon name="i-lucide-house" /></span>
              <strong :title="courtyard.name">{{ courtyard.name }}</strong>
              <span class="room-count num">{{ cyStats(courtyard.id).total }} 间</span>
            </span>
          </button>
          <div class="courtyard-card-actions" @click.stop @keydown.stop>
            <UButton color="neutral" variant="ghost" icon="i-lucide-pencil" aria-label="编辑院落" @click="openCourtyardDialog(courtyard)" />
            <UButton v-if="isAdmin" color="error" variant="ghost" icon="i-lucide-trash-2" aria-label="删除院落" @click="removeCourtyard(courtyard)" />
          </div>
        </div>
        <button type="button" class="courtyard-card-details" @click="currentCourtyard = courtyard.id">
          <span class="courtyard-address" :title="courtyard.address"><UIcon name="i-lucide-map-pin" />{{ courtyard.address }}</span>
          <span class="courtyard-prices" :title="`电价 ${money(courtyard.electric_price)} /度 · 水费按人每月计`"><UIcon name="i-lucide-zap" />电价 <span class="num">{{ money(courtyard.electric_price) }}</span>/度 · 水费按人计</span>
          <span class="courtyard-stats">
            <span v-for="stat in cyStats(courtyard.id).lines" :key="stat.label"><StateMarker :color="stat.color" />{{ stat.label }} {{ stat.count }}</span>
            <span v-if="!cyStats(courtyard.id).total" class="text-muted">暂无房间</span>
          </span>
        </button>
      </article>
      <button type="button" class="courtyard-card courtyard-add" @click="openCourtyardDialog()">
        <UIcon name="i-lucide-plus" />
        <span>新增院落</span>
      </button>
    </div>

    <LoadState
      :error="loadError"
      :loading="loading"
      :empty="!courtyards.length || !current"
      error-description="房间数据加载失败，请检查网络后重试"
      :empty-description="courtyards.length ? '该院落下暂无房间，点击右上角新增' : '请先新增院落'"
      @retry="loadRooms"
    />
    <template v-if="!loading && !loadError && courtyards.length && current">
      <div class="manage-layout">
        <section class="page-card room-panel">
          <div class="panel-header">
            <div>
              <h2>{{ current?.name || '房间列表' }}</h2>
              <p class="text-muted num">{{ roomsSummary }}</p>
            </div>
            <div class="actions">
              <UFormField label="搜索房间" name="room-keyword" class="room-keyword-field">
                <UInput v-model="roomKeyword" icon="i-lucide-search" placeholder="房号或租客" class="room-keyword" />
              </UFormField>
              <USelect v-model="roomStatus" :items="roomStatusOptions" value-key="value" class="room-status-select" aria-label="房间状态" />
              <UButton color="primary" icon="i-lucide-plus" @click="openRoomDialog()">新增房间</UButton>
            </div>
          </div>

          <DataTable
            :rows="rooms"
            :columns="roomColumns"
            :loading="loading"
            :empty-label="current ? '该院落下暂无符合条件的房间' : '请先选择或新增院落'"
            selectable
            @select="viewRoom"
          >
            <template #room_no="{ row }"><RoomCode :code="row.room_no" :title="`查看 ${row.room_no}`" /></template>
            <template #status="{ row }"><StatusBadge :map="ROOM_STATUS" :status="row.status" /></template>
            <template #rent_price="{ row }"><AmountValue :value="row.rent_price" strong /></template>
            <template #area="{ row }"><span class="num">{{ row.area ? `${row.area} m²` : '—' }}</span></template>
            <template #tenant="{ row }">
              <template v-if="row.current_lease">
                <span :title="row.current_lease.tenant_name || '—'">{{ row.current_lease.tenant_name || '—' }}</span>
                <span class="table-sub num">{{ row.current_lease.end_date }} 到期</span>
              </template>
              <span v-else class="text-muted">—</span>
            </template>
            <template #facilities="{ row }">
              <span v-if="row.facilities?.length" class="facility-list" :title="row.facilities.join(' · ')">{{ row.facilities.slice(0, 3).join(' · ') }}<template v-if="row.facilities.length > 3"> +{{ row.facilities.length - 3 }}</template></span>
              <span v-else class="text-muted">—</span>
            </template>
            <template #actions="{ row }">
              <div class="row-actions" @click.stop>
                <UButton color="primary" variant="ghost" @click="viewRoom(row)">详情</UButton>
                <UButton color="neutral" variant="ghost" @click="openRoomDialog(row)">编辑</UButton>
                <UButton v-if="['rented', 'booked'].includes(row.status) && row.current_lease" color="warning" variant="ghost" @click="router.push(`/leases/${row.current_lease.id}`)">办退租</UButton>
                <UDropdownMenu v-else :items="roomMenuItems(row)" :content="{ side: 'bottom', align: 'end', collisionPadding: 8 }">
                  <UButton color="neutral" variant="ghost" icon="i-lucide-ellipsis-vertical" aria-label="更多操作" />
                </UDropdownMenu>
              </div>
            </template>
          </DataTable>

          <ListPagination v-if="roomTotal > roomPageSize" v-model:page="roomPage" v-model:page-size="roomPageSizeModel" :total="roomTotal" @change="onPageChange" />
        </section>

        <aside v-if="current" class="context-panel">
          <div class="panel-header">
            <div><h2>院落设置</h2><p class="text-muted">当前院落的默认参数</p></div>
            <UButton color="primary" variant="ghost" icon="i-lucide-pencil" @click="openCourtyardDialog(current)">编辑</UButton>
          </div>
          <dl class="detail-list">
            <div class="detail-row"><dt>院落名称</dt><dd>{{ current.name }}</dd></div>
            <div class="detail-row"><dt>院落地址</dt><dd>{{ current.address }}</dd></div>
            <div class="detail-row"><dt>水费</dt><dd>按大人、小孩数每月计，单价见系统设置</dd></div>
            <div class="detail-row"><dt>默认电价</dt><dd class="num">{{ money(current.electric_price) }} / 度</dd></div>
            <div class="detail-row"><dt>房间总数</dt><dd class="num">{{ roomTotal }} 间</dd></div>
          </dl>
          <p class="context-note"><UIcon name="i-lucide-info" />房间电价可覆盖院落默认值</p>
        </aside>
      </div>
    </template>

    <DialogPanel v-model="cyVisible" :title="cyForm.id ? '编辑院落' : '新增院落'" description="院落默认电价会用于未单独覆盖的房间；水费按人每月计，单价见系统设置" :busy="saving">
      <div class="form-stack">
        <UFormField label="院落名称" required><UInput v-model="cyForm.name" placeholder="如：幸福小院" /></UFormField>
        <UFormField label="院落地址" required><UInput v-model="cyForm.address" placeholder="请输入地址" /></UFormField>
        <div class="form-grid">
          <!-- 水价（元/吨）已是历史字段：水费改为按人每月计，不再展示/编辑；cyForm 仍原样带回旧值，避免整表 PUT 把它重置 -->
          <UFormField label="电价（元/度）"><UInputNumber v-model="cyForm.electric_price" :min="0" :max="meta.limits.moneyMax" :step="0.1" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" /></UFormField>
        </div>
        <UFormField label="备注"><UTextarea v-model="cyForm.remark" :rows="3" /></UFormField>
      </div>
      <template #footer>
        <UButton color="neutral" variant="outline" :disabled="saving" @click="cyVisible = false">取消</UButton>
        <UButton color="primary" :loading="saving" @click="saveCourtyard">保存</UButton>
      </template>
    </DialogPanel>

    <DialogPanel v-model="roomVisible" :title="roomForm.id ? '编辑房间' : '新增房间'" description="房间电价为空时沿用所属院落默认电价" :busy="saving" width="720px">
      <div class="form-stack">
        <div class="form-grid">
          <UFormField label="所属院落" required><USelect v-model="roomForm.courtyard_id" :items="courtyardOptions" value-key="value" /></UFormField>
          <UFormField label="房间号" required><UInput v-model="roomForm.room_no" placeholder="如 A101" /></UFormField>
          <UFormField label="月租（元）" required><UInputNumber v-model="roomForm.rent_price" :min="0" :max="meta.limits.moneyMax" :step="50" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" /></UFormField>
          <UFormField label="面积（m²）"><UInputNumber v-model="roomForm.area" :min="0" :max="meta.limits.areaMax" :step="0.1" :step-snapping="false" :format-options="{ maximumFractionDigits: 2 }" /></UFormField>
          <!-- 水价覆盖已是历史字段，不再展示/编辑；roomForm 仍原样带回旧值 -->
          <UFormField label="电价覆盖"><UInputNumber v-model="roomForm.electric_price" :min="0" :max="meta.limits.moneyMax" :step="0.1" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" placeholder="默认院落价" /></UFormField>
        </div>
        <UFormField label="设施"><USelectMenu v-model="roomForm.facilities" :items="facilityOptions" multiple placeholder="选择设施" /></UFormField>
        <UFormField label="备注"><UTextarea v-model="roomForm.remark" :rows="3" /></UFormField>
      </div>
      <template #footer>
        <UButton color="neutral" variant="outline" :disabled="saving" @click="roomVisible = false">取消</UButton>
        <UButton color="primary" :loading="saving" @click="saveRoom">保存</UButton>
      </template>
    </DialogPanel>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { createCourtyard, updateCourtyard, deleteCourtyard, getRoomBoard, createRoom, updateRoom, deleteRoom, setRoomStatus } from '../api'
import { money, ROOM_STATUS } from '../utils/format'
import { useUserStore } from '../stores/user'
import { useMetaStore } from '../stores/meta'
import { notify, confirmAction } from '../services/feedback'
import PageHeader from '../components/ui/PageHeader.vue'
import DataTable from '../components/ui/DataTable.vue'
import DialogPanel from '../components/ui/DialogPanel.vue'
import ListPagination from '../components/ui/ListPagination.vue'
import LoadState from '../components/ui/LoadState.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import StatusBadge from '../components/ui/StatusBadge.vue'
import RoomCode from '../components/ui/RoomCode.vue'
import StateMarker from '../components/ui/StateMarker.vue'

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()
const isAdmin = computed(() => userStore.isAdmin)
const meta = useMetaStore()
const courtyards = computed(() => meta.courtyards)
const roomsAll = ref([])
const currentCourtyard = ref(null)
const loading = ref(false)
const loadError = ref(null)
const saving = ref(false)
const roomKeyword = ref('')
const roomStatus = ref('all')
const cyScroller = ref(null)

const current = computed(() => courtyards.value.find((courtyard) => courtyard.id === currentCourtyard.value))
const facilityOptions = ['独立卫浴', '空调', '洗衣机', '床', '衣柜', '暖气', '宽带', '电磁炉', '冰箱', '阳台']
const courtyardOptions = computed(() => courtyards.value.map((courtyard) => ({ label: courtyard.name, value: courtyard.id })))
const roomStatusOptions = computed(() => [{ label: '全部状态', value: 'all' }, ...Object.entries(ROOM_STATUS).map(([value, entry]) => ({ label: entry.label, value }))])

const roomPageSize = 20
const roomPageSizeModel = ref(roomPageSize)
const roomPage = ref(1)
const courtyardRooms = computed(() => roomsAll.value.filter((room) => room.courtyard_id === currentCourtyard.value))
const filteredCourtyardRooms = computed(() => courtyardRooms.value.filter((room) => {
  if (roomStatus.value !== 'all' && room.status !== roomStatus.value) return false
  const keyword = roomKeyword.value.trim().toLowerCase()
  if (!keyword) return true
  return [room.room_no, room.current_lease?.tenant_name, room.current_lease?.tenant_phone].some((value) => String(value || '').toLowerCase().includes(keyword))
}))
const roomTotal = computed(() => filteredCourtyardRooms.value.length)
const rooms = computed(() => filteredCourtyardRooms.value.slice((roomPage.value - 1) * roomPageSizeModel.value, roomPage.value * roomPageSizeModel.value))

const STATUS_ORDER = ['rented', 'booked', 'repairing', 'vacant', 'disabled']
const cyStats = (courtyardId) => {
  const list = roomsAll.value.filter((room) => room.courtyard_id === courtyardId)
  const lines = STATUS_ORDER.map((status) => ({ label: ROOM_STATUS[status]?.label || status, color: ROOM_STATUS[status]?.color, count: list.filter((room) => room.status === status).length })).filter((stat) => stat.count > 0)
  return { total: list.length, lines }
}
const roomsSummary = computed(() => {
  const stats = cyStats(currentCourtyard.value)
  if (!stats.total) return current.value ? '暂无房间' : ''
  return `共 ${stats.total} 间 · ${stats.lines.map((stat) => `${stat.label} ${stat.count}`).join(' / ')}`
})

const selectCourtyardFromQuery = () => {
  const rawId = route.query?.courtyard_id
  if (rawId !== undefined && rawId !== null && rawId !== '') {
    const targetId = Number(rawId)
    if (Number.isFinite(targetId) && courtyards.value.some((courtyard) => courtyard.id === targetId)) {
      currentCourtyard.value = targetId
      return
    }
  }
  if (!currentCourtyard.value && courtyards.value.length) currentCourtyard.value = courtyards.value[0].id
}

const roomColumns = [
  { key: 'room_no', label: '房间号', width: '110px' },
  { key: 'status', label: '状态', width: '112px' },
  { key: 'rent_price', label: '月租（元）', align: 'right', width: '120px' },
  { key: 'area', label: '面积', align: 'right', width: '100px' },
  { key: 'tenant', label: '在租租客', width: '190px' },
  { key: 'facilities', label: '设施' },
  { key: 'actions', label: '操作', width: '190px', align: 'right' },
]

watch(currentCourtyard, async () => {
  roomPage.value = 1
  await nextTick()
  cyScroller.value?.querySelector('.courtyard-card.active')?.scrollIntoView({ behavior: 'smooth', inline: 'nearest', block: 'nearest' })
})
watch([roomKeyword, roomStatus], () => { roomPage.value = 1 })

const loadCourtyards = async () => {
  await meta.refreshCourtyards()
  selectCourtyardFromQuery()
  if (courtyards.value.length && !courtyards.value.some((courtyard) => courtyard.id === currentCourtyard.value)) currentCourtyard.value = courtyards.value[0].id
  await loadRooms()
}

let roomsVersion = 0
const loadRooms = async () => {
  const version = ++roomsVersion
  loading.value = true
  loadError.value = null
  try {
    const data = await getRoomBoard()
    if (version !== roomsVersion) return
    roomsAll.value = (data.courtyards || []).flatMap((courtyard) => courtyard.rooms || [])
    roomPage.value = Math.min(roomPage.value, Math.max(1, Math.ceil(roomTotal.value / roomPageSizeModel.value)))
  } catch (error) {
    if (version === roomsVersion) loadError.value = error
  } finally {
    if (version === roomsVersion) loading.value = false
  }
}

const onPageChange = ({ page, pageSize } = {}) => {
  if (page) roomPage.value = page
  if (pageSize) roomPageSizeModel.value = pageSize
}
const viewRoom = (room) => router.push(`/rooms/${room.id}`)

const cyVisible = ref(false)
const cyForm = reactive({ id: null, name: '', address: '', water_price: 5, electric_price: 1.5, remark: '' })
const openCourtyardDialog = (courtyard) => {
  Object.assign(cyForm, courtyard ? { id: courtyard.id, name: courtyard.name, address: courtyard.address, water_price: courtyard.water_price, electric_price: courtyard.electric_price, remark: courtyard.remark || '' } : { id: null, name: '', address: '', water_price: 5, electric_price: 1.5, remark: '' })
  cyVisible.value = true
}
const saveCourtyard = async () => {
  if (saving.value) return
  if (!cyForm.name || !cyForm.address) return notify.warning('请填写名称和地址')
  saving.value = true
  try {
    if (cyForm.id) await updateCourtyard(cyForm.id, { ...cyForm })
    else await createCourtyard({ ...cyForm })
    notify.success('已保存')
    cyVisible.value = false
    await loadCourtyards()
  } finally {
    saving.value = false
  }
}
const removeCourtyard = async (courtyard) => {
  if (!await confirmAction(`确定删除院落「${courtyard.name}」吗？`, { title: '删除确认', tone: 'warning', confirmLabel: '删除' })) return
  await deleteCourtyard(courtyard.id)
  notify.success('已删除')
  currentCourtyard.value = null
  await loadCourtyards()
}

const roomVisible = ref(false)
const emptyRoom = () => ({ id: null, courtyard_id: currentCourtyard.value, room_no: '', rent_price: 1000, area: null, facilities: [], water_price: null, electric_price: null, remark: '' })
const roomForm = reactive(emptyRoom())
const openRoomDialog = (room) => {
  Object.assign(roomForm, room ? { id: room.id, courtyard_id: room.courtyard_id, room_no: room.room_no, rent_price: room.rent_price, area: room.area, facilities: room.facilities || [], water_price: room.water_price, electric_price: room.electric_price, remark: room.remark || '' } : emptyRoom())
  roomVisible.value = true
}
const saveRoom = async () => {
  if (saving.value) return
  if (!roomForm.room_no) return notify.warning('请填写房间号')
  saving.value = true
  try {
    if (roomForm.id) await updateRoom(roomForm.id, { ...roomForm })
    else await createRoom({ ...roomForm })
    notify.success('已保存')
    roomVisible.value = false
    await loadRooms()
  } finally {
    saving.value = false
  }
}
const removeRoom = async (room) => {
  if (!await confirmAction(`确定删除房间「${room.room_no}」吗？`, { title: '删除确认', tone: 'warning', confirmLabel: '删除' })) return
  await deleteRoom(room.id)
  notify.success('已删除')
  await loadRooms()
}
const canDelete = (room) => (room.lease_count ?? 0) === 0
const roomMenuItems = (room) => [[
  ...(room.status !== 'repairing' ? [{ label: '标记维修中', icon: 'i-lucide-wrench', onSelect: () => onRoomMore('repairing', room) }] : []),
  ...(room.status !== 'vacant' ? [{ label: '恢复空置', icon: 'i-lucide-house', onSelect: () => onRoomMore('vacant', room) }] : []),
  ...(room.status !== 'disabled' ? [{ label: '停用', icon: 'i-lucide-circle-pause', onSelect: () => onRoomMore('disabled', room) }] : []),
  ...(isAdmin.value && canDelete(room) ? [{ label: '删除', icon: 'i-lucide-trash-2', color: 'error', onSelect: () => onRoomMore('delete', room) }] : []),
]]
const onRoomMore = async (command, room) => {
  if (command === 'delete') return removeRoom(room)
  try {
    await setRoomStatus(room.id, command)
    notify.success('状态已更新')
    await loadRooms()
  } catch {
    // 请求层已经提示后端错误，避免在点击事件中产生未捕获 rejection。
  }
}

onMounted(async () => {
  try {
    await meta.ensure()
    selectCourtyardFromQuery()
    await loadRooms()
  } catch (error) {
    loadError.value = error
    loading.value = false
  }
})
watch(() => route.query?.courtyard_id, () => {
  if (courtyards.value.length) selectCourtyardFromQuery()
})
</script>

<style scoped>
.courtyard-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--sp-2); margin-bottom: var(--sp-3); }
.courtyard-card { display: flex; min-width: 0; min-height: 164px; flex-direction: column; gap: var(--sp-1); border: 1px solid var(--line); border-radius: var(--radius); background: var(--card); box-shadow: var(--shadow-card); padding: var(--sp-2); color: var(--text-body); text-align: left; transition: border-color 160ms ease, box-shadow 160ms ease, transform 160ms ease; }
.courtyard-card:hover { border-color: var(--primary); box-shadow: var(--shadow-hover); transform: translateY(-1px); }
.courtyard-card.active { border-color: var(--primary); background: var(--primary-light); }
.courtyard-card-header { display: flex; min-width: 0; align-items: flex-start; justify-content: space-between; gap: var(--sp-1); }
.courtyard-card-title-button, .courtyard-card-details { min-width: 0; border: 0; background: transparent; color: inherit; padding: 0; text-align: left; }
.courtyard-card-title-button { flex: 1; cursor: pointer; }
.courtyard-card-details { display: flex; flex: 1; flex-direction: column; align-items: flex-start; gap: var(--sp-1); cursor: pointer; }
.courtyard-card-title { display: flex; width: 100%; min-width: 0; align-items: center; gap: var(--sp-1); color: var(--text-title); font-size: var(--fs-section, var(--fs-md)); }
.courtyard-icon { display: inline-flex; width: 36px; height: 36px; align-items: center; justify-content: center; border-radius: 50%; background: var(--primary-light); color: var(--primary); }
.courtyard-card-title strong { min-width: 0; max-width: 12em; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.room-count { margin-left: auto; color: var(--text-muted); font-size: var(--fs-sm); font-weight: 500; }
.courtyard-address, .courtyard-prices, .courtyard-stats { display: flex; min-width: 0; align-items: center; gap: var(--sp-05); color: var(--text-muted); font-size: var(--fs-sm); }
.courtyard-address, .courtyard-prices { width: 100%; overflow-wrap: anywhere; }
.courtyard-address :deep(.iconify), .courtyard-prices :deep(.iconify) { flex: 0 0 auto; }
.courtyard-prices { flex-wrap: wrap; }
.courtyard-stats { flex-wrap: wrap; column-gap: var(--sp-2); row-gap: var(--sp-1); color: var(--text-body); }
.courtyard-stats > span { display: inline-flex; align-items: center; gap: var(--sp-05); white-space: nowrap; }
.courtyard-add { align-items: center; justify-content: center; border-style: dashed; color: var(--text-muted); }
.courtyard-add:hover { background: var(--primary-light); color: var(--primary); }
.manage-layout { display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: var(--sp-2); align-items: start; }
.room-panel { min-width: 0; }
.panel-header { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--sp-2); margin-bottom: var(--sp-2); }
.panel-header h2 { margin: 0; color: var(--text-title); font-size: var(--fs-section, var(--fs-md)); font-weight: 700; text-wrap: balance; }
.panel-header p { margin: var(--sp-05) 0 0; font-size: var(--fs-sm); }
.panel-header .actions { align-items: center; flex-wrap: wrap; justify-content: flex-end; }
@media (min-width: 768px) {
  .room-panel .panel-header { flex-wrap: wrap; }
  .room-panel .panel-header > div:first-child { flex: 1 1 16rem; min-width: 0; }
  .room-panel .panel-header > .actions { flex: 1 1 24rem; min-width: 0; }
}
.room-keyword-field { width: 220px; }
.room-keyword { width: 100%; }
.room-status-select { width: 128px; }
.table-sub { display: block; color: var(--text-muted); font-size: var(--fs-xs); }
.facility-list { color: var(--text-body); overflow-wrap: anywhere; }
.row-actions { display: inline-flex; min-width: 0; align-items: center; justify-content: flex-end; gap: var(--sp-05); flex-wrap: wrap; }
.context-panel { border: 1px solid var(--line); border-radius: var(--radius); background: var(--card); box-shadow: var(--shadow-card); padding: var(--sp-2); }
.context-panel .panel-header { margin-bottom: var(--sp-1); }
.context-note { display: flex; align-items: flex-start; gap: var(--sp-05); margin: var(--sp-2) 0 0; color: var(--text-muted); font-size: var(--fs-xs); line-height: 1.5; }
.detail-list { margin: 0; }
.detail-row { display: grid; grid-template-columns: 88px minmax(0, 1fr); gap: var(--sp-1); border-top: 1px solid var(--line-soft); padding: var(--sp-1) 0; }
.detail-row dt { color: var(--text-muted); font-size: var(--fs-sm); }
.detail-row dd { min-width: 0; margin: 0; color: var(--text-body); font-size: var(--fs-sm); text-align: right; overflow-wrap: anywhere; }
.form-stack { display: grid; gap: var(--sp-2); }
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--sp-2); }

@media (max-width: 1100px) {
  .courtyard-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .manage-layout { grid-template-columns: 1fr; }
}
@media (max-width: 720px) {
  .courtyard-grid { grid-template-columns: 1fr; }
  .panel-header { flex-direction: column; }
  .panel-header .actions { width: 100%; justify-content: stretch; }
  .room-keyword-field { width: 100%; }
  .room-status-select { flex: 1; }
  .form-grid { grid-template-columns: 1fr; }
}
</style>
