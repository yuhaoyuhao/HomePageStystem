<template>
  <div class="room-board-page">
    <PageHeader title="房态看板" description="按院落查看入住、空置与即将到期房间">
      <template #actions>
        <div class="actions">
          <UButton color="primary" icon="i-lucide-plus" @click="router.push('/leases/create')">新签合同</UButton>
          <UButton color="neutral" variant="outline" icon="i-lucide-house" @click="goManageRooms">管理房间</UButton>
        </div>
      </template>
    </PageHeader>

    <LoadState
      :error="loadError"
      :loading="loading"
      :empty="!courtyards.length"
      error-description="房态数据加载失败，请检查网络后重试"
      empty-description="暂无院落，请先新增院落"
      @retry="load"
    >
      <template #empty-illustration><img class="courtyard-empty-art" src="/login-courtyard.webp" alt="" width="1200" height="800" /></template>
    </LoadState>
    <template v-if="!loading && !loadError && courtyards.length">
      <section class="page-card filter-bar board-filters" aria-label="房态筛选">
        <span class="filter-label">院落</span>
        <USelect
          v-model="selectedCourtyard"
          :items="courtyardOptions"
          value-key="value"
          class="courtyard-select"
          aria-label="选择院落"
        />
        <FilterTabs v-model="filterStatus" :items="statusTabs" class="board-status-tabs" />
        <UFormField label="搜索房间" name="room-search" class="room-search-field">
          <UInput v-model="keyword" icon="i-lucide-search" placeholder="房号或租客" class="room-search" />
        </UFormField>
      </section>

      <section v-for="courtyard in visibleCourtyards" :key="courtyard.id" class="courtyard-section">
        <div class="courtyard-heading">
          <h2 class="courtyard-heading-title">
            <button
              type="button"
              class="courtyard-title"
              :title="courtyard.name"
              :aria-expanded="!collapsed[courtyard.id]"
              @click="toggleCourtyard(courtyard.id)"
            >
              <UIcon :name="collapsed[courtyard.id] ? 'i-lucide-chevron-right' : 'i-lucide-chevron-down'" />
              <span class="courtyard-heading-mark"><CourtyardMark /></span>
              <span>{{ courtyard.name }}</span>
            </button>
          </h2>
          <span class="courtyard-summary" :class="{ 'has-vacant': (courtyard.status_count?.vacant || 0) > 0 }">共 {{ courtyard.rooms.length }} 间 · 在租 {{ courtyard.status_count?.rented || 0 }} · 空置 {{ courtyard.status_count?.vacant || 0 }} 间<span v-if="filterStatus || normalizedKeyword"> · 当前显示 {{ filteredRooms(courtyard).length }} 间</span></span>
        </div>

        <div v-if="!collapsed[courtyard.id]" class="room-grid">
          <article v-for="room in filteredRooms(courtyard)" :key="room.id" class="room-card">
            <!-- button 里只放 span（只允许短语内容，D-23）；不设 aria-label，读屏能读到卡内的状态、租客与到期信息 -->
            <button type="button" class="room-card-main" @click="router.push(`/rooms/${room.id}`)">
              <span class="room-card-head">
                <RoomCode :code="room.room_no" />
                <StatusBadge :map="ROOM_STATUS" :status="room.status" />
              </span>

              <template v-if="room.current_lease">
                <span class="room-tenant">
                  <strong :title="room.current_lease.tenant_name || '未命名租客'">{{ room.current_lease.tenant_name || '未命名租客' }}</strong>
                  <span v-if="room.current_lease.tenant_phone" class="text-muted">{{ room.current_lease.tenant_phone }}</span>
                </span>
                <span v-if="room.current_lease.expired" class="room-alert text-danger">
                  <UIcon name="i-lucide-circle-alert" />
                  合同已于 {{ room.current_lease.end_date }} 到期，请办理退租或续约
                </span>
                <span v-else class="room-lease-line">
                  <span>到期</span>
                  <strong>
                    <span class="lease-end-date">{{ room.current_lease.end_date }}</span>
                    <span v-if="daysLeft(room) !== null" class="lease-days-left">剩余 {{ daysLeft(room) }} 天</span>
                  </strong>
                </span>
              </template>
              <!-- 不再写「干净整洁，随时可安排看房」：系统并不知道房间的卫生状况（C-16）；有备注就显示备注 -->
              <template v-else-if="room.status === 'vacant'">
                <span class="vacant-copy">可立即出租</span>
                <span v-if="room.remark" class="text-muted">{{ room.remark }}</span>
              </template>
              <template v-else>
                <span class="vacant-copy">{{ ROOM_STATUS[room.status]?.label || room.status }}</span>
                <span class="text-muted">{{ room.remark || '暂无补充说明' }}</span>
              </template>

              <span class="room-divider" />
              <span class="room-metrics">
                <span>月租</span>
                <AmountValue :value="room.current_lease?.rent_price ?? room.rent_price" strong />
                <span v-if="room.area" class="room-area">{{ room.area }} m²</span>
              </span>
            </button>

            <div class="room-card-actions" @click.stop>
              <template v-if="room.current_lease">
                <UButton color="neutral" variant="ghost" icon="i-lucide-file-text" @click="goLease(room)">看合同</UButton>
                <UButton color="primary" icon="i-lucide-circle-dollar-sign" @click="collectRoom = room">收租</UButton>
              </template>
              <UButton v-else-if="room.status === 'vacant'" color="primary" variant="solid" icon="i-lucide-house" @click="rentThis(room)">立即出租</UButton>
              <UButton v-else-if="room.status === 'repairing'" color="neutral" variant="outline" icon="i-lucide-wrench" @click="router.push({ path: '/repairs', query: { room_id: room.id } })">查看工单</UButton>
              <UButton v-else color="neutral" variant="outline" icon="i-lucide-file-text" @click="router.push(`/rooms/${room.id}`)">房间详情</UButton>
            </div>
          </article>

          <div v-if="!filteredRooms(courtyard).length" class="board-empty"><img class="courtyard-empty-art" src="/login-courtyard.webp" alt="" width="1200" height="800" /><p>该筛选条件下没有房间</p></div>
        </div>
      </section>
    </template>
    <RoomCollectDialog v-model="collectOpen" :room="collectRoom" />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getRoomBoard } from '../api'
