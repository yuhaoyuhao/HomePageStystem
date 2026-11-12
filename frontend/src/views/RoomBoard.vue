<template>
  <div class="room-board-page">
    <PageHeader title="院落平面" description="每个院落一张平面图 · 方块即房间 · 虚线空格是当前可出租的房">
      <template #actions>
        <div class="actions">
          <UButton color="neutral" variant="outline" icon="i-lucide-house" @click="goManageRooms">管理房间</UButton>
          <UButton color="primary" icon="i-lucide-plus" @click="router.push('/leases/create')">新签合同</UButton>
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
      <!-- 概览条：四个结论数字 + 一条按占比分段的色带。色带的段宽就是各状态的真实占比 -->
      <div class="kpi-strip">
        <div class="kpi-item">
          <p class="kpi-label">房间总数</p>
          <p class="kpi-value">{{ boardStats.total }}<small>间</small></p>
          <p class="kpi-note">{{ courtyards.length }} 个院落</p>
        </div>
        <div class="kpi-item">
          <p class="kpi-label">在租</p>
          <p class="kpi-value">{{ boardStats.rented }}<small>间</small></p>
          <p class="kpi-note">在住率 {{ boardStats.occupancy == null ? '—' : boardStats.occupancy + '%' }}</p>
        </div>
        <div class="kpi-item">
          <p class="kpi-label">空置可租</p>
          <p class="kpi-value">{{ boardStats.vacantCount }}<small>间</small></p>
          <p class="kpi-note">空置率 {{ boardStats.vacantRate }}%</p>
        </div>
        <div class="kpi-item">
          <p class="kpi-label">120 天内到期</p>
          <p class="kpi-value" :class="{ 'is-warn': boardStats.soon > 0 }">{{ boardStats.soon }}<small>间</small></p>
          <p class="kpi-note">需提前谈续约</p>
        </div>
        <div class="kpi-item kpi-track-item">
          <i class="board-track">
            <em v-for="seg in trackSegments" :key="seg.key" :style="{ flexGrow: seg.count, background: seg.color }" />
          </i>
          <p class="kpi-note">在住 {{ boardStats.occupancy == null ? '—' : boardStats.occupancy + '%' }}</p>
        </div>
      </div>

      <!-- 图例只解释「状态以外」的东西：120 天内到期是时间维度，不是房态。
           四种房态的颜色由下方筛选 tab 上的圆点承担，不必在这里再列一遍——
           两处都列，读的人要在两个地方对同一组颜色。 -->
      <div class="board-legend">
        <span class="legend-item">
          <i class="legend-swatch swatch-soon" />120 天内到期（琥珀内环）
        </span>
        <span class="legend-hint">方块内小字为剩余天数、月租或面积 · 点空置方块直接签约</span>
      </div>

      <div class="board-toolbar">
        <FilterTabs v-model="filterStatus" :items="statusTabs" class="board-status-tabs" label="按房态筛选" />
        <USelect v-model="selectedCourtyard" :items="courtyardOptions" value-key="value" class="board-courtyard-select" aria-label="选择院落" />
        <UInput v-model="keyword" icon="i-lucide-search" placeholder="房号或租客" class="board-search" aria-label="搜索房间" />
      </div>

      <div class="board-plans">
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
    </template>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getRoomBoard } from '../api'
import { daysBetween, money, ROOM_STATUS, todayStr } from '../utils/format'
import PageHeader from '../components/ui/PageHeader.vue'
import LoadState from '../components/ui/LoadState.vue'
import FilterTabs from '../components/ui/FilterTabs.vue'

const router = useRouter()
const route = useRoute()
const courtyards = ref([])
const loading = ref(true)
const loadError = ref(null)
const statusFromQuery = () => {
  const status = route?.query?.status
  return typeof status === 'string' && Object.hasOwn(ROOM_STATUS, status) ? status : ''
}
const filterStatus = ref(statusFromQuery())
watch(() => route?.query?.status, () => { filterStatus.value = statusFromQuery() })
const selectedCourtyard = ref('all')
const keyword = ref('')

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

const boardStats = computed(() => {
  const rooms = (courtyards.value || []).flatMap((c) => c.rooms || [])
  const rentable = rooms.filter((r) => r.status !== 'disabled').length
  const rented = rooms.filter((r) => r.status === 'rented').length
  const vacant = rooms.filter((r) => r.status === 'vacant')
  return {
    total: rooms.length,
    vacantCount: vacant.length,
    vacantRate: rooms.length ? Math.round((vacant.length / rooms.length) * 1000) / 10 : 0,
    rented,
    soon: rooms.filter(isExpiringSoon).length,
    occupancy: rentable ? Math.round((rented / rentable) * 100) : null,
  }
})

