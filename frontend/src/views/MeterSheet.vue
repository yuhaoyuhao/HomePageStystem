<template>
  <div class="page-card">
    <div class="page-header">
      <div>
        <div class="title">抄表录入</div>
        <div class="sub">录入本次读数后自动计算用量与金额，保存后可在账单管理一键出账；输入框内按 Enter 跳到下一格</div>
      </div>
      <div class="flex gap-12">
        <el-select v-model="courtyardId" placeholder="全部院落" clearable style="width:150px" @change="load">
          <el-option v-for="c in courtyards" :key="c.id" :label="c.name" :value="c.id" />
        </el-select>
        <el-date-picker v-model="period" type="month" value-format="YYYY-MM" :clearable="false" style="width:130px" @change="load" />
        <el-button type="primary" :loading="saving" :disabled="!dirtyCount" @click="save">
          保存{{ dirtyCount ? `（${dirtyCount} 项修改）` : '' }}
        </el-button>
      </div>
    </div>

    <LoadFailed :error="loadError" description="抄表数据加载失败，请检查网络后重试" @retry="load" />

    <!-- 桌面表格 -->
    <div v-if="!loadError" class="meter-table-wrap">
      <el-table v-if="!loading" :data="rows" v-loading="loading" stripe>
        <el-table-column label="房间" min-width="120" fixed="left">
          <template #default="{ row }">
            <span class="fw-600">{{ row.room_no }}</span>
            <span class="text-12 text-muted inline-sub">{{ row.tenant_name }}</span>
          </template>
        </el-table-column>

        <!-- 水表 -->
        <el-table-column align="center">
          <template #header>
            <span style="color:var(--info)">💧 水表</span>
          </template>
          <template #default="{ row }">
            <div class="meter-cell">
              <span class="text-12 text-muted num">上次 {{ row.water.previous_reading ?? '—' }}</span>
              <el-input-number
                v-model="row.water.edit"
                :min="row.water.previous_reading ?? 0"
                :precision="1"
                :controls="false"
                :disabled="row.water.locked"
                placeholder="本次读数"
                class="meter-input"
                @keyup.enter="onMeterEnter"
              />
              <span class="usage num" v-if="calcUsage(row.water) !== null">
                {{ calcUsage(row.water) }} 吨 · {{ money(calcAmount(row.water), 2) }}
              </span>
              <el-tag v-if="row.water.locked" type="success" size="small" effect="light">已结算</el-tag>
            </div>
          </template>
        </el-table-column>

        <!-- 电表 -->
        <el-table-column align="center">
          <template #header>
            <span style="color:var(--warning)">⚡ 电表</span>
          </template>
          <template #default="{ row }">
            <div class="meter-cell">
              <span class="text-12 text-muted num">上次 {{ row.electric.previous_reading ?? '—' }}</span>
              <el-input-number
                v-model="row.electric.edit"
                :min="row.electric.previous_reading ?? 0"
                :precision="1"
                :controls="false"
                :disabled="row.electric.locked"
                placeholder="本次读数"
                class="meter-input"
                @keyup.enter="onMeterEnter"
              />
              <span class="usage num" v-if="calcUsage(row.electric) !== null">
                {{ calcUsage(row.electric) }} 度 · {{ money(calcAmount(row.electric), 2) }}
              </span>
              <el-tag v-if="row.electric.locked" type="success" size="small" effect="light">已结算</el-tag>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <el-skeleton v-else animated :rows="8" />
    </div>

    <!-- 移动端按房间分卡（<768px，方便现场抄表） -->
    <div v-if="!loadError" class="meter-cards">
      <el-skeleton v-if="loading" animated :rows="4" />
      <div v-for="row in rows" v-else :key="row.room_id" class="meter-card">
        <div class="flex-between">
          <span class="fw-600">{{ row.room_no }}</span>
          <span class="text-12 text-muted">{{ row.tenant_name || '空置' }}</span>
        </div>
        <div class="meter-row">
          <span class="meter-name" style="color:var(--info)">💧 水表</span>
          <span class="text-12 text-muted num">上次 {{ row.water.previous_reading ?? '—' }}</span>
          <el-input-number
            v-model="row.water.edit"
            :min="row.water.previous_reading ?? 0"
            :precision="1"
            :controls="false"
            :disabled="row.water.locked"
            placeholder="本次读数"
            class="meter-input"
            @keyup.enter="onMeterEnter"
          />
          <span class="usage num" v-if="calcUsage(row.water) !== null">{{ calcUsage(row.water) }} 吨 · {{ money(calcAmount(row.water), 2) }}</span>
          <el-tag v-if="row.water.locked" type="success" size="small" effect="light">已结算</el-tag>
        </div>
        <div class="meter-row">
          <span class="meter-name" style="color:var(--warning)">⚡ 电表</span>
          <span class="text-12 text-muted num">上次 {{ row.electric.previous_reading ?? '—' }}</span>
          <el-input-number
            v-model="row.electric.edit"
            :min="row.electric.previous_reading ?? 0"
            :precision="1"
            :controls="false"
            :disabled="row.electric.locked"
            placeholder="本次读数"
            class="meter-input"
            @keyup.enter="onMeterEnter"
          />
          <span class="usage num" v-if="calcUsage(row.electric) !== null">{{ calcUsage(row.electric) }} 度 · {{ money(calcAmount(row.electric), 2) }}</span>
          <el-tag v-if="row.electric.locked" type="success" size="small" effect="light">已结算</el-tag>
        </div>
      </div>
      <el-empty v-if="!loading && !rows.length" description="该账期没有在租房间" :image-size="100" />
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { getMeterSheet, batchMeter } from '../api'
import { money, periodStr } from '../utils/format'
import { useMetaStore } from '../stores/meta'
import LoadFailed from '../components/LoadFailed.vue'

