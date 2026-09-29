<template>
  <div class="rooms-page">
    <!-- 页头：标题 + 新增房间 -->
    <div class="page-head">
      <div>
        <div class="title">房源管理</div>
        <div class="sub">点击院落卡切换下方的房间列表</div>
      </div>
      <el-button type="primary" @click="openRoomDialog()"><el-icon><Plus /></el-icon>&nbsp;新增房间</el-button>
    </div>

    <!-- 院落信息卡行：名称/地址/水电价/状态统计，选中卡主色描边；编辑/删除 hover 浮现（选中卡常驻） -->
    <div class="cy-grid" ref="cyScroller">
      <div
        v-for="c in courtyards"
        :key="c.id"
        class="cy-card"
        :class="{ active: currentCourtyard === c.id }"
        @click="currentCourtyard = c.id"
      >
        <span class="cy-ops">
          <button title="编辑院落" @click.stop="openCourtyardDialog(c)"><el-icon><Edit /></el-icon></button>
          <button v-if="isAdmin" class="del" title="删除院落" @click.stop="removeCourtyard(c)"><el-icon><Delete /></el-icon></button>
        </span>
        <div class="row1">
          <span class="name">{{ c.name }}</span>
          <span class="badge num">{{ cyStats(c.id).total }} 间</span>
        </div>
        <div class="addr">{{ c.address }}</div>
        <div class="price">水价 <b class="num">{{ money(c.water_price) }}</b>/吨 · 电价 <b class="num">{{ money(c.electric_price) }}</b>/度</div>
        <div class="stats">
          <template v-if="cyStats(c.id).total">
            <i v-for="s in cyStats(c.id).lines" :key="s.label">
              <StateDot :color="s.color" />{{ s.label }} {{ s.count }}
            </i>
          </template>
          <i v-else class="muted">暂无房间</i>
        </div>
      </div>

      <div class="cy-card cy-add" @click="openCourtyardDialog()">
        <el-icon><Plus /></el-icon>&nbsp;新增院落
      </div>
    </div>

    <!-- 房间列表 -->
    <div class="page-card room-panel">
      <div class="page-header">
        <div>
          <div class="title">
            房间列表<span v-if="current" class="text-13 text-muted" style="font-weight:400;margin-left:8px">{{ current.name }}</span>
          </div>
          <div class="sub num">{{ roomsSummary }}</div>
        </div>
        <el-button type="primary" @click="openRoomDialog()"><el-icon><Plus /></el-icon>&nbsp;新增房间</el-button>
      </div>
      <LoadFailed :error="loadError" description="房间列表加载失败，请检查网络后重试" @retry="loadRooms" />

      <el-table v-if="!loadError" :data="rooms" v-loading="loading" stripe :empty-text="current ? '该院落下暂无房间，点击右上角新增' : '请先选择或新增院落'">
        <el-table-column prop="room_no" label="房间号" width="90">
          <template #default="{ row }"><span class="fw-600">{{ row.room_no }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="96">
          <template #default="{ row }">
            <StatusTag :map="ROOM_STATUS" :status="row.status" size="small" />
          </template>
        </el-table-column>
        <el-table-column label="月租" width="100" align="right">
          <template #default="{ row }"><span class="num fw-600" style="color:var(--primary)">{{ money(row.rent_price, 0) }}</span></template>
        </el-table-column>
        <el-table-column label="面积" width="80" align="right">
          <template #default="{ row }"><span class="num">{{ row.area ? row.area + 'm²' : '—' }}</span></template>
        </el-table-column>
        <el-table-column label="在租租客" min-width="200">
          <template #default="{ row }">
            <template v-if="row.current_lease">
              {{ row.current_lease.tenant_name }}
              <el-tag v-if="row.current_lease.expired" type="danger" size="small" effect="light" class="inline-sub">
                {{ row.current_lease.end_date }} 已到期
              </el-tag>
              <span v-else class="text-12 text-muted num">（{{ row.current_lease.end_date }} 到期）</span>
            </template>
            <span v-else class="text-muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="设施" min-width="150">
          <template #default="{ row }">
            <el-tag v-for="f in (row.facilities || []).slice(0, 3)" :key="f" size="small" effect="plain" style="margin-right:4px">{{ f }}</el-tag>
            <span v-if="(row.facilities || []).length > 3" class="text-12 text-muted">+{{ row.facilities.length - 3 }}</span>
          </template>
        </el-table-column>
        <!-- 170px = 最大字号档下「详情+编辑+删除」的实际占位(160px) + 10px 余量。
             不再给多余空白，操作列跟着内容长度走。 -->
        <el-table-column label="操作" width="170" fixed="right">
          <template #default="{ row }">
            <div class="row-actions">
              <el-button text type="primary" size="small" @click="$router.push(`/rooms/${row.id}`)">详情</el-button>
              <el-button text size="small" @click="openRoomDialog(row)">编辑</el-button>
              <el-dropdown v-if="['rented','booked'].includes(row.status) === false" trigger="click" @command="(cmd) => onRoomMore(cmd, row)">
                <el-button text size="small">
                  <el-icon><MoreFilled /></el-icon>
                </el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item v-if="row.status !== 'repairing'" command="repairing">标记维修中</el-dropdown-item>
                    <el-dropdown-item v-if="row.status !== 'vacant'" command="vacant">恢复空置</el-dropdown-item>
                    <el-dropdown-item v-if="row.status !== 'disabled'" command="disabled">停用</el-dropdown-item>
                    <el-dropdown-item v-if="isAdmin" command="delete" divided>删除</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
              <el-button v-else-if="isAdmin" text type="danger" size="small" @click="removeRoom(row)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 院落弹窗 -->
    <el-dialog v-model="cyVisible" :title="cyForm.id ? '编辑院落' : '新增院落'" width="560px">
      <el-form :model="cyForm" label-width="90px">
        <el-form-item label="院落名称" required><el-input v-model="cyForm.name" placeholder="如：幸福小院" /></el-form-item>
        <el-form-item label="地址" required><el-input v-model="cyForm.address" /></el-form-item>
        <el-form-item label="水价(元/吨)"><el-input-number v-model="cyForm.water_price" :min="0" :precision="2" :step="0.5" /></el-form-item>
        <el-form-item label="电价(元/度)"><el-input-number v-model="cyForm.electric_price" :min="0" :precision="2" :step="0.1" /></el-form-item>
        <el-form-item label="备注"><el-input v-model="cyForm.remark" type="textarea" :rows="2" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="cyVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveCourtyard">保存</el-button>
      </template>
    </el-dialog>

    <!-- 房间弹窗 -->
    <el-dialog v-model="roomVisible" :title="roomForm.id ? '编辑房间' : '新增房间'" width="760px">
      <el-form :model="roomForm" label-width="90px">
        <el-form-item label="所属院落" required>
          <el-select v-model="roomForm.courtyard_id" style="width:100%">
            <el-option v-for="c in courtyards" :key="c.id" :label="c.name" :value="c.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="房间号" required><el-input v-model="roomForm.room_no" placeholder="如 A101" /></el-form-item>
        <el-row>
          <el-col :span="12">
            <el-form-item label="月租(元)" required><el-input-number v-model="roomForm.rent_price" :min="0" :precision="0" :step="50" style="width:100%" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="面积(m²)"><el-input-number v-model="roomForm.area" :min="0" :precision="1" style="width:100%" /></el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="设施">
          <el-select v-model="roomForm.facilities" multiple style="width:100%" placeholder="选择或输入">
            <el-option v-for="f in facilityOptions" :key="f" :label="f" :value="f" />
          </el-select>
        </el-form-item>
        <el-row>
          <el-col :span="12">
            <el-form-item label="水价覆盖"><el-input-number v-model="roomForm.water_price" :min="0" :precision="2" placeholder="默认院落价" style="width:100%" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="电价覆盖"><el-input-number v-model="roomForm.electric_price" :min="0" :precision="2" placeholder="默认院落价" style="width:100%" /></el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="备注"><el-input v-model="roomForm.remark" type="textarea" :rows="2" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="roomVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveRoom">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { createCourtyard, updateCourtyard, deleteCourtyard, listRooms, createRoom, updateRoom, deleteRoom, setRoomStatus } from '../api'