// 120 天是业务口径（提前谈续约），不是随手取的阈值
function isExpiringSoon(room) {
  const end = room.current_lease?.end_date
  if (!end || room.status !== 'rented') return false
  const days = daysBetween(todayStr(), end)
  return days >= 0 && days <= 120
}

const trackSegments = computed(() => Object.entries(ROOM_STATUS)
  .map(([key, entry]) => ({ key, count: boardStats.value ? (courtyards.value || []).flatMap((c) => c.rooms || []).filter((r) => r.status === key).length : 0, color: entry.color }))
  .filter((seg) => seg.count > 0))

// 房间越多，方块列越多、单格越小：让一个院落始终在一个屏幕高度内铺满宽度，而不是拉成长条
const lotCols = (courtyard) => {
  const n = courtyard.rooms.length
  if (n >= 12) return 'cols-4'
  return ''
}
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
    return daysBetween(todayStr(), lease.end_date) + ' 天'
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
  if (room.status === 'vacant' && room.rent_price) parts.push('月租 ' + money(room.rent_price))
  parts.push(room.status === 'vacant' ? '点击新签合同' : '查看房间详情')
  return parts.filter(Boolean).join('，')
}

const goManageRooms = () => {
  router.push(selectedCourtyard.value !== 'all'
    ? { path: '/rooms', query: { courtyard_id: selectedCourtyard.value } }
    : '/rooms')
}
const rentThis = (room) => router.push({ path: '/leases/create', query: { room_id: room.id } })

// 空置房的下一步就是把它租出去，所以直接进新签合同；其余状态先看详情再决定
const openRoom = (room) => {
  if (room.status === 'vacant') return rentThis(room)
  router.push(`/rooms/${room.id}`)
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
.kpi-value small { font-size: var(--fs-xs); font-weight: 500; color: var(--text-muted); margin-left: var(--sp-05); letter-spacing: 0; }
.kpi-value.is-warn { color: var(--warning); }
.kpi-track-item { flex: 2 1 14rem; display: flex; flex-direction: column; justify-content: center; gap: var(--sp-05); }
.board-track { display: flex; width: 100%; height: 8px; border-radius: 999px; overflow: hidden; background: var(--fill-hover); }
.board-track em { display: block; height: 100%; }

.board-legend { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-1) var(--sp-3); margin-bottom: var(--sp-15); font-size: var(--fs-sm); color: var(--text-secondary); }
.legend-item { display: inline-flex; align-items: center; gap: var(--sp-1); }
.legend-swatch { width: 12px; height: 12px; border-radius: var(--radius-xs); flex-shrink: 0; }
.swatch-soon { background: var(--primary); box-shadow: inset 0 0 0 2px var(--warning); }
.legend-hint { margin-left: auto; color: var(--text-muted); font-size: var(--fs-xs); }

.board-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-15); margin-bottom: var(--sp-2); }
.board-courtyard-select { width: 160px; }
.board-search { width: 220px; }

.board-plans { display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: var(--sp-2); align-items: start; }
/* 房间多的院落横跨整行：它才是这页的主体，不该和 1 间的院子等宽 */
.plan-card.is-wide { grid-column: 1 / -1; }
.plan-card { background: var(--card); border: 1px solid var(--border); border-radius: var(--radius); padding: var(--sp-2); min-width: 0; }
/* 复用全局 .panel-header 的形态（标题不拆词、右侧信息不挤扁），
   这里只留院落平面自己的差异：底部分隔线、标题与统计按基线对齐 */
.plan-head.panel-header { align-items: baseline; gap: var(--sp-1); padding-bottom: var(--sp-15); border-bottom: 1px solid var(--line); margin-bottom: var(--sp-15); }
.plan-head.panel-header h2 { font-weight: 700; letter-spacing: -.02em; }
.plan-count { font-size: var(--fs-sm); color: var(--text-muted); }
.plan-rate { margin-left: auto; font-size: var(--fs-sm); color: var(--text-muted); }
.plan-rate b { color: var(--primary-ink); font-weight: 700; }

/* 平面图：房间是横向长方形（像一排平房），按房号顺序铺开 */
.plan-lot { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--sp-1); }
.plan-lot.cols-4 { grid-template-columns: repeat(4, minmax(0, 1fr)); }

.plan-room { position: relative; display: flex; flex-direction: column; align-items: flex-start; justify-content: space-between; gap: var(--sp-05); container-type: inline-size;
  min-height: 92px; padding: var(--sp-15) var(--sp-15) var(--sp-15) var(--sp-2); border: 1px solid var(--line); border-radius: var(--radius-control);
  background: var(--card); text-align: left; cursor: pointer;
  transition: border-color .14s ease, box-shadow .14s ease, transform .14s ease; }
