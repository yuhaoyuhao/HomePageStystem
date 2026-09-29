<template>
  <div>
    <LoadFailed :error="loadFailed" description="房态数据加载失败，请检查网络后重试" @retry="load" />

    <!-- 首屏骨架：看板是房管员最常开的页面，不能等接口回来才见内容 -->
    <template v-if="loading">
      <div class="page-card mb-16"><el-skeleton animated :rows="1" /></div>
      <div class="page-card"><el-skeleton animated :rows="6" /></div>
    </template>

    <template v-else-if="!loadFailed">
    <!-- 状态统计条 -->
    <div class="page-card mb-16 board-toolbar">
      <div class="status-chips">
        <div v-for="s in statusChips" :key="s.key" class="status-chip" :class="{ active: filterStatus === s.key }" @click="toggleFilter(s.key)">
          <StateDot :color="s.color" />
          <span>{{ s.label }}</span>
          <b class="num">{{ total[s.key] || 0 }}</b>
        </div>
      </div>
      <el-button type="primary" plain size="default" @click="$router.push('/leases/create')">
        <el-icon><Plus /></el-icon>&nbsp;新签合同
      </el-button>
    </div>

    <!-- 院落分组卡片墙 -->
    <div v-for="cy in courtyards" :key="cy.id" class="mb-16">
      <div class="courtyard-head">
        <el-icon :color="SEMANTIC.primary" :size="18"><OfficeBuilding /></el-icon>
        <span class="cy-name">{{ cy.name }}</span>
        <span class="text-12 text-muted">{{ cy.address }}</span>
        <span class="text-12 text-muted" style="margin-left:auto">
          在租 {{ cy.status_count.rented }} · 空置 {{ cy.status_count.vacant }} · 共 {{ cy.rooms.length }} 间
        </span>
      </div>
      <el-row v-if="filteredRooms(cy).length" :gutter="14">
        <el-col v-for="room in filteredRooms(cy)" :key="room.id" :xs="12" :sm="8" :md="6" :lg="4" :xl="3" style="margin-bottom:14px">
          <div class="room-card" @click="$router.push(`/rooms/${room.id}`)">
            <div class="room-strip" :style="{ background: ROOM_STATUS[room.status]?.color }"></div>
            <div class="room-body">
              <div class="flex-between">
                <span class="room-no">{{ room.room_no }}</span>
                <StatusTag :map="ROOM_STATUS" :status="room.status" size="small" />
              </div>
              <div class="mt-8">
                <span class="room-price num">{{ money(room.rent_price, 0) }}</span>
                <span class="text-12 text-muted">/月</span>
                <span v-if="room.area" class="text-12 text-muted" style="margin-left:8px">{{ room.area }}m²</span>
              </div>
              <div class="mt-8 room-lease">
                <template v-if="room.current_lease">
                  <div class="tenant-line">
                    <span class="tenant-avatar">{{ (room.current_lease.tenant_name || '租')[0] }}</span>
                    <span class="text-13 tenant-name">{{ room.current_lease.tenant_name }}</span>
                  </div>
                  <div v-if="room.current_lease.expired" class="expired-hint">
                    <el-icon :size="12"><WarningFilled /></el-icon>
                    合同已于 {{ room.current_lease.end_date }} 到期，请办理退租或续约
                  </div>
                  <div v-else class="text-12 text-muted num">
                    {{ room.current_lease.end_date }} 到期<span v-if="daysLeft(room) != null"> · 剩 {{ daysLeft(room) }} 天</span>
                  </div>
                  <div v-if="daysLeft(room) != null && !room.current_lease.expired" class="expiry-meter">
                    <i :style="{ width: expiryWidth(room), background: expiryColor(room) }"></i>
                  </div>
                  <!-- hover 快捷操作（触屏设备常显） -->
                  <div class="room-actions" @click.stop>
                    <el-tooltip content="去收款" placement="top">
                      <button class="room-action" @click="goPay(room)"><el-icon :size="14"><Money /></el-icon></button>
                    </el-tooltip>
                    <el-tooltip content="查看合同" placement="top">
                      <button class="room-action" @click="goLease(room)"><el-icon :size="14"><Tickets /></el-icon></button>
                    </el-tooltip>
                  </div>
                </template>
                <template v-else-if="room.status === 'vacant'">
                  <el-button type="primary" link size="small" @click.stop="rentThis(room)">立即出租 →</el-button>
                </template>
                <template v-else>
                  <div class="text-12 text-muted">{{ room.remark || '—' }}</div>
                </template>
              </div>
            </div>
          </div>
        </el-col>
      </el-row>
      <!-- 筛选后为空 与 院落本身没房 是两种语义，文案要分开 -->
      <div v-if="!filteredRooms(cy).length" class="board-empty">
        {{ filterStatus ? `该状态下没有房间（共 ${cy.rooms.length} 间）` : '该院落下还没有房间' }}
      </div>
    </div>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { getRoomBoard } from '../api'
