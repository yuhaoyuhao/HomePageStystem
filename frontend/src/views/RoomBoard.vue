<template>
  <div class="room-board-page">
    <PageHeader title="房态看板" :description="headerDescription">
      <template #actions>
        <div class="actions">
          <span class="floor-date" aria-label="今天的日期">
            <UIcon name="i-lucide-calendar" />今天<i aria-hidden="true" />{{ todayText }}
          </span>
          <UButton color="primary" icon="i-lucide-plus" @click="router.push('/leases/create')">立即出租</UButton>
        </div>
      </template>
    </PageHeader>

    <!-- 骨架只给第一次：收款成功、改房态后的刷新保留看板，旧数淡一层等新数（以前刷新会卸掉整块看板，
         连同收款抽屉与它随后要弹的电子收据，房间格子也重播一遍入场） -->
    <LoadState
      :error="courtyards.length ? null : loadError"
      :loading="loading && !courtyards.length"
      shape="stats"
      :empty="!loading && !courtyards.length"
      error-description="房态数据加载失败，请检查网络后重试"
      empty-description="暂无院落，请先新增院落"
      @retry="load"
    >
      <template #empty-illustration><img class="courtyard-empty-art" src="/login-courtyard.webp" alt="" width="1200" height="800" /></template>
    </LoadState>

    <div v-if="courtyards.length" class="is-stale-able" :class="{ 'is-stale': loading }" :aria-busy="loading || undefined">
      <div class="stat-strip">
        <div class="stat">
          <p class="stat-value"><RollingNumber :text="boardStats.rentable" /></p>
          <p class="stat-label" title="除停用以外的房间，入住率按它算">间在用</p>
        </div>
        <div class="stat">
          <p class="stat-value"><RollingNumber :text="boardStats.rented" /></p>
          <p class="stat-label">在租</p>
        </div>
        <div class="stat">
          <p class="stat-value"><RollingNumber :text="boardStats.vacant" /></p>
          <p class="stat-label">空置</p>
        </div>
        <div class="stat">
          <p class="stat-value"><RollingNumber :text="boardStats.repairing" /></p>
          <p class="stat-label">维修中</p>
        </div>
        <div class="stat">
          <p class="stat-value"><RollingNumber :text="boardStats.occupancy == null ? '—' : boardStats.occupancy + '%'" /></p>
          <p class="stat-label">入住率 · {{ boardStats.rented }} / {{ boardStats.rentable }}</p>
        </div>
        <div class="stat" :class="{ 'is-alert': owed.amount > 0 }">
          <p class="stat-value"><RollingNumber :text="moneyBrief(owed.amount)" /></p>
          <p class="stat-label">本月未收 · {{ owed.households }} 户</p>
        </div>
      </div>

      <div class="floor-bar">
        <SectionTabs v-if="view === 'plan'" v-model="activeCourtyardId" :items="courtyardTabs" label="院落" variant="pill" class="floor-courts" />
        <span v-else />
        <div class="floor-tools">
          <button v-if="view === 'plan'" type="button" class="floor-heat" :aria-pressed="heatOn" @click="heatOn = !heatOn">
            欠费热力<span class="floor-switch" :class="{ 'is-on': heatOn }" aria-hidden="true" />
          </button>
          <SectionTabs v-model="view" :items="viewTabs" label="视图" variant="pill" class="floor-views" />
        </div>
      </div>

      <!-- 平面视图：房间按院子里的真实位置摆（坐标来自后端 courtyard.layout，见 DESIGN.md「平面图的落地约定」） -->
      <div v-if="view === 'plan' && activeCourtyard" class="floor-wrap arrive" :class="{ 'is-heat': heatOn }">
        <section class="floor-card" data-test="floor-card">
          <header class="floor-card-head">
            <div class="floor-card-title">
              <h2>{{ activeCourtyard.name }}</h2>
              <span>{{ courtyardNote(activeCourtyard) }}</span>
            </div>
            <UButton class="floor-card-link" color="neutral" variant="outline" size="sm" trailing-icon="i-lucide-chevron-right" @click="goManageRooms(activeCourtyard.id)">房间档案</UButton>
          </header>

          <div class="floor-stage">
            <!-- 纹理用 SVG 图案而不是 CSS 渐变：全站不用渐变（index.spec），图案颜色仍走令牌 -->
            <svg class="floor-defs" aria-hidden="true" width="0" height="0" focusable="false">
              <defs>
                <pattern id="floor-hatch" width="14" height="14" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
                  <rect class="floor-hatch-stripe" width="7" height="14" />
                </pattern>
                <pattern id="floor-dots" width="14" height="14" patternUnits="userSpaceOnUse">
                  <circle class="floor-dot" cx="1.5" cy="1.5" r="1" />
                </pattern>
              </defs>
            </svg>

            <div class="floor" :class="{ 'is-loose': !floor.placedByLayout }" :style="floor.style" data-test="floor">
              <button
                v-for="(room, index) in floor.rooms"
                :key="room.id"
                type="button"
                class="floor-room"
                :class="['is-' + room.status, { 'is-selected': selectedRoomId === room.id }]"
                :style="{ gridArea: floor.placedByLayout ? areaName(room.id) : 'auto', '--i': index, '--heat': heatOf(room) }"
                :data-arrears="arrearsOf(room) > 0 ? '1' : null"
                :aria-label="roomAria(room)"
                :aria-pressed="room.status === 'vacant' ? undefined : selectedRoomId === room.id"
                @click="onPlanRoom(room)"
              >
                <svg v-if="room.status === 'repairing'" class="floor-texture" aria-hidden="true"><rect width="100%" height="100%" fill="url(#floor-hatch)" /></svg>
                <span class="floor-room-no">{{ room.room_no }}</span>
                <template v-if="room.status === 'rented' || room.status === 'booked'">
                  <span class="floor-room-who">{{ room.current_lease?.tenant_name || '—' }}</span>
                  <span class="floor-room-end" :class="{ 'is-late': room.current_lease?.expired }">{{ leaseLine(room) }}</span>
                </template>
                <span v-else class="floor-room-tag">{{ tagOf(room) }}</span>
                <span class="floor-room-rent">{{ moneyBrief(rentOf(room)) }}<small>/月</small></span>
                <span v-if="room.status === 'vacant'" class="floor-room-cta">立即出租 →</span>
                <span v-else-if="room.status === 'repairing' && room.board?.open_repair" class="floor-room-cta is-repair">{{ room.board.open_repair.title }}</span>
                <span v-if="arrearsOf(room) > 0" class="floor-room-owed">欠 {{ moneyBrief(arrearsOf(room)).replace('¥', '') }}</span>
              </button>
              <div v-if="floor.hasYard" class="floor-yard" style="grid-area: yard">
                <svg class="floor-texture" aria-hidden="true"><rect width="100%" height="100%" fill="url(#floor-dots)" /></svg>
                <span class="floor-yard-name">{{ activeCourtyard.name }}</span>
                <span class="floor-yard-stat">天井 · {{ activeCourtyard.rooms.length }} 间房</span>
              </div>
            </div>

            <p v-if="!floor.placedByLayout" class="floor-hint" data-test="floor-hint">
              这个院落还没摆平面布局，房间先按房号排。
              <button type="button" class="link-button" @click="goManageRooms(activeCourtyard.id, true)">去摆布局 →</button>
            </p>
            <template v-else-if="floor.loose.length">
              <p class="floor-hint">还没摆进平面的房间</p>
              <div class="floor is-loose">
                <button v-for="room in floor.loose" :key="room.id" type="button" class="floor-room" :class="'is-' + room.status" :aria-label="roomAria(room)" @click="onPlanRoom(room)">
                  <span class="floor-room-no">{{ room.room_no }}</span>
                  <span class="floor-room-tag">{{ ROOM_STATUS[room.status]?.label }}</span>
                  <span class="floor-room-rent">{{ moneyBrief(rentOf(room)) }}<small>/月</small></span>
                </button>
              </div>
            </template>
          </div>

          <footer class="floor-legend">
            <span><i class="floor-swatch is-rented" />在租</span>
            <span><i class="floor-swatch is-vacant" />空置（可出租）</span>
            <span><i class="floor-swatch is-booked" />已预订</span>
            <span><i class="floor-swatch is-repairing" />维修中</span>
            <span><i class="floor-swatch is-disabled" />停用</span>
            <span v-if="heatOn" class="floor-heat-note"><i class="floor-swatch is-heat" />颜色越深欠得越多</span>
            <span class="floor-legend-tail">点空房直接签约，点其他房间看详情</span>
          </footer>
        </section>

        <aside class="floor-inspector" aria-live="polite" data-test="floor-inspector">
          <!-- 窄屏上检视器排在平面图下面，点了房间看不见，详情改走抽屉；这里只留本月概览 -->
          <template v-if="selectedRoom && !isNarrow">
            <div :key="'head-' + (selectedRoomId ?? 'overview')" class="floor-inspector-head">
              <p class="floor-eyebrow">{{ courtyardNameOf(selectedRoom) }}</p>
              <h2>{{ selectedRoom.room_no }}</h2>
              <p class="floor-sub">{{ roomSubline(selectedRoom) }}</p>
              <UButton class="floor-inspector-close" color="neutral" variant="ghost" size="sm" icon="i-lucide-x" aria-label="返回本月概览" @click="selectedRoomId = null" />
            </div>
            <div :key="'body-' + (selectedRoomId ?? 'overview')" class="floor-inspector-body">
              <FloorDetail :rows="detailRows" :actions="detailActions" @go="runAction" />
            </div>
          </template>
          <template v-else>
            <div :key="'head-' + (selectedRoomId ?? 'overview')" class="floor-inspector-head">
              <p class="floor-eyebrow">本月概览</p>
              <h2>{{ boardStats.rented }} 间在租</h2>
              <p class="floor-sub">{{ courtyards.length }} 个院落 · {{ boardStats.rentable }} 间在用 · 空置 {{ boardStats.vacant }} 间</p>
            </div>
            <div :key="'body-' + (selectedRoomId ?? 'overview')" class="floor-inspector-body">
              <div class="floor-kpis">
                <div><b>{{ boardStats.occupancy == null ? '—' : boardStats.occupancy + '%' }}</b><span>入住率</span></div>
                <div><b>{{ boardStats.vacant }}</b><span>空置</span></div>
                <div><b>{{ owed.households }}</b><span>欠费户</span></div>
              </div>
              <ul class="floor-todos">
                <li v-for="todo in todos" :key="todo.key" :class="{ 'is-red': todo.red }">
                  <strong>{{ todo.title }}</strong><small>{{ todo.sub }}</small>
                </li>
                <li v-if="!todos.length" class="is-quiet"><strong>没有要跟进的事</strong><small>钱收齐了，也没有空房和维修</small></li>
              </ul>
              <FloorDetail :actions="overviewActions" @go="runAction" />
            </div>
          </template>
        </aside>
      </div>

      <DialogPanel v-model="drawerOpen" :title="selectedRoom ? selectedRoom.room_no : '房间'" :description="selectedRoom ? `${courtyardNameOf(selectedRoom)} · ${roomSubline(selectedRoom)}` : ''" drawer width="424px">
        <FloorDetail v-if="selectedRoom" :rows="detailRows" :actions="detailActions" @go="runAction" />
      </DialogPanel>
      <!-- 收款就在这里收：点「收款」打开这间房最早那张没收齐的单，收完收据上接着收下一张 -->
      <PaymentDrawer v-model="paymentOpen" :bill-id="paymentBill" :next-bill-id="nextPaymentBill" @success="load" @next="openPayment" @reopen="openPayment" />

      <!-- 网格视图：所有院落按房号排，带房态筛选与搜索 -->
      <template v-if="view === 'grid'">
        <div class="board-toolbar">
          <FilterTabs v-model="filterStatus" :items="statusTabs" class="board-status-tabs" label="按房态筛选" />
          <USelect v-model="selectedCourtyard" :items="courtyardOptions" value-key="value" class="board-courtyard-select" aria-label="选择院落" />
          <UInput v-model="keyword" icon="i-lucide-search" placeholder="房号或租客" class="board-search" aria-label="搜索房间" />
        </div>

        <div class="board-plans arrive">
          <section v-for="courtyard in visibleCourtyards" :key="courtyard.id" class="plan-card" :class="{ 'is-wide': courtyard.rooms.length > 12 }">
            <header class="plan-head panel-header">
              <h2>{{ courtyard.name }}</h2>
              <span class="plan-count">{{ courtyard.rooms.length }} 间</span>
              <span class="plan-rate">在租 <b>{{ occupancyOf(courtyard) }}%</b></span>
            </header>

            <div class="plan-lot" :class="lotCols(courtyard)">
              <button
                v-for="room in filteredRooms(courtyard)"
                :key="room.id"
                type="button"
                class="plan-room"
                :class="roomClass(room)"
                :title="roomTitle(room)"
                :aria-label="roomAria(room)"
                @click="openRoom(room)"
              >
                <span class="plan-room-no">{{ room.room_no }}</span>
                <span v-if="tenantOf(room)" class="plan-room-tenant">{{ tenantOf(room) }}</span>
                <!-- 空置房把租金摆出来：这张图回答的不只是「哪间空」，还有「空房值多少」 -->
                <span v-if="room.status === 'vacant'" class="plan-room-rent num">{{ room.rent_price ? money(room.rent_price) : '—' }}</span>
                <span class="plan-room-sub">{{ roomSub(room) }}</span>
              </button>
            </div>

            <footer class="plan-foot">
              <span class="plan-foot-strong">{{ countBy(courtyard, 'rented') }} 在租</span>
              <span v-if="countBy(courtyard, 'vacant')">{{ countBy(courtyard, 'vacant') }} 空置</span>
              <span v-if="countBy(courtyard, 'booked')">{{ countBy(courtyard, 'booked') }} 预订</span>
              <span v-if="countBy(courtyard, 'repairing')">{{ countBy(courtyard, 'repairing') }} 维修</span>
              <span class="plan-foot-tail">{{ countBy(courtyard, 'vacant') ? '有空房' : '满租' }}</span>
            </footer>
          </section>
        </div>
        <p class="grid-legend" data-test="grid-legend">
          <span><i class="grid-swatch is-soon" aria-hidden="true" />黄框：合同快到期、还没续约（提前 {{ reminderDays }} 天提醒）</span>
          <span><i class="grid-swatch is-overdue" aria-hidden="true" />红字：合同已到期，人还没退租</span>
        </p>
      </template>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getRoomBoard } from '../api'