/* 状态色条贴在左墙：比整块上色安静，一屏十几个方块时才读得出「谁在租」 */
.plan-room::before { content: ''; position: absolute; inset-block: 0; inset-inline-start: 0; width: 3px; /* token-ok: 状态色条宽度，图形不是间距 */ border-radius: var(--radius-control) 0 0 var(--radius-control); background: var(--text-muted); }
.plan-room-no { font-size: clamp(var(--fs-sm), 9cqi, var(--fs-lg)); font-weight: 700; letter-spacing: -.02em; line-height: 1; white-space: nowrap; }
.plan-room-tenant { width: 100%; font-size: var(--fs-2xs); line-height: 1.2; color: inherit; white-space: nowrap; overflow: hidden; }
/* 空置方的租金：这是「空房值多少钱」的答案，给主色才在一屏墨绿里被看见。
   格子窄时按容器宽度缩，字号下限 12px，超出用省略号——金额不能折行，折了会被读成两个数。
   min-width: 0 是必须的：flex 子项默认 min-width:auto，
   nowrap 文本的完整宽度会把格子撑破，overflow 就成了摆设。 */
.plan-room-rent { min-width: 0; max-width: 100%; font-size: clamp(var(--fs-2xs), 9cqi, var(--fs-sm)); font-weight: 650; line-height: 1.15; color: var(--primary-ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.plan-room-sub { font-size: var(--fs-2xs); line-height: 1; font-variant-numeric: tabular-nums; }
.plan-room:hover { border-color: var(--border); box-shadow: var(--shadow-hover); transform: translateY(-1px); }
.plan-room.is-rented { background: var(--card); border-color: var(--line); }
.plan-room.is-rented .plan-room-sub { color: var(--text-muted); }
/* 左边色条就是房态本身：绿=在租、灰=空置、蓝=预订、赤=维修。
   颜色只表示状态，所以每档房态的条各走各的语义色，
   底色被「白底 + 虚线」统一之后，状态全靠这条 3px 的线读出来。 */
.plan-room.is-rented::before { background: var(--success); }
/* 空置是「洞」：灰底 + 虚线框，虚线用 --text-muted（白底 5.36:1）。
   原来虚线用 --border，在 --fill 底上只有 1.10:1——等于看不见，「哪间空着」就答不出来了。 */
.plan-room.is-vacant { background: var(--fill); border: 1.5px dashed var(--text-muted); }
.plan-room.is-vacant::before { background: var(--text-muted); }
.plan-room.is-vacant .plan-room-no { color: var(--text-secondary); font-weight: 600; }
.plan-room.is-vacant .plan-room-sub { color: var(--text-muted); }
.plan-room.is-booked { background: var(--info-soft); border-color: var(--info); }
.plan-room.is-booked::before { background: var(--info); }
.plan-room.is-booked .plan-room-no { color: var(--info); }
.plan-room.is-booked .plan-room-sub { color: var(--info); }
.plan-room.is-repairing { background: var(--danger-soft); border-color: var(--danger); }
.plan-room.is-repairing::before { background: var(--danger); }
.plan-room.is-repairing .plan-room-no { color: var(--danger); }
.plan-room.is-repairing .plan-room-sub { color: var(--danger); }
/* 停用是「这间房不参与经营」：比空置更弱一档——实线浅边、无色条、文字压到最轻。
   和空置的区别是「有没有虚线洞」和「有没有色条」，两档不能长得一样。 */
.plan-room.is-disabled { background: var(--card); border-color: var(--line); }
.plan-room.is-disabled::before { background: var(--line); }
.plan-room.is-disabled .plan-room-no { color: var(--text-muted); }
.plan-room.is-disabled .plan-room-sub { color: var(--text-muted); }
.plan-room.is-soon { box-shadow: inset 0 0 0 2px var(--warning); }
.plan-room.is-overdue .plan-room-sub { color: var(--danger); font-weight: 700; }

.plan-foot { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--sp-15); margin-top: var(--sp-15); padding-top: var(--sp-1); border-top: 1px dashed var(--line); font-size: var(--fs-xs); color: var(--text-muted); }
.plan-foot-strong { color: var(--primary-ink); font-weight: 600; }
.plan-foot-tail { margin-left: auto; }

@media (max-width: 1100px) { .board-plans { grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); } }
@media (max-width: 767px) {
  .board-plans { grid-template-columns: minmax(0, 1fr); }
  /* 手机上 4 列一格只剩 78px，房租号都放不下，会压到隔壁格子里。
     .plan-lot.cols-4 的特异性比 .plan-lot 高，这里必须带上 .cols-4 才压得住 */
  .plan-lot, .plan-lot.cols-4 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .kpi-track-item { flex: 1 1 100%; }
}
</style>
