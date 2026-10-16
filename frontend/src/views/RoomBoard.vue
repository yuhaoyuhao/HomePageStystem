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

      <!-- 真 bento：2.15fr 1.7fr 1fr 1fr 1fr —— 宽度编码重要性，不靠 span 拼 -->
      <div class="board-bento">
        <section class="page-card b-hero">
          <div class="panel-header"><h2>可立即签约</h2><span class="text-muted text-12">{{ boardStats.vacant.length }} 间空置</span></div>
          <div v-if="boardStats.vacant.length" class="b-hero-list">
            <button v-for="room in boardStats.vacant.slice(0, 6)" :key="room.id" type="button" class="b-hero-row" @click="rentThis(room)">
              <RoomCode :code="room.room_no" />
              <span class="b-hero-rent num">{{ money(room.rent_price) }}<i>/月</i></span>
              <UIcon name="i-lucide-chevron-right" />
            </button>
          </div>
          <p v-else class="b-empty">当前没有空置房间</p>
          <p v-if="boardStats.vacant.length > 6" class="b-more">还有 {{ boardStats.vacant.length - 6 }} 间，见下方院落列表</p>
        </section>

        <section class="page-card b-mid">
          <div class="panel-header"><h2>房态分布</h2><span class="text-muted text-12">共 {{ boardStats.total }} 间</span></div>
          <div class="b-status-list">
            <div v-for="[value, entry] in Object.entries(ROOM_STATUS)" :key="value" class="b-status-row">
              <span class="b-status-name">{{ entry.label }}</span>
              <i class="b-status-bar"><em :style="{ width: boardStats.total ? (scopedCounts[value] || 0) / boardStats.total * 100 + '%' : '0%', background: entry.color }" /></i>
              <b class="num">{{ scopedCounts[value] || 0 }}</b>
            </div>
          </div>
        </section>

        <!-- 每屏唯一的深色 centerpiece：这个页面要回答的问题是「现在有多少房能马上租出去」 -->
        <section class="page-card panel-key b-mini">
          <span class="b-mini-label">可出租</span>
          <b class="b-mini-big num">{{ boardStats.vacant.length }}</b>
          <span class="b-mini-sub">间空置待签</span>
        </section>

        <section class="page-card b-mini">
          <span class="b-mini-label">入住率</span>
          <b class="b-mini-big num">{{ boardStats.occupancy == null ? '—' : boardStats.occupancy + '%' }}</b>
          <i class="b-mini-bar"><em :style="{ width: (boardStats.occupancy || 0) + '%' }" /></i>
        </section>

        <section class="page-card b-mini">
          <span class="b-mini-label">本月租金</span>
          <b class="b-mini-big num">{{ (boardStats.monthlyRent / 10000).toFixed(2) }}<i>万</i></b>
          <span class="b-mini-sub">{{ money(boardStats.monthlyRent) }} / 月</span>
        </section>
      </div>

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
import { daysBetween, money, ROOM_STATUS, todayStr } from '../utils/format'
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

// bento 的汇总口径：宽度编码重要性，所以先算清楚「有多少能租、住了几成、这个月收多少」
const boardStats = computed(() => {
  const rooms = (courtyards.value || []).flatMap((c) => c.rooms || [])
  const rentable = rooms.filter((r) => r.status !== 'disabled').length
  const rented = rooms.filter((r) => r.status === 'rented').length
  return {
    total: rooms.length,
    vacant: rooms.filter((r) => r.status === 'vacant'),
    rentable,
    rented,
    monthlyRent: rooms.reduce((sum, r) => sum + Number(r.current_lease?.rent_price ?? r.rent_price ?? 0), 0),
    occupancy: rentable ? Math.round((rented / rentable) * 100) : null,
  }
})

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
/* 真 bento：非常规网格，列宽编码重要性 —— 大卡是可签约的房（最想做的事），
   中卡是房态分布（判断依据），三个小卡是结论数字。1200px 以下收成两列，767px 以下单列。 */
.board-bento { display: grid; grid-template-columns: 2.15fr 1.7fr 1fr 1fr 1fr; gap: var(--sp-2); align-items: start; margin-bottom: var(--sp-3); }
.b-hero { grid-column: span 1; }
.b-mid { grid-column: span 1; }
.b-mini { display: flex; flex-direction: column; gap: var(--sp-05); }
.b-mini-label { font-size: var(--fs-xs); color: var(--text-muted); }
.b-mini-big { font-size: var(--fs-kpi); font-weight: 750; letter-spacing: -.03em; line-height: 1.1; color: var(--text-title); }
.b-mini-big i { font-size: var(--fs-sm); font-style: normal; color: var(--text-muted); font-weight: 500; margin-left: var(--sp-0); }
.b-mini-sub { font-size: var(--fs-2xs); color: var(--text-muted); }
.b-mini-bar { display: block; height: 6px; border-radius: var(--radius-xs); background: var(--primary-light); overflow: hidden; }
.b-mini-bar em { display: block; height: 100%; border-radius: var(--radius-xs); background: var(--primary-mid);
  transform-origin: left; animation: draw .8s cubic-bezier(.2,.7,.3,1) both; }
.panel-key .b-mini-label, .panel-key .b-mini-sub { color: var(--key-ink-dim); }
.panel-key .b-mini-big { color: var(--key-ink); }
.b-hero-list { display: grid; }
.b-hero-row { display: flex; align-items: center; gap: var(--sp-2); width: 100%; padding: var(--sp-1) var(--sp-05);
  border: 0; border-top: 1px solid var(--line-soft); background: transparent; cursor: pointer; text-align: left;
  color: var(--text-secondary); border-radius: var(--radius-xs); transition: background .15s; }
.b-hero-row:first-child { border-top: 0; }
.b-hero-row:hover { background: var(--fill); }
.b-hero-row :deep(.room-code) { color: var(--text-title); font-weight: 650; }
.b-hero-rent { margin-left: auto; font-size: var(--fs-sm); font-weight: 650; color: var(--text-title); }
.b-hero-rent i { font-style: normal; font-size: var(--fs-2xs); color: var(--text-muted); font-weight: 400; }
.b-hero-row :deep(svg) { width: 16px; height: 16px; flex-shrink: 0; opacity: .5; }
.b-empty { font-size: var(--fs-sm); color: var(--text-muted); padding: var(--sp-2) 0; }
.b-more { font-size: var(--fs-2xs); color: var(--text-muted); margin-top: var(--sp-1); }
.b-status-list { display: grid; gap: var(--sp-1); }
.b-status-row { display: grid; grid-template-columns: 4.5rem minmax(0,1fr) 1.5rem; gap: var(--sp-1); align-items: center; font-size: var(--fs-xs); }
.b-status-name { color: var(--text-secondary); }
.b-status-bar { display: block; height: 8px; border-radius: var(--radius-xs); background: var(--primary-light); overflow: hidden; }
.b-status-bar em { display: block; height: 100%; border-radius: var(--radius-xs);
  transform-origin: left; animation: draw .7s cubic-bezier(.2,.7,.3,1) both; }
.b-status-row b { text-align: right; color: var(--text-title); font-weight: 650; }
@media (max-width: 1200px) { .board-bento { grid-template-columns: minmax(0,1fr) minmax(0,1fr); } .b-hero, .b-mid { grid-column: span 2; } }
@media (max-width: 767px) { .board-bento { grid-template-columns: minmax(0,1fr); } .b-hero, .b-mid { grid-column: span 1; } }
@media (prefers-reduced-motion: reduce) { .b-mini-bar em, .b-status-bar em { animation: none; transform: none; } }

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
