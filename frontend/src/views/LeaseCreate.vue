<template>
  <div class="page-card">
    <div class="page-header">
      <div class="title">新签合同</div>
      <el-button text @click="$router.back()">返回</el-button>
    </div>

    <el-steps :active="step" align-center finish-status="success" class="mb-16">
      <el-step title="选择房间" description="挑选空置房间" />
      <el-step title="选择租客" description="老客复用或新建" />
      <el-step title="合同条款" description="租期、租金、押金" />
    </el-steps>

    <!-- Step 1: 选房 -->
    <div v-show="step === 0">
      <el-select v-model="selectedCourtyard" placeholder="选择院落" style="width:240px;margin-bottom:14px" @change="loadVacantRooms">
        <el-option v-for="c in courtyards" :key="c.id" :label="c.name" :value="c.id" />
      </el-select>
      <el-row :gutter="14" v-loading="roomLoading">
        <el-col v-for="room in vacantRooms" :key="room.id" :xs="12" :sm="8" :md="6" :lg="4" style="margin-bottom:14px">
          <div class="pick-room" :class="{ selected: form.room_id === room.id }" @click="pickRoom(room)">
            <div class="room-no">{{ room.room_no }}</div>
            <div class="num" style="color:var(--primary);font-weight:700">{{ money(room.rent_price, 0) }}<span class="text-12 text-muted" style="font-weight:400">/月</span></div>
            <div class="text-12 text-muted">{{ room.area ? room.area + 'm² · ' : '' }}{{ (room.facilities || []).slice(0, 2).join(' · ') || '—' }}</div>
          </div>
        </el-col>
        <el-col v-if="!roomLoading && !vacantRooms.length" :span="24">
          <el-empty description="该院落暂无空置房间" :image-size="90" />
        </el-col>
      </el-row>
      <div class="wizard-footer">
        <el-button type="primary" :disabled="!form.room_id" @click="step = 1">下一步</el-button>
      </div>
    </div>

    <!-- Step 2: 选客 -->
    <div v-show="step === 1">
      <div class="flex gap-12 mb-16">
        <el-radio-group v-model="tenantMode">
          <el-radio-button value="existing">老租客</el-radio-button>
          <el-radio-button value="new">新建租客</el-radio-button>
        </el-radio-group>
        <el-input v-if="tenantMode === 'existing'" v-model="tenantKeyword" placeholder="搜索姓名 / 电话" clearable style="width:240px" @input="searchTenants" />
      </div>

      <div v-if="tenantMode === 'existing'" class="tenant-grid" v-loading="tenantLoading">
        <div
          v-for="t in tenantOptions"
          :key="t.id"
          class="pick-tenant"
          :class="{ selected: form.tenant_id === t.id, disabled: hasLiveLease(t) }"
          @click="pickTenant(t)"
        >
          <el-avatar :size="36" class="t-avatar">{{ t.name.slice(0, 1) }}</el-avatar>
          <div>
            <div class="fw-600">
              {{ t.name }}
              <el-tag v-if="t.is_blacklist" type="danger" size="small">黑名单</el-tag>
              <el-tag v-if="hasLiveLease(t)" type="warning" size="small" effect="light">合同生效中</el-tag>
            </div>
            <div class="text-12 text-muted num">{{ t.phone }}</div>
          </div>
        </div>
        <el-empty v-if="!tenantLoading && !tenantOptions.length" description="未找到租客" :image-size="90" />
      </div>

      <el-form v-else :model="newTenant" label-width="90px" style="max-width:520px">
        <el-row>
          <el-col :span="12"><el-form-item label="姓名" required><el-input v-model="newTenant.name" /></el-form-item></el-col>
          <el-col :span="12">
            <el-form-item label="性别">
              <el-radio-group v-model="newTenant.gender"><el-radio :value="1">男</el-radio><el-radio :value="2">女</el-radio></el-radio-group>
            </el-form-item>
          </el-col>
        </el-row>
        <el-row>
          <el-col :span="12"><el-form-item label="电话" required><el-input v-model="newTenant.phone" /></el-form-item></el-col>
          <el-col :span="12"><el-form-item label="身份证号"><el-input v-model="newTenant.id_card_no" /></el-form-item></el-col>
        </el-row>
        <el-row>
          <el-col :span="12"><el-form-item label="职业"><el-input v-model="newTenant.occupation" /></el-form-item></el-col>
          <el-col :span="12"><el-form-item label="来源"><el-input v-model="newTenant.source" /></el-form-item></el-col>
        </el-row>
      </el-form>

      <div class="wizard-footer">
        <el-button @click="step = 0">上一步</el-button>
        <el-button type="primary" :disabled="tenantMode === 'existing' ? !form.tenant_id : (!newTenant.name || !newTenant.phone)" @click="step = 2">下一步</el-button>
      </div>
    </div>

    <!-- Step 3: 条款 -->
    <div v-show="step === 2">
      <el-alert v-if="pickedTenant?.is_blacklist" type="error" :closable="false" show-icon class="mb-16"
        title="该租客在黑名单中，需勾选“强制签约”才能提交" />
      <el-form :model="form" label-width="110px" style="max-width:640px">
        <el-form-item label="房间">
          <span class="fw-600">{{ pickedRoom?.courtyard_name }} · {{ pickedRoom?.room_no }}</span>
          <span class="text-muted" style="margin-left:10px">定价 {{ money(pickedRoom?.rent_price, 0) }}/月</span>
        </el-form-item>
        <el-form-item label="租客">
          <span class="fw-600">{{ tenantMode === 'existing' ? pickedTenant?.name : newTenant.name }}</span>
          <span class="text-muted num" style="margin-left:10px">{{ tenantMode === 'existing' ? pickedTenant?.phone : newTenant.phone }}</span>
        </el-form-item>
        <el-row>
          <el-col :span="12"><el-form-item label="租期开始" required><el-date-picker v-model="form.start_date" type="date" value-format="YYYY-MM-DD" style="width:100%" /></el-form-item></el-col>
          <el-col :span="12"><el-form-item label="租期结束" required><el-date-picker v-model="form.end_date" type="date" value-format="YYYY-MM-DD" style="width:100%" /></el-form-item></el-col>
        </el-row>
        <el-row>
          <el-col :span="12"><el-form-item label="月租(元)" required><el-input-number v-model="form.rent_price" :min="1" :precision="0" :step="50" style="width:100%" /></el-form-item></el-col>
          <el-col :span="12"><el-form-item label="押金(元)"><el-input-number v-model="form.deposit" :min="0" :precision="0" :step="100" style="width:100%" /></el-form-item></el-col>
        </el-row>
        <el-row>
          <el-col :span="12">
            <el-form-item label="付款周期">
              <el-select v-model="form.payment_cycle" style="width:100%">
                <el-option v-for="(label, key) in PAY_CYCLE" :key="key" :label="label" :value="key" />
              </el-select>
              <div v-if="form.payment_cycle !== 'monthly'" class="text-12 text-muted">
                租金按周期一次性出账，水电与固定费用仍按月结算。
              </div>
            </el-form-item>
          </el-col>
          <el-col :span="12"><el-form-item label="交租日"><el-input-number v-model="form.payment_day" :min="1" :max="28" style="width:100%" /></el-form-item></el-col>
        </el-row>
        <el-form-item label="每月固定费用">
          <div class="fee-list">
            <div v-for="(fee, i) in fixedFees" :key="i" class="fee-row">
              <el-input v-model="fee.name" placeholder="费用名称，如网费" style="width:180px" maxlength="20" />
              <el-input-number v-model="fee.amount" :min="0" :precision="2" :step="10" :controls="false" placeholder="金额" style="width:130px" />
              <span class="text-12 text-muted">元 / 月</span>
              <el-button text type="danger" size="small" @click="fixedFees.splice(i, 1)">删除</el-button>
            </div>
            <el-button text type="primary" size="small" @click="fixedFees.push({ name: '', amount: null })">
              <el-icon><Plus /></el-icon>&nbsp;添加固定费用
            </el-button>
            <div class="text-12 text-muted">网费、垃圾清运等每月固定收取的杂费，出账时自动并入当月账单。</div>
          </div>
        </el-form-item>
        <el-form-item label="合同扫描件">
          <el-upload :show-file-list="true" :auto-upload="false" :on-change="onFileChange" accept=".jpg,.jpeg,.png,.pdf" :limit="3">
            <el-button><el-icon><Upload /></el-icon>&nbsp;上传图片/PDF</el-button>
          </el-upload>
        </el-form-item>
        <el-form-item label="备注"><el-input v-model="form.remark" type="textarea" :rows="2" placeholder="押一付一等约定" /></el-form-item>
        <el-form-item v-if="pickedTenant?.is_blacklist">
          <el-checkbox v-model="form.force">强制签约（黑名单租客）</el-checkbox>
        </el-form-item>
      </el-form>
      <div class="wizard-footer">
        <el-button @click="step = 1">上一步</el-button>
        <el-button type="primary" :loading="submitting" @click="submit">提交签约</el-button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { listRooms, listTenants, createLease, uploadFile } from '../api'