import { daysBetween, money, moneyBrief, ROOM_STATUS, todayStr } from '../utils/format'
import PageHeader from '../components/ui/PageHeader.vue'
import LoadState from '../components/ui/LoadState.vue'
import FilterTabs from '../components/ui/FilterTabs.vue'
import SectionTabs from '../components/ui/SectionTabs.vue'
import DialogPanel from '../components/ui/DialogPanel.vue'
import FloorDetail from '../components/FloorDetail.vue'
import { useMetaStore } from '../stores/meta'
import PaymentDrawer from '../components/PaymentDrawer.vue'
import RollingNumber from '../components/ui/RollingNumber.vue'
import { querySnapshot } from '../utils/routeQuery'

const router = useRouter()
const route = useRoute()
const ownPath = route?.path
const meta = useMetaStore()
const courtyards = ref([])
const boardReminderDays = ref(null)
const loading = ref(true)
const loadError = ref(null)
const statusFromQuery = () => {
  const status = route?.query?.status
  return typeof status === 'string' && Object.hasOwn(ROOM_STATUS, status) ? status : ''
}
const queryText = (key) => (typeof route?.query?.[key] === 'string' ? route.query[key] : '')
const filterStatus = ref(statusFromQuery())
const media = (query) => (typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(query) : null)
// 两种情况直接给网格：带房态筛选进来（工作台「空置 N 间」）要的是一张清单；
// 手机上平面图一格只有六七十像素，只放得下房号和月租，位置关系不如清单好用。平面图仍可手动切过去。
// 地址栏里记着上次的视图时以它为准（点进详情再返回、刷新，都回到原来那一屏）
const viewFromQuery = ['plan', 'grid'].includes(queryText('view')) ? queryText('view') : ''
const view = ref(viewFromQuery || (filterStatus.value || media('(max-width: 767px)')?.matches ? 'grid' : 'plan'))
const viewTabs = [{ label: '平面', value: 'plan' }, { label: '网格', value: 'grid' }]
const selectedCourtyard = ref(queryText('courtyard') || 'all')
const keyword = ref(queryText('keyword'))
const activeCourtyardId = ref(Number(queryText('court')) || null)
const selectedRoomId = ref(null)
const heatOn = ref(false)

