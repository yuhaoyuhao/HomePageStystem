<template>
  <el-empty v-if="error" description="合同详情加载失败，请检查网络后重试">
    <el-button type="primary" @click="load">重新加载</el-button>
  </el-empty>
  <div v-else-if="loading" class="page-card"><el-skeleton animated :rows="10" /></div>
  <div v-else-if="lease.id">
    <!-- 头部 -->
    <div class="page-card mb-16">
      <div class="flex-between" style="flex-wrap:wrap;gap:12px">
        <div>
          <div class="flex gap-12" style="margin-bottom:8px">
            <span style="font-size:var(--fs-title);font-weight:700;color:var(--text-title)">{{ lease.courtyard_name }} · {{ lease.room_no }}</span>
            <el-tag :type="LEASE_STATUS[lease.status]?.type" effect="light">{{ LEASE_STATUS[lease.status]?.label }}</el-tag>
            <span class="text-12 text-muted num">{{ lease.lease_no }}</span>
          </div>
          <div class="flex gap-16 text-13 text-secondary" style="flex-wrap:wrap">
            <span>租客 <b style="color:var(--text-title)">{{ lease.tenant_name }}</b></span>
            <span class="num">{{ lease.tenant_phone }}</span>
            <span>租期 <span class="num">{{ lease.start_date }} ~ {{ lease.end_date }}</span></span>
            <span>月租 <b class="num" style="color:var(--primary)">{{ money(lease.rent_price, 0) }}</b></span>
            <span>
              押金 <b class="num">{{ money(lease.deposit, 0) }}</b>
              <span v-if="lease.deposit_paid != null" class="text-12" :style="{ color: depositDone ? 'var(--success)' : 'var(--warning)' }">
                （已收 {{ money(lease.deposit_paid, 0) }}）
              </span>
            </span>
            <span>{{ lease.payment_cycle_label || PAY_CYCLE[lease.payment_cycle] }} · 每月 {{ lease.payment_day }} 日交租</span>
            <span v-if="lease.fixed_fee_total > 0">
              固定费用 <b class="num">{{ money(lease.fixed_fee_total, 0) }}</b>/月
              <span class="text-12 text-muted">（{{ fixedFeeText }}）</span>
            </span>
          </div>
          <div v-if="lease.remark" class="text-12 text-muted mt-8">{{ lease.remark }}</div>
        </div>
        <div class="flex gap-8">
          <el-button v-if="['active', 'expiring', 'expired'].includes(lease.status)" @click="renewVisible = true">续约</el-button>
          <el-button v-if="['pending', 'active', 'expiring', 'expired'].includes(lease.status)" type="warning" plain @click="checkoutVisible = true">
            退租结算
          </el-button>
          <el-button type="primary" plain @click="$router.push('/bills')">去记账</el-button>
        </div>
      </div>
      <div v-if="lease.status === 'expired'" class="mt-16">
        <el-alert type="error" :closable="false" show-icon>
          <template #title>
            合同已于 {{ lease.end_date }} 到期，房间仍算占用。请办理「退租结算」释放房间，或直接「续约」接续。
          </template>
        </el-alert>
      </div>
      <div v-if="Number(lease.unpaid_amount) > 0" class="mt-16">
        <el-alert type="warning" :closable="false" show-icon>
          <template #title>该合同存在欠款 {{ money(lease.unpaid_amount) }}，请及时催缴</template>
        </el-alert>
      </div>
    </div>

    <!-- 账单 -->
    <div class="page-card">
      <div class="flex-between mb-16">
        <span class="fw-600" style="font-size:var(--fs-md)">账单记录</span>
        <el-button type="primary" size="small" plain @click="manualVisible = true"><el-icon><Plus /></el-icon>&nbsp;添加杂费</el-button>
      </div>
      <el-table :data="lease.bills" stripe>
        <el-table-column prop="bill_no" label="账单编号" min-width="150" />
        <el-table-column label="类型" width="110">
          <template #default="{ row }">
            <el-tag v-if="row.type === 'deposit_refund'" type="warning" size="small" effect="light">押金退还</el-tag>
            <span v-else>{{ billTypeLabelOf(row) }}</span>
          </template>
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
        <el-table-column prop="period" label="账期" width="85" />
        <el-table-column label="应收" min-width="100" align="right">
          <template #default="{ row }"><span class="num">{{ money(row.amount_due) }}</span></template>
        </el-table-column>
        <el-table-column label="已收" min-width="100" align="right">
          <template #default="{ row }"><span class="num" style="color:var(--success)">{{ money(row.amount_received) }}</span></template>
        </el-table-column>
        <el-table-column prop="due_date" label="应缴日" width="105" />
        <el-table-column label="状态" width="95">
          <template #default="{ row }">
            <el-tag :type="BILL_STATUS[row.status]?.type" effect="light" size="small">{{ BILL_STATUS[row.status]?.label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="remark" label="备注" min-width="120" show-overflow-tooltip />
        <el-table-column label="操作" width="90" fixed="right">
          <template #default="{ row }">
            <el-button v-if="row.status !== 'paid' && row.status !== 'voided'" text type="primary" size="small" @click="payTarget = row.id; payVisible = true">收款</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 合同扫描件 -->
    <div v-if="lease.contract_files?.length" class="page-card mt-16">
      <div class="fw-600 mb-16" style="font-size:var(--fs-md)">合同扫描件</div>
      <div class="file-list">
        <a
          v-for="(url, i) in lease.contract_files"
          :key="url + '-' + i"
          class="file-item"
          :class="{ 'is-disabled': !fileHrefs[url] }"
          :href="fileHrefs[url] || 'javascript:;'"
          :aria-disabled="!fileHrefs[url]"
          target="_blank"
          rel="noopener"
        >
          <el-icon :size="16"><Document /></el-icon>
          <span>附件 {{ i + 1 }}</span>
          <span class="text-12 text-muted">{{ url.split('.').pop().toUpperCase() }}</span>
        </a>
      </div>
      <div class="text-12 text-muted mt-8">扫描件含身份证信息，链接为短期有效的直链，过期请刷新页面，请勿转发。</div>
    </div>

    <!-- 租客信息 -->
    <div class="page-card mt-16" v-if="lease.tenant">
      <div class="fw-600 mb-16" style="font-size:var(--fs-md)">租客信息</div>
      <el-descriptions :column="3" border>
        <el-descriptions-item label="姓名">{{ lease.tenant.name }}</el-descriptions-item>
        <el-descriptions-item label="电话">{{ lease.tenant.phone }}</el-descriptions-item>
        <el-descriptions-item label="身份证号">
          <span class="num">{{ lease.tenant.id_card_masked || '—' }}</span>
          <el-button text type="primary" size="small" @click="$router.push('/tenants')">去租客管理查看</el-button>
        </el-descriptions-item>
        <el-descriptions-item label="紧急联系">{{ lease.tenant.emergency_contact || '—' }}</el-descriptions-item>
        <el-descriptions-item label="职业">{{ lease.tenant.occupation || '—' }}</el-descriptions-item>
        <el-descriptions-item label="黑名单">{{ lease.tenant.is_blacklist ? '是' : '否' }}</el-descriptions-item>
      </el-descriptions>
    </div>

    <CheckoutDialog v-model="checkoutVisible" :lease="lease" @success="load" />
    <RenewDialog v-model="renewVisible" :lease="lease" @success="load" />
    <PaymentDrawer v-model="payVisible" :bill-id="payTarget" @success="load" />

    <!-- 手工杂费 -->
    <el-dialog v-model="manualVisible" title="添加杂费账单" width="560px">
      <el-alert
        type="info"
        :closable="false"
        class="mb-16"
        title="租金与水电由「生成月度账单」自动出账，押金由签约和退租结算生成，这里只登记额外杂费。"
      />
      <el-form :model="manualForm" label-width="90px">
        <el-form-item label="类型">
          <el-select v-model="manualForm.type" style="width:100%">
            <el-option v-for="(label, key) in MANUAL_BILL_TYPE" :key="key" :label="label" :value="key" />
          </el-select>
        </el-form-item>
        <el-form-item label="金额(元)" required><el-input-number v-model="manualForm.amount_due" :min="0.01" :precision="2" style="width:100%" /></el-form-item>
        <el-form-item label="应缴日"><el-date-picker v-model="manualForm.due_date" type="date" value-format="YYYY-MM-DD" /></el-form-item>
        <el-form-item label="备注"><el-input v-model="manualForm.remark" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="manualVisible = false">取消</el-button>
        <el-button type="primary" @click="saveManual">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { getLease, createBill, signFileUrl } from '../api'
import { money, MANUAL_BILL_TYPE, BILL_STATUS, LEASE_STATUS, PAY_CYCLE, todayStr, billTypeLabelOf } from '../utils/format'
import CheckoutDialog from '../components/CheckoutDialog.vue'
import RenewDialog from '../components/RenewDialog.vue'
import PaymentDrawer from '../components/PaymentDrawer.vue'

const route = useRoute()
const lease = ref({})
const loading = ref(true)
const error = ref(null)
const depositDone = computed(() => Number(lease.value.deposit_paid || 0) >= Number(lease.value.deposit || 0))
const fixedFeeText = computed(() =>
  (lease.value.fixed_fees || []).map((f) => `${f.name} ${f.amount}`).join('、')
)
const payVisible = ref(false)
const payTarget = ref(null)
const checkoutVisible = ref(false)
const renewVisible = ref(false)
const manualVisible = ref(false)
const manualForm = reactive({ type: 'other', amount_due: null, due_date: todayStr(), remark: '' })

const load = async () => {
  loading.value = true
  error.value = null
  try {
    lease.value = await getLease(route.params.id)
    resolveFileLinks()
  } catch (e) {
    error.value = e
  } finally {
    loading.value = false
  }
}

// 合同扫描件不能把 token 拼进链接，逐个向后端换短期签名直链（10 分钟有效）
const fileHrefs = ref({})
const resolveFileLinks = async () => {
  const files = lease.value.contract_files || []
  const results = await Promise.allSettled(files.map((url) => signFileUrl(url)))
  const map = {}
  files.forEach((url, i) => {
    map[url] = results[i].status === 'fulfilled' ? results[i].value : ''
  })
  fileHrefs.value = map
}

const saveManual = async () => {
  if (!manualForm.amount_due) return ElMessage.warning('请填写金额')
  await createBill({ lease_id: lease.value.id, ...manualForm })
  ElMessage.success('已添加')
  manualVisible.value = false
  load()
}

onMounted(load)
</script>

<style scoped>
.file-list { display: flex; flex-wrap: wrap; gap: 10px; }
.file-item {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 8px 14px;
  border: 1px solid var(--border);
  border-radius: 10px;
  color: var(--text-body);
  text-decoration: none;
  transition: all 0.15s ease;
}
.file-item:hover { border-color: var(--primary); color: var(--primary); background: var(--primary-light); }
.file-item.is-disabled { opacity: 0.5; pointer-events: none; }
</style>