import { useMetaStore } from '../stores/meta'
import { addDays, addMonths, money, todayStr, PAY_CYCLE } from '../utils/format'

const route = useRoute()
const router = useRouter()

const meta = useMetaStore()
const courtyards = computed(() => meta.courtyards)

const step = ref(0)
const selectedCourtyard = ref(null)
const vacantRooms = ref([])
const roomLoading = ref(false)

const tenantMode = ref('existing')
const tenantKeyword = ref('')
const tenantOptions = ref([])
const tenantLoading = ref(false)

const submitting = ref(false)
const contractFiles = ref([])

const form = reactive({
  room_id: null,
  tenant_id: null,
  start_date: todayStr(),
  end_date: '',
  rent_price: 0,
  deposit: 0,
  payment_cycle: 'monthly',
  payment_day: 1,
  sign_date: todayStr(),
  remark: '',
  force: false,
})

const newTenant = reactive({ name: '', gender: 1, phone: '', id_card_no: '', occupation: '', source: '' })
const fixedFees = ref([])

const pickedRoom = computed(() => vacantRooms.value.find((r) => r.id === form.room_id) || null)
// 选中快照独立保存：搜索重拉列表后原租客不在新结果里也不丢黑名单警示与强制签约入口
const pickedSnapshot = ref(null)
const pickedTenant = computed(() => tenantOptions.value.find((t) => t.id === form.tenant_id) || (pickedSnapshot.value?.id === form.tenant_id ? pickedSnapshot.value : null))