let ownRouteWrite = ''

// 地址栏是看板状态的可分享入口：浏览器前进 / 后退或其他页面改写查询参数时，
// 要把整组筛选恢复回来。状态写回地址栏的 watcher 会自行跳过相同值，避免来回触发。
const defaultView = () => statusFromQuery() || media('(max-width: 767px)')?.matches ? 'grid' : 'plan'
watch(() => [
  route?.query?.view,
  route?.query?.court,
  route?.query?.status,
  route?.query?.courtyard,
  route?.query?.keyword,
], () => {
  const incoming = querySnapshot(route?.query)
  if (route?.path !== ownPath) return
  if (ownRouteWrite && ownRouteWrite === incoming) {
    ownRouteWrite = ''
    return
  }
  ownRouteWrite = ''
  const routeView = queryText('view')
  const nextView = ['plan', 'grid'].includes(routeView) ? routeView : defaultView()
  if (view.value !== nextView) view.value = nextView

  const rawCourt = queryText('court')
  const parsedCourt = rawCourt && Number.isSafeInteger(Number(rawCourt)) && Number(rawCourt) > 0 ? Number(rawCourt) : null
  // 平面视图没有 court 时与首次进入保持一致，选中第一座院落；网格视图不需要平面选中项。
  const nextCourt = parsedCourt || (nextView === 'plan' ? courtyards.value[0]?.id ?? null : null)
  if (activeCourtyardId.value !== nextCourt) activeCourtyardId.value = nextCourt

  const nextStatus = statusFromQuery()
  if (filterStatus.value !== nextStatus) filterStatus.value = nextStatus

  const nextCourtyard = queryText('courtyard') || 'all'
  if (selectedCourtyard.value !== nextCourtyard) selectedCourtyard.value = nextCourtyard

  const nextKeyword = queryText('keyword')
  if (keyword.value !== nextKeyword) keyword.value = nextKeyword
})

// 1280 以下检视器排到平面图下面：房间详情改走抽屉，否则点了房间要往下翻才看得到
const narrowQuery = media('(max-width: 1279px)')
const isNarrow = ref(Boolean(narrowQuery?.matches))
const onNarrowChange = (event) => { isNarrow.value = event.matches }
onMounted(() => narrowQuery?.addEventListener?.('change', onNarrowChange))
onBeforeUnmount(() => narrowQuery?.removeEventListener?.('change', onNarrowChange))

const allRooms = computed(() => courtyards.value.flatMap((c) => c.rooms || []))
const countStatus = (status) => allRooms.value.filter((r) => r.status === status).length
const arrearsOf = (room) => Number(room.board?.arrears || 0)

const boardStats = computed(() => {
  const total = allRooms.value.length
  const rentable = total - countStatus('disabled')
  const rented = countStatus('rented')
  return {
    total,
    rentable,
    rented,
    vacant: countStatus('vacant'),
    booked: countStatus('booked'),
    repairing: countStatus('repairing'),
    disabled: countStatus('disabled'),
    // 与工作台同一个分母：停用房不可出租，不算进入住率（dashboard.stats 的 rentable_rooms）
    occupancy: rentable ? Math.round((rented / rentable) * 1000) / 10 : null,
  }
})

// 「本月未收」= 各房间到本月底该交没交的钱，口径在后端 services/overdue.outstanding_by_room
const owed = computed(() => {
  const rooms = allRooms.value.filter((r) => arrearsOf(r) > 0)
  return {
    amount: Math.round(rooms.reduce((sum, r) => sum + arrearsOf(r), 0) * 100) / 100,
    households: rooms.length,
    overdue: rooms.reduce((sum, r) => sum + (r.board?.arrears_overdue || 0), 0),
    maxDays: Math.max(0, ...rooms.map((r) => r.board?.arrears_max_days || 0)),
    max: Math.max(0, ...rooms.map(arrearsOf)),
  }
})

const headerDescription = computed(() => {
  const s = boardStats.value
  const parts = [`${s.total} 间房`, `${s.rentable} 间在用`, `在租 ${s.rented}`, `空置 ${s.vacant}`]
  if (s.booked) parts.push(`已预订 ${s.booked}`)
  if (s.repairing) parts.push(`维修中 ${s.repairing}`)
  if (s.disabled) parts.push(`停用 ${s.disabled}`)
  return parts.join(' · ')
})

const todayText = computed(() => {
  const [y, m, d] = todayStr().split('-').map(Number)
  return `${y}年${m}月${d}日`
})

// ---------------------------------------------------------------- 平面视图
const courtyardTabs = computed(() => courtyards.value.map((c) => ({ label: c.name, value: c.id })))
const activeCourtyard = computed(() => courtyards.value.find((c) => c.id === activeCourtyardId.value) || courtyards.value[0] || null)
watch([activeCourtyardId, view], () => { selectedRoomId.value = null })

const areaName = (roomId) => `r${roomId}`

