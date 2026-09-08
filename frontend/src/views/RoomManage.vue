<template>
  <div class="rooms-layout">
    <!-- 左侧：院落 -->
    <div class="page-card courtyard-panel">
      <div class="flex-between mb-16">
        <span class="fw-600" style="font-size:var(--fs-md)">院落</span>
        <el-button type="primary" size="small" @click="openCourtyardDialog()"><el-icon><Plus /></el-icon></el-button>
      </div>
      <div
        v-for="c in courtyards"
        :key="c.id"
        class="cy-item"
        :class="{ active: currentCourtyard === c.id }"
        @click="currentCourtyard = c.id"
      >
        <div>
          <div class="fw-600">{{ c.name }}</div>
          <div class="text-12 text-muted">{{ c.address }}</div>
          <div class="text-12 mt-8">
            水价 <b class="num">{{ money(c.water_price) }}</b>/吨 ·
            电价 <b class="num">{{ money(c.electric_price) }}</b>/度
          </div>
        </div>
        <el-tag effect="plain" size="small" round>{{ c.room_count }} 间</el-tag>
      </div>
      <div class="cy-actions" v-if="currentCourtyard">
        <el-button text type="primary" size="small" @click="openCourtyardDialog(current)">编辑院落</el-button>
        <el-button v-if="isAdmin" text type="danger" size="small" @click="removeCourtyard(current)">删除院落</el-button>
      </div>
    </div>

    <!-- 右侧：房间 -->
    <div class="page-card room-panel">
      <div class="page-header">
        <div>
          <div class="title">房间列表<span v-if="current" class="text-13 text-muted" style="font-weight:400;margin-left:8px">{{ current.name }}</span></div>
          <div class="sub">共 {{ rooms.length }} 间</div>
        </div>
        <el-button type="primary" @click="openRoomDialog()"><el-icon><Plus /></el-icon>&nbsp;新增房间</el-button>
      </div>
      <el-table :data="rooms" v-loading="loading" stripe>
        <el-table-column prop="room_no" label="房间号" width="90">
          <template #default="{ row }"><span class="fw-600">{{ row.room_no }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="96">
          <template #default="{ row }">
            <el-tag :type="ROOM_STATUS[row.status]?.type" effect="light" size="small">{{ ROOM_STATUS[row.status]?.label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="月租" width="100" align="right">
          <template #default="{ row }"><span class="num fw-600" style="color:var(--primary)">{{ money(row.rent_price, 0) }}</span></template>
        </el-table-column>
        <el-table-column label="面积" width="80" align="right">
          <template #default="{ row }"><span class="num">{{ row.area ? row.area + 'm²' : '—' }}</span></template>
        </el-table-column>
        <el-table-column label="在租租客" min-width="130">
          <template #default="{ row }">
            <template v-if="row.current_lease">
              {{ row.current_lease.tenant_name }}
              <el-tag v-if="row.current_lease.expired" type="danger" size="small" effect="light" style="margin-left:6px">
                {{ row.current_lease.end_date }} 已到期
              </el-tag>
              <span v-else class="text-12 text-muted num">（{{ row.current_lease.end_date }} 到期）</span>
            </template>
            <span v-else class="text-muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="设施" min-width="160">
          <template #default="{ row }">
            <el-tag v-for="f in (row.facilities || []).slice(0, 3)" :key="f" size="small" effect="plain" style="margin-right:4px">{{ f }}</el-tag>
            <span v-if="(row.facilities || []).length > 3" class="text-12 text-muted">+{{ row.facilities.length - 3 }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="190" fixed="right">
          <template #default="{ row }">
            <el-button text type="primary" size="small" @click="$router.push(`/rooms/${row.id}`)">详情</el-button>
            <el-button text size="small" @click="openRoomDialog(row)">编辑</el-button>
            <el-dropdown v-if="['rented','booked'].includes(row.status) === false" trigger="click" @command="(cmd) => onRoomMore(cmd, row)">
              <el-button text size="small" style="margin-left:6px">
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
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { createCourtyard, updateCourtyard, deleteCourtyard, listRooms, createRoom, updateRoom, deleteRoom, setRoomStatus } from '../api'
import { money, ROOM_STATUS } from '../utils/format'
import { useUserStore } from '../stores/user'
import { useMetaStore } from '../stores/meta'

const userStore = useUserStore()
const isAdmin = computed(() => userStore.isAdmin)

const meta = useMetaStore()
// 院落是全站共享的静态数据，从 store 取；本页的增删改再回写 store
const courtyards = computed(() => meta.courtyards)
const rooms = ref([])
const currentCourtyard = ref(null)
const loading = ref(false)
const saving = ref(false)

const current = computed(() => courtyards.value.find((c) => c.id === currentCourtyard.value))
const facilityOptions = ['独立卫浴', '空调', '洗衣机', '床', '衣柜', '暖气', '宽带', '电磁炉', '冰箱', '阳台']

const loadCourtyards = async () => {
  await meta.refreshCourtyards()
  if (courtyards.value.length && !courtyards.value.some((c) => c.id === currentCourtyard.value)) {
    currentCourtyard.value = courtyards.value[0].id
  }
  loadRooms()
}
const loadRooms = async () => {
  if (!currentCourtyard.value) { rooms.value = []; return }
  loading.value = true
  try {
    const data = await listRooms({ courtyard_id: currentCourtyard.value, page_size: 200 })
    rooms.value = data.items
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
.rooms-layout { display: flex; gap: 16px; align-items: flex-start; }
.courtyard-panel { width: 280px; flex-shrink: 0; }
.room-panel { flex: 1; min-width: 0; }

.cy-item {
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: 10px;
  margin-bottom: 10px;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: space-between;
  transition: all 0.15s;
}
.cy-item:hover { border-color: var(--primary); }
.cy-item.active { border-color: var(--primary); background: var(--primary-light); }
.cy-actions { display: flex; justify-content: space-between; margin-top: 4px; }
</style>