const loadVacantRooms = async () => {
  if (!selectedCourtyard.value) return
  roomLoading.value = true
  try {
    const data = await listRooms({ courtyard_id: selectedCourtyard.value, status: 'vacant', page_size: 100 })
    vacantRooms.value = data.items
    if (form.room_id && !data.items.some((r) => r.id === form.room_id)) form.room_id = null
  } finally { roomLoading.value = false }
}

const searchTenants = async () => {
  tenantLoading.value = true
  try {
    const data = await listTenants({ keyword: tenantKeyword.value, page_size: 50 })
    tenantOptions.value = data.items
  } finally { tenantLoading.value = false }
}

const pickRoom = (room) => {
  form.room_id = room.id
  form.rent_price = room.rent_price
  form.deposit = room.rent_price
  // 默认签一年：起租日 + 12 个月 - 1 天（本地时区计算）
  if (!form.end_date) form.end_date = addDays(addMonths(form.start_date, 12), -1)
}

// 生效中 = 待生效/履行中/即将到期（与后端 LIVE_LEASE_STATUSES 同口径）；
// 到期未退租（expired）不算生效，租客换住房时允许先签新居
const LIVE_LEASE = ['pending', 'active', 'expiring']
const hasLiveLease = (t) => !!t.current_lease && LIVE_LEASE.includes(t.current_lease.status)