/** 把后端布局拼成 grid-template-areas。布局里找不到的房间（删了或换了院落）当空地 */
const floor = computed(() => {
  const courtyard = activeCourtyard.value
  if (!courtyard) return { rooms: [], loose: [], style: {}, placedByLayout: false, hasYard: false }
  const byId = new Map(courtyard.rooms.map((r) => [r.id, r]))
  const layout = Array.isArray(courtyard.layout) && courtyard.layout.length ? courtyard.layout : null
  if (!layout) return { rooms: courtyard.rooms, loose: [], style: {}, placedByLayout: false, hasYard: false }

  const grid = layout.map((row) => row.map((cell) => (cell === 'yard' || byId.has(cell) ? cell : null)))
  const seen = new Set()
  const placed = []
  grid.flat().forEach((cell) => {
    if (typeof cell === 'number' && !seen.has(cell)) {
      seen.add(cell)
      placed.push(byId.get(cell))
    }
  })
  const areas = grid.map((row) => `"${row.map((cell) => (cell === 'yard' ? 'yard' : cell == null ? '.' : areaName(cell))).join(' ')}"`).join(' ')
  return {
    rooms: placed,
    loose: courtyard.rooms.filter((r) => !seen.has(r.id)),
    hasYard: grid.some((row) => row.includes('yard')),
    placedByLayout: true,
    style: {
      gridTemplateColumns: `repeat(${grid[0].length}, minmax(0, 1fr))`,
      gridTemplateRows: `repeat(${grid.length}, minmax(var(--floor-row), auto))`,
      gridTemplateAreas: areas,
    },
  }
})

const courtyardNote = (c) => {
  const rented = c.rooms.filter((r) => r.status === 'rented').length
  return [c.remark || c.address, `${c.rooms.length} 间`, `在租 ${rented}`].filter(Boolean).join(' · ')
}
const courtyardNameOf = (room) => courtyards.value.find((c) => c.id === room.courtyard_id)?.name || room.courtyard_name || ''
const rentOf = (room) => (room.current_lease && (room.status === 'rented' || room.status === 'booked') ? room.current_lease.rent_price : room.rent_price)

// 热力只给在租房：颜色深浅 = 这间欠的钱占全场最多那间的比例，最深 45%（再深字就读不清）
const heatOf = (room) => {
  const max = owed.value.max
  if (room.status !== 'rented' || !max) return '0%'
  return `${Math.round((arrearsOf(room) / max) * 45)}%`
}

function leaseLine(room) {
  const lease = room.current_lease
  if (!lease) return '—'
  if (room.status === 'booked') return `${lease.start_date} 起租`
  if (lease.expired) return `${lease.end_date} 已到期`
  return `${lease.end_date} 到期`
}

// 「空置 0 天」读着像没空过：当天退租或当天建档的房写「今天起空置」
const vacantText = (days) => (days === 0 ? '今天起空置' : `空置 ${days} 天`)

function tagOf(room) {
  if (room.status === 'vacant') return room.board?.vacant_days != null ? vacantText(room.board.vacant_days) : ROOM_STATUS.vacant.label
  return ROOM_STATUS[room.status]?.label || room.status
}

const roomSubline = (room) => [ROOM_STATUS[room.status]?.label, room.current_lease?.tenant_name].filter(Boolean).join(' · ')

const selectedRoom = computed(() => allRooms.value.find((r) => r.id === selectedRoomId.value) || null)

// 平面视图：空房直接进新签合同（方块上写着「立即出租 →」，点了只选中会让人以为没反应）
function onPlanRoom(room) {
  if (room.status === 'vacant') return rentThis(room)
  selectRoom(room)
}

function selectRoom(room) {
  selectedRoomId.value = selectedRoomId.value === room.id ? null : room.id
}

// 网格视图没有右侧检视器：点房间同样从右侧出抽屉，两种视图点房间得到的是同一组信息和操作
const drawerOpen = computed({
  get: () => (isNarrow.value || view.value === 'grid') && selectedRoom.value !== null,
  set: (open) => { if (!open) selectedRoomId.value = null },
})

// 「开着」和「收哪张」分开：收完款弹窗关了，收据上的「下一笔待收」还要知道刚收的是哪一张
const paymentBill = ref(null)
const paymentQueue = ref([])
const paymentOpen = ref(false)
const openPayment = (id) => { paymentBill.value = id; paymentOpen.value = true }
const nextPaymentBill = computed(() => {
  const at = paymentQueue.value.indexOf(paymentBill.value)
  return at >= 0 ? paymentQueue.value[at + 1] ?? null : null
})
function collect(room) {
  const ids = room.board?.arrears_bill_ids || []
  if (!ids.length) return
  // 从抽屉里开下一个浮层前先收起抽屉，两个浮层不叠在一起（宽屏的检视器不是浮层，留着）
  if (drawerOpen.value) selectedRoomId.value = null
  paymentQueue.value = ids
  openPayment(ids[0])
}

const runAction = (action) => (action.run ? action.run() : router.push(action.to))

const detailRows = computed(() => {
  const room = selectedRoom.value
  if (!room) return []
  const lease = room.current_lease
  const rows = [['状态', ROOM_STATUS[room.status]?.label || room.status]]
  if (lease?.tenant_name) rows.push(['租客', lease.tenant_name])
  if (lease?.tenant_phone) rows.push(['手机', lease.tenant_phone])
  rows.push(['月租', moneyBrief(rentOf(room))])
  if (lease) rows.push(['押金', moneyBrief(lease.deposit)])
  if (lease?.end_date) {
    const left = daysBetween(todayStr(), lease.end_date)
    const leftText = left > 0 ? `还剩 ${left} 天` : left === 0 ? '今天到期' : `已过 ${-left} 天`
    rows.push(['合同到期', `${lease.end_date} · ${leftText}`, left < 0 ? 'is-red' : ''])
  }
  if (lease || arrearsOf(room) > 0) rows.push(['本月账单', arrearsOf(room) > 0 ? `欠 ${moneyBrief(arrearsOf(room))}` : '已结清', arrearsOf(room) > 0 ? 'is-red' : ''])
  if (room.status === 'vacant' && room.board?.vacant_days != null) rows.push(['空置', room.board.vacant_days === 0 ? '今天起' : `${room.board.vacant_days} 天`])
  const repair = room.board?.open_repair
  if (repair) rows.push(['报修', [repair.title, repair.handler_name].filter(Boolean).join(' · ')])
  if (room.area) rows.push(['面积', `${room.area} m²`])
  if (room.remark) rows.push(['备注', room.remark])
  return rows
})

const detailActions = computed(() => {
  const room = selectedRoom.value
  if (!room) return []
  const detail = { label: '房间详情', to: `/rooms/${room.id}` }
  const lease = room.current_lease
  if (room.status === 'rented') {
    const owedCount = room.board?.arrears_bill_ids?.length || 0
    return [
      // 有没收齐的钱才给「收款」，点了就在这里收；钱收齐了这个按钮没用，不出现
      ...(owedCount ? [{ label: owedCount > 1 ? `收款（${owedCount} 笔）` : '收款', run: () => collect(room) }] : []),
      // 旧合同（前任，或续约前的那份）还欠着的单不混进「收款」：去账单里认清是谁的再收
      ...(room.board?.arrears_other_count ? [{ label: `旧合同欠款（${room.board.arrears_other_count} 笔）`, to: { path: '/bills', query: { room_id: room.id, status: 'unpaid' } } }] : []),
      // 快到期还没续（口径归后端 needs_renewal）或已经到期：下一步多半是续约，直接打开续约
      ...(lease && (room.board?.needs_renewal || lease.expired) ? [{ label: '续约', to: { path: `/leases/${lease.id}`, query: { action: 'renew' } } }] : []),
      { label: '抄表', to: { path: '/meters', query: { courtyard_id: room.courtyard_id, room_id: room.id } } },
      // 带上房号、直接打开登记：进去不用再找一遍这间房
      { label: '报修', to: { path: '/repairs', query: { room_id: room.id, room_no: room.room_no, create: '1' } } },
      detail,
      // 退租结算放最后、不上主色：它不常用，按错了代价大；进去直接打开结算弹窗
      ...(lease ? [{ label: '退租结算', to: { path: `/leases/${lease.id}`, query: { action: 'checkout' } } }] : []),
    ]
  }
  if (room.status === 'vacant') return [{ label: '立即出租', to: { path: '/leases/create', query: { room_id: room.id } } }, detail]
  if (room.status === 'booked') return lease ? [{ label: '打开合同', to: `/leases/${lease.id}` }, detail] : [detail]
  if (room.status === 'repairing') return [{ label: '查看工单', to: { path: '/repairs', query: { room_id: room.id, room_no: room.room_no } } }, detail]
  return [detail]
})