import { money, ROOM_STATUS } from '../utils/format'
import { useUserStore } from '../stores/user'
import { useMetaStore } from '../stores/meta'
import LoadFailed from '../components/LoadFailed.vue'
import StatusTag from '../components/StatusTag.vue'
import StateDot from '../components/StateDot.vue'

const userStore = useUserStore()
const isAdmin = computed(() => userStore.isAdmin)

const meta = useMetaStore()
// 院落是全站共享的静态数据，从 store 取；本页的增删改再回写 store
const courtyards = computed(() => meta.courtyards)
const roomsAll = ref([])
const currentCourtyard = ref(null)
const loading = ref(false)
const loadError = ref(null)
const saving = ref(false)

const current = computed(() => courtyards.value.find((c) => c.id === currentCourtyard.value))
const facilityOptions = ['独立卫浴', '空调', '洗衣机', '床', '衣柜', '暖气', '宽带', '电磁炉', '冰箱', '阳台']

const rooms = computed(() => roomsAll.value.filter((r) => r.courtyard_id === currentCourtyard.value))

// 选中卡不在视野内时平滑滚入（横向单行卡片行的丝滑切换）
const cyScroller = ref(null)
watch(currentCourtyard, async () => {
  await nextTick()
  cyScroller.value?.querySelector('.cy-card.active')?.scrollIntoView({ behavior: 'smooth', inline: 'nearest', block: 'nearest' })
})