import { money, daysBetween, todayStr, ROOM_STATUS, SEMANTIC } from '../utils/format'
import StatusTag from '../components/StatusTag.vue'
import StateDot from '../components/StateDot.vue'
import LoadFailed from '../components/LoadFailed.vue'

const router = useRouter()
const courtyards = ref([])
const total = ref({})
const filterStatus = ref('')

const statusChips = computed(() => Object.entries(ROOM_STATUS).map(([key, v]) => ({ key, label: v.label, color: v.color })))

const toggleFilter = (key) => { filterStatus.value = filterStatus.value === key ? '' : key }
const filteredRooms = (cy) => (filterStatus.value ? cy.rooms.filter((r) => r.status === filterStatus.value) : cy.rooms)
const rentThis = (room) => router.push({ path: '/leases/create', query: { room_id: room.id } })

// 在租卡片的快捷路径：收款（账单页按房间号过滤）、合同详情
const goPay = (room) => router.push({ path: '/bills', query: { keyword: room.room_no } })
const goLease = (room) => router.push(`/leases/${room.current_lease.id}`)

const daysLeft = (room) => {
  if (!room.current_lease?.end_date) return null
  const d = daysBetween(todayStr(), room.current_lease.end_date)
  return d >= 0 ? d : null
}
const expiryWidth = (room) => Math.max(4, Math.min(100, (daysLeft(room) / 90) * 100)) + '%'
const expiryColor = (room) => {
  const d = daysLeft(room)
  if (d <= 15) return 'var(--danger)'
  if (d <= 30) return 'var(--warning)'
  return 'var(--success)'
}

// 加载失败进入错误态（重试按钮），而不是静默空白
const loadFailed = ref(false)
const loading = ref(false)
const load = async () => {
  loading.value = true
  try {
    const data = await getRoomBoard()
    courtyards.value = data.courtyards
    total.value = data.total
    loadFailed.value = false
  } catch (e) {
    loadFailed.value = true
  } finally {
    loading.value = false
  }
}
onMounted(load)
</script>

<style scoped>
.board-toolbar { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
.status-chips { display: flex; flex-wrap: wrap; gap: 10px; }
.status-chip {
  display: inline-flex; align-items: center; gap: 7px;
  padding: 7px 14px;
  border-radius: 999px;
  border: 1px solid var(--border);
  cursor: pointer;
  font-size:var(--fs-sm);
  color: var(--text-body);
  transition: all 0.15s;
  user-select: none;
}
.status-chip b { color: var(--text-title); }
.status-chip:hover { border-color: var(--primary); color: var(--primary); }
.status-chip.active { background: var(--primary-light); border-color: var(--primary); color: var(--primary); }

.courtyard-head { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; }
.cy-name { font-size:var(--fs-md); font-weight: 700; color: var(--text-title); }
.room-lease { min-height: 38px; position: relative; }
.board-empty { color: var(--text-muted); font-size: var(--fs-sm); padding: var(--sp-3) 0; text-align: center; }

/* 到期未退租：房间仍占用，但必须被一眼看见 */
.expired-hint {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size:var(--fs-2xs);
  color: var(--danger);
  background: color-mix(in srgb, var(--danger) 10%, transparent);
  border-radius: 6px;
  padding: 3px 6px;
  margin-top: 2px;
  line-height: 1.35;
}

.tenant-line { display: flex; align-items: center; gap: 6px; }
.tenant-name { color: var(--text-body); }

.room-actions {
  position: absolute;
  right: 0;
  bottom: 0;
  display: flex;
  gap: 4px;
  opacity: 0.85;
  transition: opacity 0.15s ease;
}
.room-card:hover .room-actions { opacity: 1; }
@media (hover: none) {
  .room-actions { opacity: 1; }
}
.room-action {
  width: 26px;
  height: 26px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--card);
  color: var(--text-secondary);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.15s ease;
  box-shadow: var(--shadow-card);
}
.room-action:hover { color: var(--primary); border-color: var(--primary); background: var(--primary-light); }
.room-action:active { transform: scale(0.94); }
</style>
