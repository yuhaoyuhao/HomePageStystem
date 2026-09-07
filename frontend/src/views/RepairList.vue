<template>
  <div class="page-card">
    <div class="page-header">
      <div>
        <div class="title">报修工单</div>
        <div class="sub">
          待处理 {{ summary.open_count || 0 }} 单 · 房东累计承担维修费
          <span class="num">{{ money(summary.landlord_cost_total) }}</span>
        </div>
      </div>
      <div class="flex gap-12 filter-bar">
        <el-select v-model="query.courtyard_id" placeholder="全部院落" clearable style="width:140px" @change="load">
          <el-option v-for="c in courtyards" :key="c.id" :label="c.name" :value="c.id" />
        </el-select>
        <el-select v-model="query.category" placeholder="全部分类" clearable style="width:120px" @change="load">
          <el-option v-for="(label, key) in REPAIR_CATEGORY" :key="key" :label="label" :value="key" />
        </el-select>
        <el-input v-model="query.keyword" placeholder="工单号 / 问题 / 报修人" clearable style="width:200px" @keyup.enter="load" @clear="load">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-button type="primary" @click="openCreate"><el-icon><Plus /></el-icon>&nbsp;登记报修</el-button>
      </div>
    </div>

    <el-tabs v-model="query.status" @tab-change="reload">
      <el-tab-pane name=""><template #label>全部 {{ tabCount('') }}</template></el-tab-pane>
      <el-tab-pane name="pending"><template #label>待受理 {{ tabCount('pending') }}</template></el-tab-pane>
      <el-tab-pane name="processing"><template #label>处理中 {{ tabCount('processing') }}</template></el-tab-pane>
      <el-tab-pane name="done"><template #label>已完成 {{ tabCount('done') }}</template></el-tab-pane>
      <el-tab-pane name="cancelled"><template #label>已取消 {{ tabCount('cancelled') }}</template></el-tab-pane>
    </el-tabs>

    <el-empty v-if="loadFailed" description="工单加载失败，请检查网络后重试">
      <el-button type="primary" @click="load">重新加载</el-button>
    </el-empty>

    <template v-else>
      <!-- 桌面表格 -->
      <div class="repair-table-wrap">
        <el-table v-if="loaded" :data="items" v-loading="loading" stripe>
          <el-table-column prop="order_no" label="工单号" min-width="140">
            <template #default="{ row }"><span class="num">{{ row.order_no }}</span></template>
          </el-table-column>
          <el-table-column label="房间 / 租客" min-width="150">
            <template #default="{ row }">
              <span class="fw-600">{{ row.room_no }}</span>
              <span class="text-12 text-muted" style="margin-left:6px">{{ row.courtyard_name }}</span>
              <div v-if="row.reporter" class="text-12 text-muted">报修：{{ row.reporter }}</div>
            </template>
          </el-table-column>
          <el-table-column label="分类" width="80">
            <template #default="{ row }">
              <el-tag size="small" effect="plain">{{ row.category_label }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="title" label="问题" min-width="180" show-overflow-tooltip />
          <el-table-column label="处理人" min-width="110">
            <template #default="{ row }">{{ row.handler_name || '—' }}</template>
          </el-table-column>
          <el-table-column label="费用" min-width="130" align="right">
            <template #default="{ row }">
              <template v-if="row.cost > 0">
                <span class="num fw-600">{{ money(row.cost) }}</span>
                <div class="text-12" :style="{ color: row.cost_bearer === 'tenant' ? 'var(--warning)' : 'var(--text-muted)' }">
                  {{ row.cost_bearer_label }}
                </div>
              </template>
              <span v-else class="text-muted">—</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="95">
            <template #default="{ row }">
              <el-tag :type="REPAIR_STATUS[row.status]?.type" size="small" effect="light">
                {{ REPAIR_STATUS[row.status]?.label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="登记时间" min-width="120">
            <template #default="{ row }"><span class="num text-12">{{ (row.created_at || '').slice(0, 10) }}</span></template>
          </el-table-column>
          <el-table-column label="操作" width="150" fixed="right">
            <template #default="{ row }">
              <el-button text type="primary" size="small" @click="openHandle(row)">处理</el-button>
              <el-button v-if="isAdmin && !row.bill_id" text type="danger" size="small" @click="remove(row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
        <el-skeleton v-else animated :rows="8" />
      </div>

      <!-- 移动端卡片 -->
      <div class="repair-cards">
        <el-skeleton v-if="!loaded" animated :rows="4" />
        <div v-for="row in items" v-else :key="row.id" class="repair-card" @click="openHandle(row)">
          <div class="flex-between">
            <span class="fw-600">{{ row.room_no }} <span class="text-12 text-muted">{{ row.courtyard_name }}</span></span>
            <el-tag :type="REPAIR_STATUS[row.status]?.type" size="small" effect="light">{{ REPAIR_STATUS[row.status]?.label }}</el-tag>
          </div>
          <div class="mt-8">{{ row.title }}</div>
          <div class="flex-between mt-8">
            <span class="text-12 text-muted">{{ row.category_label }} · {{ (row.created_at || '').slice(0, 10) }}</span>
            <span v-if="row.cost > 0" class="num fw-600">{{ money(row.cost) }}</span>
          </div>
        </div>
        <el-empty v-if="loaded && !items.length" description="暂无工单" :image-size="80" />
      </div>

      <div class="flex-between mt-16">
        <span class="text-12 text-muted">共 {{ total }} 条</span>
        <el-pagination v-model:current-page="query.page" :page-size="query.page_size" :total="total" layout="prev, pager, next" @current-change="load" />
      </div>
    </template>

    <!-- 登记报修 -->
    <el-dialog v-model="createVisible" title="登记报修" width="620px">
      <el-form :model="createForm" label-width="90px">
        <el-form-item label="房间" required>
          <el-select v-model="createForm.room_id" filterable placeholder="选择房间" style="width:100%">
            <el-option
              v-for="r in rooms"
              :key="r.id"
              :label="`${r.courtyard_name} · ${r.room_no}${r.current_lease ? ' （' + r.current_lease.tenant_name + '）' : ''}`"
              :value="r.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="问题分类">
          <el-radio-group v-model="createForm.category">
            <el-radio-button v-for="(label, key) in REPAIR_CATEGORY" :key="key" :value="key">{{ label }}</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="问题摘要" required>
          <el-input v-model="createForm.title" maxlength="100" placeholder="如：厨房水龙头漏水" />
        </el-form-item>
        <el-form-item label="详细描述">
          <el-input v-model="createForm.description" type="textarea" :rows="3" maxlength="1000" show-word-limit />
        </el-form-item>
        <el-form-item label="报修人">
          <el-input v-model="createForm.reporter" placeholder="留空则自动取在租租客" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="submitCreate">登记</el-button>
      </template>
    </el-dialog>

    <!-- 处理工单 -->
    <el-drawer v-model="handleVisible" title="处理工单" size="480px" :destroy-on-close="true">
      <div v-if="current">
        <div class="detail-box">
          <div class="flex-between">
            <span class="fw-600">{{ current.room_no }} · {{ current.courtyard_name }}</span>
            <span class="num text-12 text-muted">{{ current.order_no }}</span>
          </div>
          <div class="detail-title">{{ current.title }}</div>
          <div v-if="current.description" class="text-13 text-secondary">{{ current.description }}</div>
          <div class="text-12 text-muted mt-8">
            {{ current.category_label }} · 报修人 {{ current.reporter || '—' }} · {{ (current.created_at || '').slice(0, 16) }}
          </div>
          <el-alert
            v-if="current.bill_id"
            type="success"
            :closable="false"
            show-icon
            class="mt-8"
            title="已按租客承担生成维修费账单，可在账单管理收款"
          />
        </div>

        <el-form label-width="90px" class="mt-16">
          <el-form-item label="工单状态">
            <el-radio-group v-model="handleForm.status">
              <el-radio-button value="pending">待受理</el-radio-button>
              <el-radio-button value="processing">处理中</el-radio-button>
              <el-radio-button value="done">已完成</el-radio-button>
              <el-radio-button value="cancelled">取消</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="处理人"><el-input v-model="handleForm.handler_name" placeholder="维修师傅 / 自己" /></el-form-item>
          <el-form-item label="维修费用">
            <el-input-number v-model="handleForm.cost" :min="0" :precision="2" :step="50" style="width:100%" />
          </el-form-item>
          <el-form-item label="费用承担">
            <el-radio-group v-model="handleForm.cost_bearer">
              <el-radio value="landlord">房东承担（计入成本）</el-radio>
              <el-radio value="tenant">租客承担（生成账单）</el-radio>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="处理结果">
            <el-input v-model="handleForm.result" type="textarea" :rows="3" maxlength="500" placeholder="换了什么件、花了多久" />
          </el-form-item>
        </el-form>
        <div v-if="willBill" class="text-12" style="color:var(--warning)">
          保存后会向租客生成一张 {{ money(handleForm.cost) }} 的维修费账单。
        </div>
      </div>
      <template #footer>
        <el-button @click="handleVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitHandle">保存</el-button>
      </template>
    </el-drawer>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { listRepairs, createRepair, updateRepair, deleteRepair, listCourtyards, listRooms } from '../api'
import { money, REPAIR_CATEGORY, REPAIR_STATUS } from '../utils/format'
import { useUserStore } from '../stores/user'

const userStore = useUserStore()
const isAdmin = computed(() => userStore.isAdmin)

const items = ref([])
const total = ref(0)
const loading = ref(false)
const loaded = ref(false)
const loadFailed = ref(false)
const summary = ref({ status_counts: {}, open_count: 0, landlord_cost_total: 0 })
const courtyards = ref([])
const rooms = ref([])

const query = reactive({ page: 1, page_size: 20, status: '', category: null, courtyard_id: null, keyword: '' })

const tabCount = (key) => {
  const counts = summary.value.status_counts || {}
  if (key === '') {
    const sum = Object.values(counts).reduce((a, b) => a + b, 0)
    return sum || ''
  }
  return counts[key] || ''
}

const load = async () => {
  loading.value = true
  try {
    const data = await listRepairs({
      ...query,
      category: query.category || undefined,
      courtyard_id: query.courtyard_id || undefined,
      status: query.status || undefined,
    })
    items.value = data.items
    total.value = data.total
    summary.value = data.summary
    loaded.value = true
    loadFailed.value = false
  } catch {
    loadFailed.value = true
  } finally {
    loading.value = false
  }
}
const reload = () => {
  query.page = 1
  load()
}

// ---- 登记 ----
const createVisible = ref(false)
const creating = ref(false)
const createForm = reactive({ room_id: null, category: 'other', title: '', description: '', reporter: '' })

const openCreate = async () => {
  Object.assign(createForm, { room_id: null, category: 'other', title: '', description: '', reporter: '' })
  createVisible.value = true
  if (!rooms.value.length) {
    const data = await listRooms({ page_size: 200 })
    rooms.value = data.items
  }
}

const submitCreate = async () => {
  if (!createForm.room_id) return ElMessage.warning('请选择房间')
  if (!createForm.title.trim()) return ElMessage.warning('请填写问题摘要')
  creating.value = true
  try {
    await createRepair({ ...createForm, reporter: createForm.reporter || undefined })
    ElMessage.success('已登记')
    createVisible.value = false
    reload()
  } finally {
    creating.value = false
  }
}

// ---- 处理 ----
const handleVisible = ref(false)
const saving = ref(false)
const current = ref(null)
const handleForm = reactive({ status: 'processing', handler_name: '', cost: 0, cost_bearer: 'landlord', result: '' })

const willBill = computed(
  () => handleForm.status === 'done' && handleForm.cost_bearer === 'tenant' && handleForm.cost > 0 && !current.value?.bill_id
)

const openHandle = (row) => {
  current.value = row
  Object.assign(handleForm, {
    status: row.status === 'pending' ? 'processing' : row.status,
    handler_name: row.handler_name || '',
    cost: Number(row.cost) || 0,
    cost_bearer: row.cost_bearer || 'landlord',
    result: row.result || '',
  })
  handleVisible.value = true
}

const submitHandle = async () => {
  if (handleForm.status === 'done' && !handleForm.result.trim()) {
    return ElMessage.warning('完成工单请填写处理结果')
  }
  saving.value = true
  try {
    await updateRepair(current.value.id, { ...handleForm })
    ElMessage.success('已保存')
    handleVisible.value = false
    load()
  } finally {
    saving.value = false
  }
}

const remove = (row) => {
  ElMessageBox.confirm(`确定删除工单 ${row.order_no} 吗？`, '删除确认', { type: 'warning' })
    .then(async () => {
      await deleteRepair(row.id)
      ElMessage.success('已删除')
      load()
    })
    .catch(() => {})
}

onMounted(async () => {
  courtyards.value = await listCourtyards().catch(() => [])
  load()
})
</script>

<style scoped>
.filter-bar { flex-wrap: wrap; }
.page-header { flex-wrap: wrap; gap: 10px; }

.detail-box {
  background: var(--fill);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 14px 16px;
}
.detail-title {
  font-size:var(--fs-md);
  font-weight: 600;
  color: var(--text-title);
  margin: 10px 0 6px;
}

.repair-cards { display: none; }
@media (max-width: 768px) {
  .repair-table-wrap { display: none; }
  .repair-cards { display: block; }
}
.repair-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px 14px;
  margin-bottom: 10px;
  background: var(--card);
  cursor: pointer;
}
.repair-card:active { background: var(--fill); }
</style>