const meta = useMetaStore()
const courtyards = computed(() => meta.courtyards)
const courtyardId = ref(null)
const period = ref(periodStr())
const rows = ref([])
const loading = ref(false)
const loadError = ref(null)
const saving = ref(false)

const calcUsage = (cell) => {
  if (cell.edit == null) return null
  const prev = cell.previous_reading ?? 0
  const usage = +(cell.edit - prev).toFixed(1)
  return usage < 0 ? null : usage
}
const calcAmount = (cell) => {
  const usage = calcUsage(cell)
  if (usage === null) return null
  return +(usage * cell.unit_price).toFixed(2)
}

const dirtyCount = computed(() =>
  rows.value.reduce((acc, row) => acc + (row.water.changed ? 1 : 0) + (row.electric.changed ? 1 : 0), 0)
)

// 编辑值与原值对比，标记 changed
const bindEdit = (cell) => {
  cell.edit = cell.reading
  cell.__original = cell.reading
  Object.defineProperty(cell, 'changed', {
    get() { return this.edit != null && +this.edit !== +this.__original },
    configurable: true,
  })
}

// Enter 跳到下一个可编辑的抄表输入框（像 Excel 一样连续录入），最后一格则失焦。
// 过滤 offsetParent 为 null 的节点：隐藏的移动端卡片输入框不能进入焦点链，否则跳格中断
const onMeterEnter = (e) => {
  const inputs = [...document.querySelectorAll('.meter-input .el-input__inner:not([disabled])')].filter((i) => i.offsetParent !== null)
  const idx = inputs.indexOf(e.target)
  if (idx === -1) return
  const next = inputs[idx + 1]
  if (next) next.focus()
  else e.target.blur()
}

const load = async () => {
  loading.value = true
  loadError.value = null
  try {
    const data = await getMeterSheet({ period: period.value, courtyard_id: courtyardId.value || undefined })
    rows.value = data
    rows.value.forEach((row) => { bindEdit(row.water); bindEdit(row.electric) })
  } catch (e) {
    // 抄表是现场作业，网络抖动后必须能就地重试，不能让整个表空掉
    loadError.value = e
  } finally { loading.value = false }
}

const save = async () => {
  const items = []
  rows.value.forEach((row) => {
    if (row.water.changed) items.push({ room_id: row.room_id, meter_type: 'water', reading: row.water.edit, billing_month: period.value })
    if (row.electric.changed) items.push({ room_id: row.room_id, meter_type: 'electric', reading: row.electric.edit, billing_month: period.value })
  })
  if (!items.length) return
  saving.value = true
  try {
    const result = await batchMeter({ period: period.value, items })
    if (result.errors?.length) {
      ElMessage.warning(`已保存 ${result.created + result.updated} 项，${result.errors.length} 项失败`)
    } else {
      ElMessage.success(`抄表完成：新增 ${result.created} 项，更新 ${result.updated} 项`)
    }
    load()
  } finally { saving.value = false }
}

onMounted(async () => {
  await meta.ensure()
  load()
})
</script>

<style scoped>
.meter-cell { display: flex; align-items: center; gap: 10px; justify-content: center; flex-wrap: wrap; }
.usage { font-size:var(--fs-xs); color: var(--success); font-weight: 600; }

/* 大输入目标：现场抄表是全站最高频的触控动作，站着单手操作
   —— DESIGN.md §8 要求抄表输入目标 ≥44px 高，这里用 EP 自己的高度变量驱动，
   避免只改 .el-input__inner 被 wrapper 的 padding 抵消掉。
   .meter-input 落在 el-input-number 根节点上，--el-input-height 对内部 wrapper 生效。 */
.meter-input {
  width: 140px;
  --el-input-height: 44px;
  --el-input-lg: 44px;
}
.meter-input :deep(.el-input__wrapper) { min-height: 44px; }
.meter-input :deep(.el-input__inner) { font-size: var(--fs-md); font-weight: 600; }

/* 移动端卡片视图 */
.meter-cards { display: none; }
@media (max-width: 768px) {
  .meter-table-wrap { display: none; }
  .meter-cards { display: block; }
}
.meter-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px 14px;
  margin-bottom: 10px;
  background: var(--card);
}
.meter-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 10px;
}
.meter-row .meter-input { flex: 1; min-width: 120px; width: auto; }
.meter-name { font-size:var(--fs-sm); font-weight: 600; }
</style>