const pickTenant = (t) => {
  if (hasLiveLease(t)) {
    const where = t.current_lease.room_no ? `（${t.current_lease.courtyard_name || ''}·${t.current_lease.room_no}）` : ''
    return ElMessage.warning(`${t.name} 已有生效中的合同${where}，不能重复签约`)
  }
  pickedSnapshot.value = t
  form.tenant_id = t.id
}

const onFileChange = async (file) => {
  const fd = new FormData()
  fd.append('file', file.raw)
  try {
    const data = await uploadFile(fd)
    contractFiles.value.push(data.url)
    ElMessage.success('上传成功')
  } catch { /* request.js 已提示 */ }
}

const submit = async () => {
  if (!form.start_date || !form.end_date || new Date(form.end_date) <= new Date(form.start_date)) {
    return ElMessage.warning('请检查租期')
  }
  const fees = fixedFees.value
    .filter((f) => f.name?.trim() && Number(f.amount) > 0)
    .map((f) => ({ name: f.name.trim(), amount: Number(f.amount) }))

  submitting.value = true
  try {
    const payload = {
      room_id: form.room_id,
      start_date: form.start_date,
      end_date: form.end_date,
      rent_price: form.rent_price,
      deposit: form.deposit,
      payment_cycle: form.payment_cycle,
      payment_day: form.payment_day,
      fixed_fees: fees,
      sign_date: form.sign_date,
      remark: form.remark,
      contract_files: contractFiles.value,
      force: form.force,
    }
    // 新租客随合同一起提交：后端在同一事务里建档 + 签约，签约没过就整体回滚
    if (tenantMode.value === 'new') payload.new_tenant = { ...newTenant }
    else payload.tenant_id = form.tenant_id

    const lease = await createLease(payload)
    ElMessage.success(`签约成功，合同号 ${lease.lease_no}`)
    router.push(`/leases/${lease.id}`)
  } finally { submitting.value = false }
}

onMounted(async () => {
  await meta.ensure()
  if (courtyards.value.length) {
    selectedCourtyard.value = courtyards.value[0].id
    await loadVacantRooms()
  }
  searchTenants()
  // 从房态看板“立即出租”进入时预选房间
  const preId = Number(route.query.room_id)
  if (preId) {
    const all = await listRooms({ page_size: 200 })
    const target = all.items.find((r) => r.id === preId)
    if (target) {
      selectedCourtyard.value = target.courtyard_id
      await loadVacantRooms()
      if (vacantRooms.value.some((r) => r.id === preId)) pickRoom(target)
      else ElMessage.info('该房间当前不是空置状态')
    }
  }
})
</script>

<style scoped>
.pick-room {
  border: 2px solid var(--border);
  border-radius: 12px;
  padding: 14px;
  cursor: pointer;
  transition: all 0.15s;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.pick-room:hover { border-color: var(--primary-hover); }
.pick-room.selected { border-color: var(--primary); background: var(--primary-light); }
.pick-room .room-no { font-size:var(--fs-md); font-weight: 700; color: var(--text-title); }

.tenant-grid { display: flex; flex-wrap: wrap; gap: 12px; min-height: 120px; }
.pick-tenant {
  display: flex; align-items: center; gap: 10px;
  border: 2px solid var(--border);
  border-radius: 12px;
  padding: 10px 16px;
  cursor: pointer;
  transition: all 0.15s;
  min-width: 180px;
}
.pick-tenant:hover { border-color: var(--primary-hover); }
.pick-tenant.selected { border-color: var(--primary); background: var(--primary-light); }
.pick-tenant.disabled { opacity: 0.6; cursor: not-allowed; background: var(--fill); }
.pick-tenant.disabled:hover { border-color: var(--border); }
.t-avatar { background: var(--brand-gradient); color: var(--on-primary); font-weight: 600; }

.wizard-footer { margin-top: 20px; display: flex; justify-content: flex-end; gap: 10px; }

.fee-list { display: flex; flex-direction: column; gap: 8px; align-items: flex-start; }
.fee-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
</style>