// 状态点的展示顺序与颜色直接取 ROOM_STATUS 的定义，后端枚举配色变更时这里跟着走
const STATUS_ORDER = ['rented', 'booked', 'repairing', 'vacant', 'disabled']
const cyStats = (courtyardId) => {
  const list = roomsAll.value.filter((r) => r.courtyard_id === courtyardId)
  const lines = STATUS_ORDER.map((status) => ({ label: ROOM_STATUS[status]?.label || status, color: ROOM_STATUS[status]?.color, count: list.filter((r) => r.status === status).length }))
    .filter((s) => s.count > 0)
  return { total: list.length, lines }
}
const roomsSummary = computed(() => {
  const stats = cyStats(currentCourtyard.value)
  if (!stats.total) return current.value ? '暂无房间' : ''
  return `共 ${stats.total} 间 · ${stats.lines.map((s) => `${s.label} ${s.count}`).join(' / ')}`
})

const loadCourtyards = async () => {
  await meta.refreshCourtyards()
  if (courtyards.value.length && !courtyards.value.some((c) => c.id === currentCourtyard.value)) {
    currentCourtyard.value = courtyards.value[0].id
  }
  loadRooms()
}
// 一次拉全量房间：院落卡的统计与当前列表共用同一份数据，省掉按院落的重复请求
const loadRooms = async () => {
  loading.value = true
  loadError.value = null
  try {
    const data = await listRooms({ page_size: 200 })
    roomsAll.value = data.items
  } catch (e) {
    // 失败要进失败态给重试入口，否则表格空白、用户以为没有房间
    loadError.value = e
  } finally {
    loading.value = false
  }
}

// ---------- 院落 ----------
const cyVisible = ref(false)
const cyForm = reactive({ id: null, name: '', address: '', water_price: 5, electric_price: 1.5, remark: '' })
const openCourtyardDialog = (c) => {
  Object.assign(cyForm, c ? { id: c.id, name: c.name, address: c.address, water_price: c.water_price, electric_price: c.electric_price, remark: c.remark } : { id: null, name: '', address: '', water_price: 5, electric_price: 1.5, remark: '' })
  cyVisible.value = true
}
const saveCourtyard = async () => {
  if (!cyForm.name || !cyForm.address) return ElMessage.warning('请填写名称和地址')
  saving.value = true
  try {
    if (cyForm.id) await updateCourtyard(cyForm.id, { ...cyForm })
    else await createCourtyard({ ...cyForm })
    ElMessage.success('已保存')
    cyVisible.value = false
    loadCourtyards()
  } finally { saving.value = false }
}
const removeCourtyard = (c) => {
  ElMessageBox.confirm(`确定删除院落「${c.name}」吗？`, '删除确认', { type: 'warning' }).then(async () => {
    await deleteCourtyard(c.id)
    ElMessage.success('已删除')
    currentCourtyard.value = null
    loadCourtyards()
  }).catch(() => {})
}

// ---------- 房间 ----------
const roomVisible = ref(false)
const emptyRoom = () => ({ id: null, courtyard_id: currentCourtyard.value, room_no: '', rent_price: 1000, area: null, facilities: [], water_price: null, electric_price: null, remark: '' })
const roomForm = reactive(emptyRoom())
const openRoomDialog = (room) => {
  Object.assign(roomForm, room ? {
    id: room.id, courtyard_id: room.courtyard_id, room_no: room.room_no, rent_price: room.rent_price,
    area: room.area, facilities: room.facilities || [], water_price: room.water_price, electric_price: room.electric_price, remark: room.remark,
  } : emptyRoom())
  roomVisible.value = true
}
const saveRoom = async () => {
  if (!roomForm.room_no) return ElMessage.warning('请填写房间号')
  saving.value = true
  try {
    if (roomForm.id) await updateRoom(roomForm.id, { ...roomForm })
    else await createRoom({ ...roomForm })
    ElMessage.success('已保存')
    roomVisible.value = false
    loadRooms()
  } finally { saving.value = false }
}
const removeRoom = (room) => {
  ElMessageBox.confirm(`确定删除房间「${room.room_no}」吗？`, '删除确认', { type: 'warning' }).then(async () => {
    await deleteRoom(room.id)
    ElMessage.success('已删除')
    loadRooms()
  }).catch(() => {})
}
const onRoomMore = async (cmd, room) => {
  if (cmd === 'delete') return removeRoom(room)
  await setRoomStatus(room.id, cmd)
  ElMessage.success('状态已更新')
  loadRooms()
}

