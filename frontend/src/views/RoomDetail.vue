<template>
  <el-empty v-if="error" description="房间详情加载失败，请检查网络后重试">
    <el-button type="primary" @click="load">重新加载</el-button>
  </el-empty>
  <div v-else-if="loading" class="page-card"><el-skeleton animated :rows="10" /></div>
  <div v-else-if="detail.room">
    <!-- 头部信息卡 -->
    <div class="page-card mb-16">
      <div class="flex gap-16">
        <div class="room-hero" :style="{ background: ROOM_STATUS[detail.room.status]?.color }">
          <span>{{ detail.room.room_no }}</span>
        </div>
        <div style="flex:1">
          <div class="flex gap-12" style="margin-bottom:8px">
            <span style="font-size:var(--fs-title);font-weight:700;color:var(--text-title)">{{ detail.room.courtyard_name }} · {{ detail.room.room_no }}</span>
            <el-tag :type="ROOM_STATUS[detail.room.status]?.type" effect="light">{{ ROOM_STATUS[detail.room.status]?.label }}</el-tag>
          </div>
          <div class="flex gap-16 text-13 text-secondary" style="flex-wrap:wrap">
            <span>月租 <b class="num" style="color:var(--primary)">{{ money(detail.room.rent_price, 0) }}</b></span>
            <span>面积 <b class="num">{{ detail.room.area ? detail.room.area + 'm²' : '—' }}</b></span>
            <span>水价 <b class="num">{{ money(detail.room.water_price ?? detail.room.courtyard_water ?? '—') }}</b>/吨</span>
            <span>电价 <b class="num">{{ money(detail.room.electric_price ?? detail.room.courtyard_electric ?? '—') }}</b>/度</span>
          </div>
          <div class="mt-8">
            <el-tag v-for="f in detail.room.facilities" :key="f" size="small" effect="plain" style="margin-right:6px">{{ f }}</el-tag>
            <span v-if="detail.room.remark" class="text-12 text-muted" style="margin-left:6px">{{ detail.room.remark }}</span>
          </div>
        </div>
        <div class="flex" style="gap:8px">
          <el-button type="primary" @click="$router.push({ path: '/leases/create', query: { room_id: detail.room.id } })">新签合同</el-button>
        </div>
      </div>
    </div>

    <el-tabs v-model="tab" class="page-card" style="padding-top:6px">
      <!-- 租约 -->
      <el-tab-pane label="租约记录" name="leases">
        <el-table :data="detail.leases" stripe>
          <el-table-column prop="lease_no" label="合同编号" width="150" />
          <el-table-column prop="tenant_name" label="租客" width="90" />
          <el-table-column label="租期" min-width="200">
            <template #default="{ row }"><span class="num">{{ row.start_date }} ~ {{ row.end_date }}</span></template>
          </el-table-column>
          <el-table-column label="月租" min-width="90" align="right">
            <template #default="{ row }"><span class="num">{{ money(row.rent_price, 0) }}</span></template>
          </el-table-column>
          <el-table-column label="押金" min-width="90" align="right">
            <template #default="{ row }"><span class="num">{{ money(row.deposit, 0) }}</span></template>
          </el-table-column>
          <el-table-column label="状态" width="100">
            <template #default="{ row }">
              <el-tag :type="LEASE_STATUS[row.status]?.type" effect="light" size="small">{{ LEASE_STATUS[row.status]?.label }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="80">
            <template #default="{ row }">
              <el-button text type="primary" size="small" @click="$router.push(`/leases/${row.id}`)">查看</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <!-- 账单 -->
      <el-tab-pane label="账单记录" name="bills">
        <el-table :data="detail.bills" stripe>
          <el-table-column prop="bill_no" label="账单编号" width="150" />
          <el-table-column label="类型" width="80">
            <template #default="{ row }">{{ billTypeLabelOf(row) }}</template>
          </el-table-column>
          <el-table-column label="水费" min-width="85" align="right">
            <template #default="{ row }">
              <span v-if="row.detail?.water" class="num">{{ money(row.detail.water) }}</span>
              <span v-else class="text-muted">—</span>
            </template>
          </el-table-column>
          <el-table-column label="电费" min-width="85" align="right">
            <template #default="{ row }">
              <span v-if="row.detail?.electric" class="num">{{ money(row.detail.electric) }}</span>
              <span v-else class="text-muted">—</span>
            </template>
          </el-table-column>
          <el-table-column prop="period" label="账期" width="90" />
          <el-table-column label="应收" min-width="100" align="right">
            <template #default="{ row }"><span class="num">{{ money(row.amount_due) }}</span></template>
          </el-table-column>
          <el-table-column label="已收" min-width="100" align="right">
            <template #default="{ row }"><span class="num" style="color:var(--success)">{{ money(row.amount_received) }}</span></template>
          </el-table-column>
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-tag :type="BILL_STATUS[row.status]?.type" effect="light" size="small">{{ BILL_STATUS[row.status]?.label }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="due_date" label="应缴日" width="105" />
        </el-table>
      </el-tab-pane>

      <!-- 抄表 -->
      <el-tab-pane label="抄表记录" name="readings">
        <el-table :data="detail.readings" stripe>
          <el-table-column label="账期" width="90" prop="billing_month" />
          <el-table-column label="表类型" width="90">
            <template #default="{ row }">
              <el-tag :type="row.meter_type === 'water' ? 'primary' : 'success'" effect="light" size="small">
                {{ row.meter_type === 'water' ? '水表' : '电表' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="上次读数" width="110" align="right">
            <template #default="{ row }"><span class="num">{{ row.previous_reading ?? '—' }}</span></template>
          </el-table-column>
          <el-table-column label="本次读数" width="110" align="right">
            <template #default="{ row }"><span class="num fw-600">{{ row.reading }}</span></template>
          </el-table-column>
          <el-table-column label="用量" width="100" align="right">
            <template #default="{ row }"><span class="num">{{ row.usage_amount ?? '首次' }}</span></template>
          </el-table-column>
          <el-table-column label="金额" width="100" align="right">
            <template #default="{ row }"><span class="num">{{ money(row.amount) }}</span></template>
          </el-table-column>
          <el-table-column prop="reading_date" label="抄表日期" width="110" />
        </el-table>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { getRoomDetail } from '../api'
import { money, ROOM_STATUS, LEASE_STATUS, BILL_STATUS, billTypeLabelOf } from '../utils/format'

const route = useRoute()
const detail = ref({})
const tab = ref('leases')
const loading = ref(true)
const error = ref(null)

const load = async () => {
  loading.value = true
  error.value = null
  try {
    detail.value = await getRoomDetail(route.params.id)
  } catch (e) {
    error.value = e
  } finally {
    loading.value = false
  }
}
onMounted(load)
</script>

<style scoped>
.room-hero {
  width: 84px; height: 84px;
  border-radius: 16px;
  display: flex; align-items: center; justify-content: center;
  color: #fff; font-size: 20px; font-weight: 800;
  flex-shrink: 0;
  opacity: 0.92;
}
</style>