const todos = computed(() => {
  const list = []
  const o = owed.value
  if (o.amount > 0) {
    list.push({
      key: 'owed', red: true,
      title: `${moneyBrief(o.amount)} 还没收齐`,
      sub: o.overdue ? `${o.households} 户 · ${o.overdue} 笔已逾期，最长 ${o.maxDays} 天` : `${o.households} 户 · 都还没到逾期`,
    })
  }
  const vacant = allRooms.value
    .filter((r) => r.status === 'vacant' && r.board?.vacant_days != null)
    .sort((a, b) => b.board.vacant_days - a.board.vacant_days)[0]
  if (vacant) {
    list.push({ key: 'vacant', title: `${vacant.room_no} ${vacantText(vacant.board.vacant_days)}`, sub: `${courtyardNameOf(vacant)} · 月租 ${moneyBrief(vacant.rent_price)}，是现在空得最久的一间` })
  }
  allRooms.value.filter((r) => r.status === 'repairing').slice(0, 2).forEach((r) => {
    const repair = r.board?.open_repair
    list.push({
      key: 'repair-' + r.id,
      title: repair?.days != null ? `${r.room_no} 维修 ${repair.days} 天未完工` : `${r.room_no} 维修中`,
      sub: repair ? [repair.title, repair.handler_name].filter(Boolean).join(' · ') : `${courtyardNameOf(r)} · 没有在办的报修单`,
    })
  })
  return list
})

function showVacant() {
  filterStatus.value = 'vacant'
  view.value = 'grid'
}

const overviewActions = computed(() => [
  // 没欠款、没空房时这两个按钮点了也没东西看：不摆
  ...(owed.value.amount ? [{ label: owed.value.overdue ? '去催缴' : '看谁没交', to: owed.value.overdue ? '/bills?status=overdue' : '/bills?status=unpaid' }] : []),
  ...(boardStats.value.vacant ? [{ label: '看空置房', run: showVacant }] : []),
])

// ---------------------------------------------------------------- 网格视图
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
  { label: '全部', value: '', count: scopedRooms.value.length },
  ...Object.entries(ROOM_STATUS).map(([value, entry]) => ({ label: entry.label, value, count: scopedCounts.value[value] || 0, color: entry.color })),
])

// 黄框 = 该跟进续约：口径归后端 succession.needs_renewal_follow_up（提醒天数取系统参数、已续约的不算），
// 和工作台「N 天内到期」数得上。以前这里写死 120 天，已经续了约的也框上
const isExpiringSoon = (room) => room.status === 'rented' && Boolean(room.board?.needs_renewal)
// 天数取看板接口一起给的（黄框真正用的那个），老接口没有时退回系统参数
const reminderDays = computed(() => boardReminderDays.value ?? (Number(meta.config?.reminder_days?.value) || 30))

// 房间越多，方块列越多、单格越小：让一个院落始终在一个屏幕高度内铺满宽度，而不是拉成长条
const lotCols = (courtyard) => (courtyard.rooms.length >= 12 ? 'cols-4' : '')
const filteredRooms = (courtyard) => courtyard.rooms.filter((room) => (!filterStatus.value || room.status === filterStatus.value) && matchesKeyword(room))
const countBy = (courtyard, status) => courtyard.rooms.filter((room) => room.status === status).length
const occupancyOf = (courtyard) => {
  const rentable = courtyard.rooms.filter((room) => room.status !== 'disabled').length
  return rentable ? Math.round((countBy(courtyard, 'rented') / rentable) * 100) : 0
}

function roomClass(room) {
  const classes = ['is-' + room.status]
  if (isExpiringSoon(room)) classes.push('is-soon')
  if (room.current_lease?.expired) classes.push('is-overdue')
  return classes
}

const tenantOf = (room) => (room.status === 'rented' ? room.current_lease?.tenant_name || '' : '')

// 方块副标题只回答「这间房最该看到的一个数」：在租看剩余天数，空置看面积，
// 其余状态回落到枚举标签——不自造「维修」这类短写，否则同一个状态会有两份文案。
function roomSub(room) {
  const lease = room.current_lease
  if (room.status === 'rented' && lease) {
    if (lease.expired) return '已到期'
    if (!lease.end_date) return '—'
    const left = daysBetween(todayStr(), lease.end_date)
    return left > 0 ? `还剩 ${left} 天` : '今天到期'
  }
  if (room.status === 'booked') return lease?.end_date ? lease.end_date.slice(5) : ROOM_STATUS.booked.label
  if (room.status === 'vacant') return room.area ? room.area + ' m²' : ROOM_STATUS.vacant.label
  return ROOM_STATUS[room.status]?.label || room.status
}

function roomTitle(room) {
  const lease = room.current_lease
  const parts = [room.room_no, ROOM_STATUS[room.status]?.label]
  if (lease?.tenant_name) parts.push(lease.tenant_name)
  if (room.rent_price) parts.push(money(room.rent_price))
  if (room.status === 'vacant') parts.push('点击新签合同')
  return parts.filter(Boolean).join(' · ')
}

// 方块是按钮，读屏要读出它是什么、能干什么：光有 title 是不够的
function roomAria(room) {
  const parts = [room.room_no, ROOM_STATUS[room.status]?.label]
  if (room.current_lease?.tenant_name && room.status !== 'vacant') parts.push(room.current_lease.tenant_name)
  if (room.status === 'vacant' && room.rent_price) parts.push('月租 ' + money(room.rent_price))
  if (arrearsOf(room) > 0) parts.push('欠 ' + money(arrearsOf(room)))
  parts.push(room.status === 'vacant' ? '点击新签合同' : '查看详情和操作')
  return parts.filter(Boolean).join('，')
}

const goManageRooms = (courtyardId, editLayout = false) => {
  const id = courtyardId ?? (selectedCourtyard.value !== 'all' ? selectedCourtyard.value : null)
  if (id == null) return router.push('/rooms')
  const query = { courtyard_id: String(id) }
  if (editLayout) query.layout = '1'
  router.push({ path: '/rooms', query })
}
const rentThis = (room) => router.push({ path: '/leases/create', query: { room_id: room.id } })

// 空置房的下一步就是把它租出去，所以直接进新签合同；其余状态从右侧出抽屉，不跳页
const openRoom = (room) => {
  if (room.status === 'vacant') return rentThis(room)
  selectedRoomId.value = room.id
}

// 视图、院落、筛选、搜索写进地址栏（replace，不新增历史）：点进详情再返回、刷新，都还是这一屏
watch([view, activeCourtyardId, filterStatus, selectedCourtyard, keyword], () => {
  if (!router?.replace || route?.path !== ownPath) return
  const next = { ...(route?.query || {}) }
  const put = (key, value) => { if (value) next[key] = String(value); else delete next[key] }
  put('view', view.value)
  put('court', view.value === 'plan' ? activeCourtyardId.value : null)
  put('status', view.value === 'grid' ? filterStatus.value : null)
  put('courtyard', view.value === 'grid' && selectedCourtyard.value !== 'all' ? selectedCourtyard.value : null)
  put('keyword', view.value === 'grid' ? keyword.value.trim() : null)
  const same = Object.keys(next).length === Object.keys(route?.query || {}).length
    && Object.entries(next).every(([key, value]) => String(route.query[key]) === value)
  if (!same) {
    ownRouteWrite = querySnapshot(next)
    router.replace({ query: next }).catch(() => { ownRouteWrite = '' })
  }
})