onMounted(async () => {
  await meta.ensure()
  if (!currentCourtyard.value && courtyards.value.length) currentCourtyard.value = courtyards.value[0].id
  loadRooms()
})
</script>

<style scoped>
.page-head { display: flex; align-items: flex-end; justify-content: space-between; margin-bottom: var(--sp-2); }
.page-head .title { font-size: var(--fs-title); font-weight: 700; }
.page-head .sub { color: var(--text-muted); font-size: var(--fs-xs); margin-top: 4px; }

/* 单行横向滚动：卡片永不换行，放不下时左右滑（细滚动条 + scroll-snap 平滑吸附） */
.cy-grid {
  display: flex;
  gap: var(--sp-2);
  margin-bottom: 14px;
  overflow-x: auto;
  scroll-behavior: smooth;
  scroll-snap-type: x proximity;
  overscroll-behavior-x: contain;
  padding-bottom: 6px;
}
.cy-grid::-webkit-scrollbar { height: 6px; }
.cy-grid::-webkit-scrollbar-track { background: transparent; }
.cy-grid::-webkit-scrollbar-thumb { background: var(--scrollbar-thumb); border-radius: 999px; }
.cy-grid::-webkit-scrollbar-thumb:hover { background: var(--scrollbar-thumb-hover); }
.cy-grid { scrollbar-width: thin; scrollbar-color: var(--scrollbar-thumb) transparent; }

.cy-card {
  position: relative;
  flex: 1 0 300px;
  max-width: 380px;
  min-width: 300px;
  scroll-snap-align: start;
  background: var(--card);
  border-radius: 14px;
  border: 2px solid transparent;
  box-shadow: var(--shadow-card);
  padding: var(--sp-2);
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease, box-shadow 0.15s ease;
}
.cy-card:hover { border-color: var(--primary-light); box-shadow: var(--shadow-hover); }
/* 选中态用浅主色底而非写死的浅紫渐变：暗色模式下自动跟随 */
.cy-card.active { border-color: var(--primary); background: var(--primary-light); }
.cy-card .row1 { display: flex; align-items: center; gap: 8px; }
.cy-card .name { font-size: var(--fs-sm); font-weight: 700; color: var(--text-title); }
.cy-card .badge { margin-left: auto; font-size: var(--fs-2xs); color: var(--primary); background: var(--primary-light); border-radius: 999px; padding: 2px 10px; font-weight: 600; }
.cy-card.active .badge { background: var(--primary); color: var(--on-primary); }
.cy-card .addr { color: var(--text-muted); font-size: var(--fs-xs); margin-top: 4px; }
.cy-card .price { color: var(--text-body); font-size: var(--fs-xs); margin-top: 8px; }
.cy-card .price b { font-weight: 600; }
.cy-card .stats { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 10px; font-size: var(--fs-2xs); color: var(--text-muted); }
.cy-card .stats i { font-style: normal; display: inline-flex; align-items: center; gap: 4px; }
.cy-card .stats .muted { opacity: 0.75; }
.cy-card :deep(.state-dot) { width: 7px; height: 7px; }

.cy-ops { position: absolute; top: 10px; right: 12px; display: none; gap: 4px; }
.cy-card:hover .cy-ops, .cy-card.active .cy-ops { display: flex; }
.cy-ops button {
  width: 26px; height: 26px; border-radius: 8px; border: none; background: var(--fill);
  color: var(--text-muted); cursor: pointer; display: inline-flex; align-items: center; justify-content: center; font-size: var(--fs-xs);
}
.cy-ops button:hover { background: var(--primary-light); color: var(--primary); }
/* 删除的悬停底用 danger 混色，而不是写死浅红（暗色模式下浅红会刺眼） */
.cy-ops button.del:hover { color: var(--danger); background: color-mix(in srgb, var(--danger) 14%, transparent); }

.cy-add {
  flex: 0 0 280px;
  display: flex; align-items: center; justify-content: center; min-height: 104px;
  border-style: dashed; border-width: 2px; border-color: var(--border);
  box-shadow: none; color: var(--text-muted); font-size: var(--fs-xs);
}
.cy-add:hover { border-color: var(--primary); color: var(--primary); background: var(--primary-light); }

.room-panel { flex: 1; min-width: 0; }
</style>
