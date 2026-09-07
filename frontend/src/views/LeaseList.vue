<template>
  <div class="page-card">
    <div class="page-header">
      <div>
        <div class="title">合同管理</div>
        <div class="sub">共 {{ total }} 份合同</div>
      </div>
      <div class="flex gap-12">
        <el-select v-model="query.courtyard_id" placeholder="全部院落" clearable style="width:150px" @change="load">
          <el-option v-for="c in courtyards" :key="c.id" :label="c.name" :value="c.id" />
        </el-select>
        <el-input v-model="query.keyword" placeholder="租客 / 电话 / 房间 / 合同号" clearable style="width:230px" @keyup.enter="load" @clear="load">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-button type="primary" @click="$router.push('/leases/create')"><el-icon><Plus /></el-icon>&nbsp;新签合同</el-button>
      </div>
    </div>

    <!-- 状态 Tab -->
    <el-tabs v-model="query.status" @tab-change="load">
      <el-tab-pane v-for="t in statusTabs" :key="t.value" :name="t.value">
        <template #label>
          <span class="tab-label">{{ t.label }}<el-badge v-if="t.badge" :value="t.badge" class="tab-badge" /></span>
        </template>
      </el-tab-pane>
    </el-tabs>

    <el-table :data="items" v-loading="loading" stripe>
      <el-table-column prop="lease_no" label="合同编号" width="150" />
      <el-table-column label="房间" min-width="140">
        <template #default="{ row }">
          <span class="fw-600">{{ row.room_no }}</span>
          <span class="text-12 text-muted" style="margin-left:6px">{{ row.courtyard_name }}</span>
        </template>
      </el-table-column>
      <el-table-column label="租客" min-width="130">
        <template #default="{ row }">
          {{ row.tenant_name }}
          <span class="text-12 text-muted num" style="margin-left:4px">{{ row.tenant_phone }}</span>
        </template>
      </el-table-column>
      <el-table-column label="租期" min-width="185">
        <template #default="{ row }">
          <span class="num text-13">{{ row.start_date }} ~ {{ row.end_date }}</span>
        </template>
      </el-table-column>
      <el-table-column label="月租" width="90" align="right">
        <template #default="{ row }"><span class="num fw-600" style="color:var(--primary)">{{ money(row.rent_price, 0) }}</span></template>
      </el-table-column>
      <el-table-column label="欠款" width="95" align="right">
        <template #default="{ row }">
          <span v-if="row.unpaid_amount > 0" class="num" style="color:var(--danger);font-weight:600">{{ money(row.unpaid_amount) }}</span>
          <span v-else class="text-muted">—</span>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="LEASE_STATUS[row.status]?.type" effect="light">{{ LEASE_STATUS[row.status]?.label }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="230" fixed="right">
        <template #default="{ row }">
          <el-button text type="primary" size="small" @click="$router.push(`/leases/${row.id}`)">详情</el-button>
          <el-button v-if="['active', 'expiring'].includes(row.status)" text size="small" @click="openRenew(row)">续约</el-button>
          <el-button v-if="['pending', 'active', 'expiring'].includes(row.status)" text type="warning" size="small" @click="openCheckout(row)">退租</el-button>
        </template>
      </el-table-column>
    </el-table>

    <div class="flex-between mt-16">
      <span class="text-12 text-muted">共 {{ total }} 条</span>
      <el-pagination v-model:current-page="query.page" :page-size="query.page_size" :total="total" layout="prev, pager, next" @current-change="load" />
    </div>

    <CheckoutDialog v-model="checkoutVisible" :lease="checkoutTarget" @success="load" />
    <RenewDialog v-model="renewVisible" :lease="renewTarget" @success="load" />
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { listLeases, listCourtyards } from '../api'
import { money, LEASE_STATUS } from '../utils/format'
import CheckoutDialog from '../components/CheckoutDialog.vue'
import RenewDialog from '../components/RenewDialog.vue'

const route = useRoute()
const items = ref([])
const total = ref(0)
const loading = ref(false)
const courtyards = ref([])

const statusTabs = [
  { label: '全部', value: '' },
  { label: '履行中', value: 'active' },
  { label: '即将到期', value: 'expiring' },
  { label: '待生效', value: 'pending' },
  { label: '已到期', value: 'expired' },
  { label: '已退租', value: 'terminated' },
]

const query = reactive({
  page: 1, page_size: 20, status: route.query.expiring ? 'expiring' : '', keyword: '', courtyard_id: null,
})

const load = async () => {
  loading.value = true
  try {
    const data = await listLeases({ ...query, courtyard_id: query.courtyard_id || undefined })
    items.value = data.items
    total.value = data.total
  } finally { loading.value = false }
}

const checkoutVisible = ref(false)
const checkoutTarget = ref(null)
const openCheckout = (row) => { checkoutTarget.value = row; checkoutVisible.value = true }

const renewVisible = ref(false)
const renewTarget = ref(null)
const openRenew = (row) => { renewTarget.value = row; renewVisible.value = true }

onMounted(async () => {
  courtyards.value = await listCourtyards()
  load()
})
</script>

<style scoped>
.tab-label { display: inline-flex; align-items: center; gap: 6px; }
.tab-badge :deep(.el-badge__content) { position: static; transform: none; }
</style>