import { daysBetween, ROOM_STATUS, todayStr } from '../utils/format'
import PageHeader from '../components/ui/PageHeader.vue'
import LoadState from '../components/ui/LoadState.vue'
import FilterTabs from '../components/ui/FilterTabs.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import StatusBadge from '../components/ui/StatusBadge.vue'
import RoomCode from '../components/ui/RoomCode.vue'
import CourtyardMark from '../components/ui/CourtyardMark.vue'
import RoomCollectDialog from '../components/RoomCollectDialog.vue'

const router = useRouter()
const route = useRoute()
const courtyards = ref([])
const loading = ref(true)
const loadError = ref(null)
// 简洁首页「哪间房空着」带 ?status=vacant 进来；已在看板上时点侧栏「房态看板」（不带参数）要回到全部
const statusFromQuery = () => {
  const status = route?.query?.status
  return typeof status === 'string' && Object.hasOwn(ROOM_STATUS, status) ? status : ''
}
const filterStatus = ref(statusFromQuery())
watch(() => route?.query?.status, () => { filterStatus.value = statusFromQuery() })
const selectedCourtyard = ref('all')
const keyword = ref('')
const collapsed = reactive({})

const courtyardOptions = computed(() => [
  { label: '全部院落', value: 'all' },
  ...courtyards.value.map((courtyard) => ({ label: courtyard.name, value: String(courtyard.id) })),
])

