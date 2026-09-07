<template>
  <div class="page-card">
    <div class="page-header">
      <div>
        <div class="title">账单管理</div>
        <div class="sub">当前筛选：应收 {{ money(summary.total_due) }} · 已收 {{ money(summary.total_received) }} · 共 {{ summary.count ?? 0 }} 条</div>
      </div>
      <div class="flex gap-12 filter-bar">
        <el-select v-model="query.courtyard_id" placeholder="全部院落" clearable style="width:140px" @change="load">
          <el-option v-for="c in courtyards" :key="c.id" :label="c.name" :value="c.id" />
        </el-select>
        <el-date-picker v-model="query.period" type="month" value-format="YYYY-MM" placeholder="账期" :clearable="false" style="width:130px" @change="load" />
        <el-input v-model="query.keyword" placeholder="租客 / 房间 / 账单号" clearable style="width:200px" @keyup.enter="load" @clear="load">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-button v-if="isAdmin" type="primary" plain @click="genVisible = true"><el-icon><MagicStick /></el-icon>&nbsp;生成账单</el-button>
        <el-button :loading="exporting" @click="exportExcel"><el-icon><Download /></el-icon>&nbsp;导出</el-button>
      </div>
    </div>

    <el-tabs v-model="query.status" @tab-change="load">
      <el-tab-pane name="">
        <template #label>全部 {{ tabCount('') }}</template>
      </el-tab-pane>
      <el-tab-pane name="unpaid">
        <template #label>待收 {{ tabCount('unpaid') }}</template>
      </el-tab-pane>
      <el-tab-pane name="overdue">
        <template #label><span :class="{ 'tab-overdue': tabCount('overdue') }">逾期 {{ tabCount('overdue') }}</span></template>
      </el-tab-pane>
      <el-tab-pane name="partial">
        <template #label>部分已收 {{ tabCount('partial') }}</template>
      </el-tab-pane>
      <el-tab-pane name="paid">
        <template #label>已收 {{ tabCount('paid') }}</template>
      </el-tab-pane>
      <el-tab-pane name="voided">
        <template #label>已作废 {{ tabCount('voided') }}</template>
      </el-tab-pane>
      <el-tab-pane name="refund">
        <template #label>押金退还</template>
      </el-tab-pane>
    </el-tabs>

    <!-- 桌面表格 -->
    <div class="bill-table-wrap">
      <el-table v-if="loaded" :data="items" v-loading="loading" stripe>
        <el-table-column label="房间 / 租客" min-width="160">
          <template #default="{ row }">
            <span class="fw-600">{{ row.room_no }}</span>
            <span class="text-12 text-muted" style="margin-left:6px">{{ row.tenant_name }}</span>
          </template>
        </el-table-column>
        <el-table-column label="类型" width="100">
          <template #default="{ row }">
            <el-tag size="small" effect="plain" :type="row.is_refund ? 'warning' : 'info'">{{ row.type_label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="period" label="账期" width="92">
          <template #default="{ row }"><span class="num">{{ row.period }}</span></template>
        </el-table-column>
        <el-table-column label="租金" min-width="130" align="right">
          <template #default="{ row }">
            <span class="num">{{ money(rentOf(row)) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="水费" min-width="105" align="right">
          <template #default="{ row }">
            <span v-if="row.detail?.water" class="num">{{ money(row.detail.water) }}</span>
            <span v-else class="text-muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="电费" min-width="105" align="right">
          <template #default="{ row }">
            <span v-if="row.detail?.electric" class="num">{{ money(row.detail.electric) }}</span>
            <span v-else class="text-muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="应收" min-width="120" align="right">
          <template #default="{ row }"><span class="num fw-600">{{ money(row.amount_due) }}</span></template>
        </el-table-column>
        <el-table-column label="已收" min-width="120" align="right">
          <template #default="{ row }">
            <span class="num" :style="{ color: row.amount_received > 0 ? 'var(--success)' : 'var(--text-muted)' }">{{ money(row.amount_received) }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="due_date" label="应缴日" min-width="140">
          <template #default="{ row }"><span class="num">{{ row.due_date }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="95">
          <template #default="{ row }">
            <el-tag :type="BILL_STATUS[row.effective_status]?.type" :effect="row.effective_status === 'overdue' ? 'dark' : 'light'" size="small">
              {{ BILL_STATUS[row.effective_status]?.label }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="260" fixed="right">
          <template #default="{ row }">
            <el-button v-if="row.is_refund && row.status !== 'paid' && row.status !== 'voided'" text type="warning" size="small" @click="openRefund(row)">
              登记退款
            </el-button>
            <el-button v-else-if="!['paid', 'voided'].includes(row.status)" text type="primary" size="small" @click="openPay(row.id)">收款</el-button>
            <el-button v-if="row.status === 'unpaid' && !row.is_refund" text size="small" @click="openEdit(row)">调整</el-button>
            <el-button v-if="canShare(row)" text size="small" @click="shareReceipt(row)">收据</el-button>
            <el-button v-if="row.status === 'unpaid' && isAdmin" text type="danger" size="small" @click="remove(row)">作废</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-skeleton v-else animated :rows="8" />
    </div>

    <!-- 移动端卡片列表（<768px） -->
    <div class="bill-cards">
      <el-skeleton v-if="!loaded" animated :rows="4" />
      <div v-for="row in items" v-else :key="row.id" class="bill-card">
        <div class="flex-between">
          <span class="fw-600">{{ row.room_no }} <span class="text-12 text-muted">{{ row.tenant_name }}</span></span>
          <el-tag :type="BILL_STATUS[row.effective_status]?.type" :effect="row.effective_status === 'overdue' ? 'dark' : 'light'" size="small">
            {{ BILL_STATUS[row.effective_status]?.label }}
          </el-tag>
        </div>
        <div class="bill-card-amounts">
          <div class="cell"><span class="k">应收</span><span class="v num">{{ money(row.amount_due) }}</span></div>
          <div class="cell"><span class="k">已收</span><span class="v num ok">{{ money(row.amount_received) }}</span></div>
          <div class="cell"><span class="k">待收</span><span class="v num bad">{{ money(row.amount_due - row.amount_received) }}</span></div>
        </div>
        <div class="flex-between">
          <span class="text-12 text-muted num">{{ row.period }} · 应缴 {{ row.due_date }}</span>
          <div>
            <el-button v-if="row.is_refund && row.status !== 'paid' && row.status !== 'voided'" type="warning" size="small" @click="openRefund(row)">退款</el-button>
            <el-button v-else-if="!['paid', 'voided'].includes(row.status)" type="primary" size="small" @click="openPay(row.id)">收款</el-button>
            <el-button v-if="canShare(row)" size="small" @click="shareReceipt(row)">收据</el-button>
            <el-button v-if="row.status === 'unpaid' && isAdmin" size="small" @click="remove(row)">作废</el-button>
          </div>
        </div>
      </div>
      <el-empty v-if="loaded && !items.length" description="暂无账单" :image-size="80" />
    </div>

    <div class="flex-between mt-16">
      <span class="text-12 text-muted">共 {{ total }} 条</span>
      <el-pagination v-model:current-page="query.page" :page-size="query.page_size" :total="total" layout="prev, pager, next" @current-change="load" />
    </div>

    <PaymentDrawer v-model="payVisible" :bill-id="payTarget" @success="load" />
    <ReceiptShareDialog v-model="receiptVisible" :code="receiptCode" />

    <!-- 生成账单 -->
    <el-dialog v-model="genVisible" title="生成月度账单" width="520px">
      <el-alert type="info" :closable="false" class="mb-16" title="为本账期每份在租合同生成一张综合账单：租金 + 当月抄表水电合并为一条记录；已生成的不会重复出账。" />
      <el-date-picker v-model="genPeriod" type="month" value-format="YYYY-MM" :clearable="false" style="width:100%" />
      <template #footer>
        <el-button @click="genVisible = false">取消</el-button>
        <el-button type="primary" :loading="generating" @click="doGenerate">生成</el-button>
      </template>
    </el-dialog>

    <!-- 登记押金退款 -->
    <el-dialog v-model="refundVisible" title="登记押金退款" width="520px">
      <el-alert
        type="info"
        :closable="false"
        class="mb-16"
        title="押金退还是把钱付给租客，记的是一笔出账流水，不计入经营收入。"
      />
      <el-form label-width="90px">
        <el-form-item label="租客 / 房间">
          <span class="fw-600">{{ refundTarget?.tenant_name }}</span>
          <span class="text-muted" style="margin-left:10px">{{ refundTarget?.courtyard_name }} · {{ refundTarget?.room_no }}</span>
        </el-form-item>
        <el-form-item label="待退金额">
          <span class="num fw-600" style="color:var(--warning)">{{ money(refundRemaining) }}</span>
        </el-form-item>
        <el-form-item label="本次退款">
          <el-input-number v-model="refundForm.amount" :min="0.01" :max="refundRemaining" :precision="2" style="width:100%" />
        </el-form-item>
        <el-form-item label="退款方式">
          <el-radio-group v-model="refundForm.pay_method">
            <el-radio-button v-for="(label, key) in PAY_METHOD" :key="key" :value="key">{{ label }}</el-radio-button>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="refundVisible = false">取消</el-button>
        <el-button type="primary" :loading="refunding" @click="submitRefund">确认已退款</el-button>
      </template>
    </el-dialog>

    <!-- 调整账单 -->
    <el-dialog v-model="editVisible" title="调整账单" width="520px">
      <el-form label-width="90px">
        <el-form-item label="应收金额"><el-input-number v-model="editForm.amount_due" :min="0.01" :precision="2" style="width:100%" /></el-form-item>
        <el-form-item label="应缴日"><el-date-picker v-model="editForm.due_date" type="date" value-format="YYYY-MM-DD" /></el-form-item>
        <el-form-item label="备注"><el-input v-model="editForm.remark" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" @click="saveEdit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { listBills, listCourtyards, generateBills, updateBill, voidBill, exportBills, refundBill } from '../api'
import { money, periodStr, BILL_STATUS, PAY_METHOD } from '../utils/format'
import { useUserStore } from '../stores/user'
import PaymentDrawer from '../components/PaymentDrawer.vue'
import ReceiptShareDialog from '../components/ReceiptShareDialog.vue'
import { createReceipt } from '../api'

const route = useRoute()
const userStore = useUserStore()
const isAdmin = computed(() => userStore.isAdmin)

const items = ref([])
const total = ref(0)
const loading = ref(false)
const loaded = ref(false)
const courtyards = ref([])
const summary = ref({ total_due: 0, total_received: 0, count: 0 })

const query = reactive({
  page: 1, page_size: 20,
  status: route.query.status || '',
  period: '', courtyard_id: null,
  keyword: route.query.keyword || '',
})

// Tab 徽标数量（来自后端 status_counts；无数据时显示空白）
const tabCount = (key) => {
  const c = summary.value.status_counts?.[key]
  return c == null ? '' : c
}

// 租金金额：综合账单取明细里的 rent；无明细的纯租金账单取应收额；杂费等无租金显示 —
const rentOf = (row) => {
  const d = row.detail
  if (d && Number(d.rent) > 0) return Number(d.rent)
  if (row.type === 'rent' && !d) return Number(row.amount_due)
  return null
}

const load = async () => {
  loading.value = true
  try {
    const data = await listBills({ ...query, courtyard_id: query.courtyard_id || undefined })
    items.value = data.items
    total.value = data.total
    summary.value = data.summary
    loaded.value = true
  } finally { loading.value = false }
}

const payVisible = ref(false)
const payTarget = ref(null)
const openPay = (id) => { payTarget.value = id; payVisible.value = true }

// 电子收据:已有收款的账单可生成免登录分享链接
const receiptVisible = ref(false)
const receiptCode = ref('')
const canShare = (row) => row.status !== 'voided' && (row.amount_received > 0 || ['paid', 'partial'].includes(row.status))
const shareReceipt = async (row) => {
  const r = await createReceipt(row.id)
  receiptCode.value = r.code
  receiptVisible.value = true
}

// 押金退还
const refundVisible = ref(false)
const refunding = ref(false)
const refundTarget = ref(null)
const refundForm = reactive({ amount: null, pay_method: 'cash' })
const refundRemaining = computed(() =>
  refundTarget.value ? +(refundTarget.value.amount_due - refundTarget.value.amount_received).toFixed(2) : 0
)
const openRefund = (row) => {
  refundTarget.value = row
  refundForm.amount = +(row.amount_due - row.amount_received).toFixed(2)
  refundForm.pay_method = 'cash'
  refundVisible.value = true
}
const submitRefund = async () => {
  if (!refundForm.amount || refundForm.amount <= 0) return ElMessage.warning('请输入退款金额')
  refunding.value = true
  try {
    await refundBill(refundTarget.value.id, { ...refundForm })
    ElMessage.success('已登记退款')
    refundVisible.value = false
    load()
  } finally {
    refunding.value = false
  }
}

const genVisible = ref(false)
const genPeriod = ref(periodStr())
const generating = ref(false)
const doGenerate = async () => {
  generating.value = true
  try {
    const r = await generateBills(genPeriod.value)
    ElMessage.success(`生成完成，共 ${r.created_count} 笔账单`)
    genVisible.value = false
    query.period = genPeriod.value
    load()
  } finally { generating.value = false }
}

const editVisible = ref(false)
const editForm = reactive({ id: null, amount_due: 0, due_date: '', remark: '' })
const openEdit = (row) => {
  Object.assign(editForm, { id: row.id, amount_due: row.amount_due, due_date: row.due_date, remark: row.remark })
  editVisible.value = true
}
const saveEdit = async () => {
  await updateBill(editForm.id, { amount_due: editForm.amount_due, due_date: editForm.due_date, remark: editForm.remark })
  ElMessage.success('已调整')
  editVisible.value = false
  load()
}

const remove = (row) => {
  ElMessageBox.confirm(`确定作废账单 ${row.bill_no}（${money(row.amount_due)}）吗？作废后不可恢复。`, '作废确认', { type: 'warning' })
    .then(async () => {
      await voidBill(row.id)
      ElMessage.success('已作废')
      load()
    }).catch(() => {})
}

const exporting = ref(false)
const exportExcel = async () => {
  exporting.value = true
  try {
    const params = { status: query.status, period: query.period, courtyard_id: query.courtyard_id, keyword: query.keyword }
    const blob = await exportBills(Object.fromEntries(Object.entries(params).filter(([, v]) => v !== null && v !== '')))
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `账单_${query.period || periodStr()}.xlsx`
    a.click()
    URL.revokeObjectURL(url)
  } finally {
    exporting.value = false
  }
}

onMounted(async () => {
  courtyards.value = await listCourtyards()
  load()
})
</script>

<style scoped>
.filter-bar { flex-wrap: wrap; }
.page-header { flex-wrap: wrap; gap: 10px; }

/* Tab 徽标 */
.tab-count {
  display: inline-block;
  min-width: 18px;
  padding: 0 5px;
  margin-left: 2px;
  border-radius: 999px;
  background: var(--fill);
  color: var(--text-secondary);
  font-size:var(--fs-2xs);
  line-height: 17px;
  text-align: center;
}
.tab-overdue .tab-count { background: color-mix(in srgb, var(--danger) 12%, transparent); color: var(--danger); }

/* 移动端卡片视图（默认隐藏，<768px 替代表格） */
.bill-cards { display: none; }
@media (max-width: 768px) {
  .bill-table-wrap { display: none; }
  .bill-cards { display: block; }
}
.bill-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px 14px;
  margin-bottom: 10px;
  background: var(--card);
}
.bill-card-amounts { display: flex; gap: 8px; margin: 10px 0; }
.bill-card-amounts .cell {
  flex: 1;
  background: var(--fill);
  border-radius: 8px;
  padding: 6px 10px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.bill-card-amounts .k { font-size:var(--fs-2xs); color: var(--text-muted); }
.bill-card-amounts .v { font-size:var(--fs-md); font-weight: 600; color: var(--text-title); }
.bill-card-amounts .v.ok { color: var(--success); }
.bill-card-amounts .v.bad { color: var(--danger); }
</style>