let loadVersion = 0
const load = async () => {
  const version = ++loadVersion
  loading.value = true
  loadError.value = null
  try {
    const data = await getRoomBoard()
    if (version !== loadVersion) return
    courtyards.value = data.courtyards || []
    boardReminderDays.value = Number.isFinite(data.reminder_days) ? data.reminder_days : null
    if (!courtyards.value.some((c) => c.id === activeCourtyardId.value)) activeCourtyardId.value = courtyards.value[0]?.id ?? null
  } catch (error) {
    if (version === loadVersion) loadError.value = error
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

onMounted(load)
onBeforeUnmount(() => { ++loadVersion })

defineExpose({ courtyards, filterStatus, selectedCourtyard, keyword, view, heatOn, isNarrow, drawerOpen, selectedRoomId, activeCourtyardId, floor, owed, todos, detailRows, detailActions, filteredRooms, rentThis, goManageRooms, load })
</script>

<style scoped>
/* ── 页头日期 ───────────────────────────────────────────────── */
.floor-date { display: inline-flex; align-items: center; gap: var(--sp-1); min-height: var(--control-height); padding: var(--sp-0) var(--sp-15); border: 1px solid var(--border); border-radius: var(--radius-control); background: var(--card); color: var(--text-secondary); font-size: var(--fs-sm); white-space: nowrap; }
.floor-date i { width: 1px; height: 14px; background: var(--line); }

/* ── 视图条 ─────────────────────────────────────────────────── */
.floor-bar { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: var(--sp-15); margin-bottom: var(--sp-15); }
.floor-courts { min-width: 0; }
.floor-tools { display: flex; align-items: center; gap: var(--sp-1); margin-left: auto; }
.floor-heat { display: inline-flex; align-items: center; gap: var(--sp-1); min-height: var(--control-height); padding: var(--sp-0) var(--sp-15); border: 1px solid var(--border); border-radius: var(--radius-control); background: var(--card); color: var(--text-secondary); font-size: var(--fs-sm); cursor: pointer; }
.floor-switch { position: relative; width: 30px; height: 18px; border-radius: 999px; background: var(--line); transition: background var(--dur-fast) var(--ease-out); }
.floor-switch::after { content: ''; position: absolute; top: 2px; /* token-ok: 开关滑块的内缩，图形不是间距 */ left: 2px; /* token-ok: 同上 */ width: 14px; height: 14px; border-radius: 50%; background: var(--card); transition: transform var(--dur-fast) var(--ease-out); }
.floor-switch.is-on { background: var(--danger); }
.floor-switch.is-on::after { transform: translateX(12px); }

/* ── 主区：平面 + 检视器 ─────────────────────────────────────── */
.floor-wrap { display: grid; grid-template-columns: minmax(0, 1fr) 22rem; gap: var(--sp-2); align-items: start; }
.floor-card, .floor-inspector { min-width: 0; background: var(--card); border: 1px solid var(--border); border-radius: var(--radius); }
.floor-card-head { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-15); padding: var(--sp-15) var(--sp-25); }
.floor-card-title { display: flex; align-items: baseline; flex-wrap: wrap; gap: var(--sp-05) var(--sp-15); min-width: 0; }
.floor-card-title h2 { font-size: var(--fs-section); font-weight: 650; letter-spacing: -.015em; color: var(--text-title); }
.floor-card-title span { font-size: var(--fs-xs); color: var(--text-muted); }
.floor-card-link { flex: none; white-space: nowrap; }
.floor-stage { padding: var(--sp-0) var(--sp-25) var(--sp-2); }
.floor-defs { position: absolute; width: 0; height: 0; overflow: hidden; }
.floor-hatch-stripe { fill: var(--warning-soft); }
.floor-dot { fill: var(--text-muted); opacity: .3; }

/* 平面图本体：格子之间露出的深色底就是墙线 */
.floor { --floor-row: 118px; display: grid; gap: 2px; /* token-ok: 墙线宽度，图形不是间距 */ padding: 2px; /* token-ok: 外墙线宽度 */ background: var(--text-title); border-radius: var(--radius-xs); }
/* 没摆布局时房间只是按号排开，不画墙：每间自带边框，空出来的格子就是空白，不露深色底 */
.floor.is-loose { grid-template-columns: repeat(auto-fill, minmax(9rem, 1fr)); grid-auto-rows: minmax(var(--floor-row), auto); gap: var(--sp-1); padding: var(--sp-0); background: transparent; }
.floor.is-loose .floor-room { border: 1px solid var(--border); border-radius: var(--radius-xs); }
.floor.is-loose .floor-room.is-vacant { border: 1.5px dashed var(--text-muted); outline: 0; }
.floor.is-loose .floor-room.is-vacant.is-selected { outline: 2px solid var(--text-title); outline-offset: -2px; }
.floor-room { position: relative; display: flex; flex-direction: column; gap: 1px; /* token-ok: 行距微调 */ min-width: 0; padding: var(--sp-1) var(--sp-1) var(--sp-1) var(--sp-15); border: 0; border-radius: 0; background: var(--card); color: var(--text-title); text-align: left; font: inherit; cursor: pointer; overflow: hidden;
  transition: transform var(--dur-fast) var(--ease-out), box-shadow var(--dur-fast) var(--ease-out), background var(--dur-base) var(--ease-out); }
/* 格子按顺序落位：错峰封顶 16 格（约 220ms），大院子不会拖出两秒的尾巴；简洁模式只淡入 */
.floor-room { --arrive-y: 6px; animation: app-arrive var(--dur-slow) var(--ease-out) backwards; animation-delay: calc(min(var(--i, 0), 16) * 14ms); }
html.simple-mode .floor-room { animation-name: app-fade; }
.floor-room > * { position: relative; }
/* 状态色条贴在房间左墙 */
.floor-room::before { content: ''; position: absolute; inset-block: 0; inset-inline-start: 0; width: 3px; /* token-ok: 状态色条宽度 */ background: var(--text-muted); z-index: 1; }
/* 悬停只给投影：墙体网格里抬 2px 会在格子下面露出一条墙缝；触屏点完也不会「粘」在抬起的状态 */
@media (hover: hover) { .floor-room:hover { z-index: 3; box-shadow: var(--shadow-hover); } }
.floor-room:active { background: var(--fill); }
.floor-room.is-selected, .floor-room:focus-visible { z-index: 4; outline: 2px solid var(--text-title); outline-offset: -2px; }
.floor-texture { position: absolute !important; inset: 0; width: 100%; height: 100%; pointer-events: none; }

.floor-room-no { font-size: var(--fs-sm); font-weight: 650; letter-spacing: -.01em; font-variant-numeric: tabular-nums; white-space: nowrap; }
.floor-room-who { font-size: var(--fs-2xs); color: var(--text-secondary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.floor-room-end, .floor-room-tag { font-size: var(--fs-2xs); color: var(--text-muted); font-variant-numeric: tabular-nums; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.floor-room-end.is-late { color: var(--danger); }
.floor-room-rent { margin-top: auto; padding-top: var(--sp-05); font-size: var(--fs-sm); font-weight: 650; font-variant-numeric: tabular-nums; white-space: nowrap; }
.floor-room-rent small { margin-left: 1px; /* token-ok: 单位贴着数字 */ font-size: var(--fs-2xs); font-weight: 400; color: var(--text-muted); }
.floor-room-cta { font-size: var(--fs-2xs); font-weight: 600; color: var(--primary-ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.floor-room-cta.is-repair { color: var(--warning); }
.floor-room-owed { position: absolute !important; top: var(--sp-1); right: var(--sp-1); font-size: var(--fs-2xs); font-weight: 600; color: var(--danger); font-variant-numeric: tabular-nums; white-space: nowrap; }

.floor-room.is-rented::before { background: var(--success); }
/* 不直接用 --info-soft：暗色下它是半透明的，会透出底下的墙线色，方块变成一块亮板 */
.floor-room.is-booked { background: color-mix(in srgb, var(--info) 12%, var(--card)); }
.floor-room.is-booked::before { background: var(--info); }
/* 空置是「洞」：浅底 + 虚线内框，虚线用 --text-muted 才看得见 */
.floor-room.is-vacant { background: var(--fill); outline: 1.5px dashed var(--text-muted); outline-offset: -1px; }
.floor-room.is-vacant::before { background: transparent; }
.floor-room.is-vacant:hover { background: var(--card); }
.floor-room.is-vacant .floor-room-no { color: var(--text-secondary); }
.floor-room.is-vacant.is-selected { outline: 2px solid var(--text-title); outline-offset: -2px; }
.floor-room.is-repairing::before { background: var(--warning); }
.floor-room.is-disabled { background: var(--fill-hover); }
.floor-room.is-disabled::before { background: var(--border); }
.floor-room.is-disabled .floor-room-no { color: var(--text-muted); }

/* 欠费热力：在租房的底色按欠费额加深，字压回标题色才读得清。
   底色的过渡在 .floor-room 上；这四处文字跟着底色一起变，不然底色还在渐变、字已经跳了 */
.floor-room-who, .floor-room-end, .floor-room-rent small, .floor-room-owed { transition: color var(--dur-base) var(--ease-out); }
.floor-wrap.is-heat .floor-room.is-rented { background: color-mix(in srgb, var(--danger) var(--heat, 0%), var(--card)); }
.floor-wrap.is-heat .floor-room[data-arrears] .floor-room-who,
.floor-wrap.is-heat .floor-room[data-arrears] .floor-room-end,
.floor-wrap.is-heat .floor-room[data-arrears] .floor-room-rent small,
.floor-wrap.is-heat .floor-room[data-arrears] .floor-room-owed { color: var(--text-title); }

/* 天井 */
.floor-yard { position: relative; display: grid; place-content: center; gap: var(--sp-05); text-align: center; background: var(--fill-hover); overflow: hidden; }
.floor-yard > span { position: relative; }
.floor-yard-name { font-size: var(--fs-lg); font-weight: 650; letter-spacing: -.02em; color: var(--text-secondary); }
.floor-yard-stat { font-size: var(--fs-2xs); color: var(--text-muted); }

.floor-hint { margin-top: var(--sp-15); font-size: var(--fs-xs); color: var(--text-muted); }
.floor-hint + .floor { margin-top: var(--sp-1); }

/* 图例 */
.floor-legend { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-1) var(--sp-2); padding: var(--sp-15) var(--sp-25) var(--sp-2); border-top: 1px solid var(--line-soft); font-size: var(--fs-2xs); color: var(--text-secondary); }
.floor-legend span { display: inline-flex; align-items: center; gap: var(--sp-05); }
.floor-legend-tail { margin-left: auto; color: var(--text-muted); }
.floor-heat-note { color: var(--danger); }
.floor-swatch { width: 12px; height: 12px; border: 1px solid var(--border); flex: none; }
.floor-swatch.is-rented { background: var(--card); border-left: 3px solid var(--success); }
.floor-swatch.is-vacant { background: var(--fill); border-style: dashed; border-color: var(--text-muted); }
.floor-swatch.is-booked { background: var(--info-soft); border-left: 3px solid var(--info); }
.floor-swatch.is-repairing { background: var(--warning-soft); border-left: 3px solid var(--warning); }
.floor-swatch.is-disabled { background: var(--fill-hover); }
.floor-swatch.is-heat { background: color-mix(in srgb, var(--danger) 45%, var(--card)); border-color: var(--danger-border); }

/* ── 检视器 ─────────────────────────────────────────────────── */
.floor-inspector { position: sticky; top: var(--sp-2); }
.floor-inspector-head { position: relative; padding: var(--sp-2) var(--sp-25) var(--sp-0); }
.floor-inspector-close { position: absolute; top: var(--sp-15); right: var(--sp-15); }
.floor-eyebrow { font-size: var(--fs-2xs); color: var(--text-muted); letter-spacing: .04em; }
.floor-inspector-head h2 { margin-top: var(--sp-05); font-size: clamp(var(--fs-section), 2vw, var(--fs-kpi)); font-weight: 650; letter-spacing: -.025em; color: var(--text-title); font-variant-numeric: tabular-nums; }
.floor-sub { margin-top: var(--sp-05); font-size: var(--fs-xs); color: var(--text-muted); }
.floor-inspector-body { padding: var(--sp-2) var(--sp-25) var(--sp-25); }
/* 换一间房（或回到概览）时检视器内容重播一次淡入：模板里按房间给 key */
.floor-inspector-body, .floor-inspector-head { --arrive-y: 4px; animation: app-arrive var(--dur-base) var(--ease-out); }
html.simple-mode :is(.floor-inspector-body, .floor-inspector-head) { animation-name: app-fade; }

.floor-kpis { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 1px; /* token-ok: 发丝线 */ margin-bottom: var(--sp-15); background: var(--line-soft); border: 1px solid var(--line-soft); border-radius: var(--radius-sm); overflow: hidden; }
.floor-kpis div { display: flex; flex-direction: column; gap: 2px; /* token-ok: 数字与标签贴近 */ padding: var(--sp-1) var(--sp-15); background: var(--card); }
.floor-kpis b { font-size: var(--fs-section); font-weight: 650; letter-spacing: -.025em; color: var(--text-title); font-variant-numeric: tabular-nums; }
.floor-kpis span { font-size: var(--fs-2xs); color: var(--text-muted); }

.floor-todos { list-style: none; margin: var(--sp-0); padding: var(--sp-0); }
.floor-todos li { position: relative; display: flex; flex-direction: column; gap: 2px; /* token-ok: 标题与说明贴近 */ padding: var(--sp-1) var(--sp-0) var(--sp-1) var(--sp-2); border-bottom: 1px solid var(--line-soft); font-size: var(--fs-xs); }
.floor-todos li::before { content: ''; position: absolute; left: 0; top: calc(var(--sp-1) + 6px); width: 6px; height: 6px; border-radius: 50%; background: var(--warning); }
.floor-todos li.is-red::before { background: var(--danger); }
.floor-todos li.is-quiet::before { background: var(--success); }
.floor-todos strong { font-weight: 600; color: var(--text-title); }
.floor-todos small { font-size: var(--fs-2xs); color: var(--text-muted); }


/* ── 网格视图 ───────────────────────────────────────────────── */
.board-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-15); margin-bottom: var(--sp-2); }
.board-courtyard-select { width: 160px; }
.board-search { width: 220px; }

.board-plans { display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: var(--sp-2); align-items: start; }
/* 房间多的院落横跨整行：它才是这页的主体，不该和 1 间的院子等宽 */
.plan-card.is-wide { grid-column: 1 / -1; }
.plan-card { background: var(--card); border: 1px solid var(--border); border-radius: var(--radius); padding: var(--sp-2); min-width: 0; }
.plan-head.panel-header { align-items: baseline; gap: var(--sp-1); padding-bottom: var(--sp-15); border-bottom: 1px solid var(--line); margin-bottom: var(--sp-15); }
.plan-head.panel-header h2 { font-weight: 700; letter-spacing: -.02em; }
.plan-count { font-size: var(--fs-sm); color: var(--text-muted); }
.plan-rate { margin-left: auto; font-size: var(--fs-sm); color: var(--text-muted); }
.plan-rate b { color: var(--primary-ink); font-weight: 700; }

.plan-lot { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--sp-1); }
.plan-lot.cols-4 { grid-template-columns: repeat(4, minmax(0, 1fr)); }

.plan-room { position: relative; display: flex; flex-direction: column; align-items: flex-start; justify-content: space-between; gap: var(--sp-05); container-type: inline-size;
  min-height: 92px; padding: var(--sp-15) var(--sp-15) var(--sp-15) var(--sp-2); border: 1px solid var(--line); border-radius: var(--radius-control);
  background: var(--card); text-align: left; cursor: pointer;
  transition: border-color var(--dur-fast) var(--ease-out), box-shadow var(--dur-fast) var(--ease-out), transform var(--dur-fast) var(--ease-out); }
/* 状态色条贴在左墙：比整块上色安静，一屏十几个方块时才读得出「谁在租」 */
.plan-room::before { content: ''; position: absolute; inset-block: 0; inset-inline-start: 0; width: 3px; /* token-ok: 状态色条宽度，图形不是间距 */ border-radius: var(--radius-control) 0 0 var(--radius-control); background: var(--text-muted); }
.plan-room-no { font-size: clamp(var(--fs-sm), 9cqi, var(--fs-lg)); font-weight: 700; letter-spacing: -.02em; line-height: 1; white-space: nowrap; }
.plan-room-tenant { width: 100%; font-size: var(--fs-2xs); line-height: 1.2; color: inherit; white-space: nowrap; overflow: hidden; }
/* 空置方的租金：格子窄时按容器宽度缩，金额不能折行，折了会被读成两个数。
   min-width: 0 是必须的：flex 子项默认 min-width:auto，nowrap 文本会把格子撑破。 */
.plan-room-rent { min-width: 0; max-width: 100%; font-size: clamp(var(--fs-2xs), 9cqi, var(--fs-sm)); font-weight: 650; line-height: 1.15; color: var(--primary-ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.plan-room-sub { font-size: var(--fs-2xs); line-height: 1; font-variant-numeric: tabular-nums; }
@media (hover: hover) { .plan-room:hover { border-color: var(--border); box-shadow: var(--shadow-hover); } html:not(.simple-mode) .plan-room:hover { transform: translateY(-1px); } }
@media (prefers-reduced-motion: no-preference) { .plan-room:active { scale: .98; } }
.plan-room.is-rented { background: var(--card); border-color: var(--line); }
.plan-room.is-rented .plan-room-sub { color: var(--text-muted); }
/* 左边色条就是房态本身，颜色与 ROOM_STATUS 和平面视图同一套：绿=在租、灰=空置、蓝=预订、琥珀=维修 */
.plan-room.is-rented::before { background: var(--success); }
.plan-room.is-vacant { background: var(--fill); border: 1.5px dashed var(--text-muted); }
.plan-room.is-vacant::before { background: var(--text-muted); }
.plan-room.is-vacant .plan-room-no { color: var(--text-secondary); font-weight: 600; }
.plan-room.is-vacant .plan-room-sub { color: var(--text-muted); }
.plan-room.is-booked { background: var(--info-soft); border-color: var(--info); }
.plan-room.is-booked::before { background: var(--info); }
.plan-room.is-booked .plan-room-no { color: var(--info); }
.plan-room.is-booked .plan-room-sub { color: var(--info); }
.plan-room.is-repairing { background: var(--warning-soft); border-color: var(--warning-border); }
.plan-room.is-repairing::before { background: var(--warning); }
.plan-room.is-repairing .plan-room-no { color: var(--warning); }
.plan-room.is-repairing .plan-room-sub { color: var(--warning); }
/* 停用是「这间房不参与经营」：比空置更弱一档——实线浅边、色条压到最淡 */
.plan-room.is-disabled { background: var(--card); border-color: var(--line); }
.plan-room.is-disabled::before { background: var(--line); }
.plan-room.is-disabled .plan-room-no { color: var(--text-muted); }
.plan-room.is-disabled .plan-room-sub { color: var(--text-muted); }
.plan-room.is-soon { box-shadow: inset 0 0 0 2px var(--warning); }
.grid-legend { display: flex; flex-wrap: wrap; gap: var(--sp-1) var(--sp-25); margin: var(--sp-15) var(--sp-0) var(--sp-0); color: var(--text-muted); font-size: var(--fs-xs); }
.grid-legend span { display: inline-flex; align-items: center; gap: var(--sp-05); }
.grid-swatch { display: inline-block; width: 14px; height: 14px; border-radius: var(--radius-xs); background: var(--card); }
.grid-swatch.is-soon { box-shadow: inset 0 0 0 2px var(--warning); }
.grid-swatch.is-overdue { box-shadow: inset 0 0 0 1px var(--line); background: var(--danger-soft); }
.plan-room.is-overdue .plan-room-sub { color: var(--danger); font-weight: 700; }

.plan-foot { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--sp-15); margin-top: var(--sp-15); padding-top: var(--sp-1); border-top: 1px dashed var(--line); font-size: var(--fs-xs); color: var(--text-muted); }
.plan-foot-strong { color: var(--primary-ink); font-weight: 600; }
.plan-foot-tail { margin-left: auto; }

@media (max-width: 1279px) {
  .floor-wrap { grid-template-columns: minmax(0, 1fr); }
  .floor-inspector { position: static; }
}
@media (max-width: 1100px) { .board-plans { grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); } }
@media (max-width: 767px) {
  .floor-date { display: none; }
  .floor-tools { margin-left: 0; }
  .floor-card-head, .floor-legend { padding-inline: var(--sp-15); }
  .floor-stage { padding: var(--sp-0) var(--sp-15) var(--sp-15); }
  /* 手机上一格只剩六七十像素：只留房号和月租，欠费用右上角的红点提示，细节点开看检视器 */
  .floor { --floor-row: 64px; }
  .floor-room { padding: var(--sp-05) var(--sp-05) var(--sp-05) var(--sp-1); }
  .floor-room-who, .floor-room-end, .floor-room-tag, .floor-room-cta, .floor-room-rent small { display: none; }
  .floor-room-no, .floor-room-rent { font-size: var(--fs-2xs); }
  .floor-room-owed { font-size: 0; top: var(--sp-05); right: var(--sp-05); width: 6px; height: 6px; border-radius: 50%; background: var(--danger); }
  .floor-yard-stat { display: none; }
  .floor-yard-name { font-size: var(--fs-sm); }
  .board-plans { grid-template-columns: minmax(0, 1fr); }
  /* .plan-lot.cols-4 的特异性比 .plan-lot 高，这里必须带上 .cols-4 才压得住 */
  .plan-lot, .plan-lot.cols-4 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
</style>