const visibleCourtyards = computed(() => courtyards.value.filter((courtyard) => selectedCourtyard.value === 'all' || String(courtyard.id) === String(selectedCourtyard.value)))
const normalizedKeyword = computed(() => keyword.value.trim().toLowerCase())
const matchesKeyword = (room) => {
  if (!normalizedKeyword.value) return true
  const lease = room.current_lease || {}
  return [room.room_no, lease.tenant_name, lease.tenant_phone].some((value) => String(value || '').toLowerCase().includes(normalizedKeyword.value))
}
const scopedRooms = computed(() => visibleCourtyards.value.flatMap((courtyard) => courtyard.rooms).filter(matchesKeyword))
const scopedCounts = computed(() => scopedRooms.value.reduce((counts, room) => {
  counts[room.status] = (counts[room.status] || 0) + 1
  return counts
}, {}))
const statusTabs = computed(() => [
  { label: '全部', value: '', count: scopedRooms.value.length, color: 'var(--primary)' },
  ...Object.entries(ROOM_STATUS).map(([value, entry]) => ({ label: entry.label, value, count: scopedCounts.value[value] || 0, color: entry.color })),
])

const filteredRooms = (courtyard) => courtyard.rooms.filter((room) => (!filterStatus.value || room.status === filterStatus.value) && matchesKeyword(room))

const toggleCourtyard = (id) => { collapsed[id] = !collapsed[id] }
const goManageRooms = () => {
  router.push(selectedCourtyard.value !== 'all'
    ? { path: '/rooms', query: { courtyard_id: selectedCourtyard.value } }
    : '/rooms')
}
const rentThis = (room) => router.push({ path: '/leases/create', query: { room_id: room.id } })
// 收租在看板上直接弹窗：一间房所有没收齐的钱一屏收完，不再跳到账单列表找单
const collectRoom = ref(null)
const collectOpen = computed({ get: () => collectRoom.value != null, set: (value) => { if (!value) collectRoom.value = null } })
const goLease = (room) => router.push(`/leases/${room.current_lease.id}`)

const daysLeft = (room) => {
  if (!room.current_lease?.end_date) return null
  const days = daysBetween(todayStr(), room.current_lease.end_date)
  return days >= 0 ? days : null
}

let loadVersion = 0
const load = async () => {
  const version = ++loadVersion
  loading.value = true
  loadError.value = null
  try {
    const data = await getRoomBoard()
    if (version !== loadVersion) return
    courtyards.value = data.courtyards || []
  } catch (error) {
    if (version === loadVersion) loadError.value = error
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

onMounted(load)
onBeforeUnmount(() => { ++loadVersion })
</script>

<style scoped>
.board-filters { display: flex; align-items: flex-end; flex-wrap: wrap; }
.filter-label { display: flex; align-items: center; min-height: var(--control-height); color: var(--text-muted); font-size: var(--fs-sm); flex-shrink: 0; }
.courtyard-select { width: 180px; }
.board-status-tabs { flex: 1; min-width: 0; margin-bottom: 0; }
.room-search-field { width: 220px; }
.room-search { width: 100%; }
.courtyard-section { margin-top: var(--sp-3); }
.courtyard-heading { display: flex; align-items: center; flex-wrap: wrap; gap: var(--sp-1) var(--sp-2); margin-bottom: var(--sp-15); }
.courtyard-heading-title { min-width: 0; max-width: 100%; margin: 0; }
.courtyard-title { display: inline-flex; min-width: 0; max-width: 100%; min-height: max(var(--control-height), 44px); align-items: center; gap: var(--sp-05); border: 0; background: transparent; color: var(--text-title); font-size: var(--fs-section); font-weight: 700; cursor: pointer; }
.courtyard-title > span { min-width: 0; overflow-wrap: anywhere; text-wrap: balance; }
.courtyard-heading-mark { display: grid; place-items: center; width: 36px; height: 36px; flex-shrink: 0; border: 1px solid var(--primary-soft); border-radius: var(--radius-control); background: var(--primary-light); box-shadow: inset 0 1px 0 var(--card); }
.courtyard-heading-mark :deep(.courtyard-mark) { width: 28px; height: 28px; }
.courtyard-summary { min-width: 0; flex: 1 1 14rem; color: var(--text-muted); font-size: var(--fs-sm); line-height: 1.45; }
/* 这页要回答的问题是「哪间现在就能租出去」，所以有空置的院落整条摘要改成深色，
   一眼扫过时先跳出来。色值取自 index.css 的 --key-* 令牌，深浅两套都成立。 */
.courtyard-summary.has-vacant { color: var(--key-ink-dim); background: linear-gradient(158deg, var(--key-bg-1), var(--key-bg-2)); padding: var(--sp-05) var(--sp-15); border-radius: var(--radius-control); box-shadow: var(--key-shadow); font-weight: 600; }
.room-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(12.5rem, 100%), 1fr)); gap: var(--sp-1); }
.room-card { display: flex; min-width: 0; flex-direction: column; border: 1px solid var(--line); border-radius: var(--radius); background: var(--card); box-shadow: var(--shadow-card); transition: border-color 160ms ease, box-shadow 160ms ease; }
.room-card-main { display: block; flex: 1; width: 100%; border: 0; background: transparent; color: inherit; padding: var(--sp-2); text-align: left; cursor: pointer; }
.room-card-head, .room-metrics, .room-lease-line { display: flex; min-width: 0; align-items: center; justify-content: space-between; gap: var(--sp-1); }
.room-card-head :deep(.room-code) { min-width: 0; font-size: calc(var(--fs-title) * .9); }
.room-card-head :deep(.status-badge) { flex-shrink: 0; }
.room-tenant { display: flex; min-width: 0; align-items: baseline; flex-wrap: wrap; gap: var(--sp-1); margin-top: var(--sp-2); color: var(--text-title); font-size: var(--fs-md); }
.room-tenant strong { min-width: 0; overflow-wrap: anywhere; }
.room-tenant .text-muted { font-size: var(--fs-sm); }
.room-lease-line { margin-top: var(--sp-15); color: var(--text-muted); font-size: var(--fs-sm); }
.room-lease-line { align-items: flex-start; }
.room-lease-line > span { flex: none; white-space: nowrap; }
.room-lease-line strong { display: grid; min-width: 0; color: var(--text-body); font-weight: 500; text-align: end; white-space: nowrap; }
.lease-days-left { color: var(--text-muted); font-size: var(--fs-xs); }
.room-alert { display: flex; align-items: flex-start; gap: var(--sp-05); margin-top: var(--sp-15); font-size: var(--fs-sm); line-height: 1.45; overflow-wrap: anywhere; }
.vacant-copy { display: block; margin-top: var(--sp-2); color: var(--text-title); font-size: var(--fs-md); font-weight: 600; }
.room-card-main > .text-muted { display: block; min-width: 0; margin-top: var(--sp-05); font-size: var(--fs-sm); overflow-wrap: anywhere; }
.room-divider { display: block; height: 1px; margin: var(--sp-2) 0 var(--sp-15); background: var(--line-soft); }
.room-metrics { flex-wrap: wrap; color: var(--text-muted); font-size: var(--fs-sm); }
.room-metrics :deep(.amount-value) { flex-shrink: 0; margin-inline-start: auto; color: var(--text-title); font-size: calc(var(--fs-md) * 1.1); }
.room-area { margin-inline-start: auto; color: var(--text-muted); white-space: nowrap; }
.room-card-actions { display: flex; flex-wrap: wrap; gap: var(--sp-1); padding: 0 var(--sp-2) var(--sp-2); }
.room-card-actions > * { min-width: 0; flex: 1 1 7rem; }
.board-empty { display: grid; justify-items: center; gap: var(--sp-1); grid-column: 1 / -1; padding: var(--sp-3); color: var(--text-muted); text-align: center; }
.courtyard-empty-art { display: block; width: min(14rem, 100%); height: auto; }

@media (hover: hover) and (pointer: fine) {
  .room-card:hover { border-color: var(--primary-ink); box-shadow: var(--shadow-hover); }
}
@media (hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference) {
  .room-card { transition: border-color 160ms ease, box-shadow 160ms ease, transform 160ms cubic-bezier(0.23, 1, 0.32, 1); }
  .room-card:hover { transform: translateY(-1px); }
}
@media (max-width: 767px) {
  .board-filters { align-items: stretch; }
  .courtyard-select, .room-search-field { width: 100%; }
  .board-status-tabs { order: 3; flex-basis: 100%; }
}
</style>
