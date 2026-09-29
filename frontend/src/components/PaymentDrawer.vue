<template>
  <el-drawer v-model="visible" title="登记收款" size="440px" :destroy-on-close="true">
    <div v-if="bill">
      <!-- 账单摘要 -->
      <div class="bill-summary">
        <div class="summary-top">
          <span class="summary-title">{{ bill.courtyard_name }} · {{ bill.room_no }} · {{ bill.tenant_name }}</span>
        </div>
        <div class="summary-tags">
          <el-tag size="small" effect="light" :type="bill.type_label === '租金+水电' ? 'primary' : 'info'">{{ bill.type_label }}</el-tag>
          <span class="text-13 text-secondary num">{{ bill.period }}</span>
          <span class="summary-no num">{{ bill.bill_no }}</span>
        </div>

        <!-- 本次待收（主视觉） -->
        <div class="due-hero">
          <div class="due-label">本次待收</div>
          <div class="due-value num">{{ money(remaining) }}</div>
        </div>

        <!-- 应收 / 已收 / 待收 -->
        <div class="amounts">
          <div class="cell">
            <span class="k">应收</span>
            <span class="v num">{{ money(bill.amount_due) }}</span>
          </div>
          <div class="cell">
            <span class="k">已收</span>
            <span class="v num ok">{{ money(bill.amount_received) }}</span>
          </div>
          <div class="cell">
            <span class="k">待收</span>
            <span class="v num bad">{{ money(remaining) }}</span>
          </div>
        </div>

        <!-- 费用明细 -->
        <div v-if="detailRows.length" class="detail-box">
          <div class="detail-title">费用明细</div>
          <div v-for="d in detailRows" :key="d.label" class="detail-row">
            <StateDot :color="d.color" />
            <span class="k">{{ d.label }}</span>
            <span class="v num">{{ money(d.value) }}</span>
          </div>
        </div>
      </div>

      <!-- 收款表单 -->
      <div class="section-title">收款信息</div>
      <el-form label-width="80px">
        <el-form-item label="收款金额">
          <el-input-number v-model="form.amount" :min="0.01" :max="remaining" :precision="2" :step="100" style="width:100%" />
        </el-form-item>
        <el-form-item label="收款方式">
          <el-radio-group v-model="form.pay_method">
            <el-radio-button v-for="(label, key) in PAY_METHOD" :key="key" :value="key">{{ label }}</el-radio-button>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <div class="text-12 text-muted">支持部分收款，多次收款自动累计核销。</div>
    </div>

    <template #footer>
      <template v-if="bill">
        <el-button @click="visible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submit">确认收款</el-button>
      </template>
    </template>
  </el-drawer>
  <ReceiptShareDialog v-model="receiptVisible" :code="receiptCode" />
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { getBill, payBill, createReceipt } from '../api'
import ReceiptShareDialog from './ReceiptShareDialog.vue'
import StateDot from './StateDot.vue'
import { money, PAY_METHOD, SEMANTIC } from '../utils/format'

const props = defineProps({ billId: { type: Number, default: null } })
const emit = defineEmits(['success'])

const visible = defineModel({ type: Boolean, default: false })
const bill = ref(null)
const saving = ref(false)
const form = reactive({ amount: null, pay_method: 'wechat' })
const idempotencyKey = ref('')
const receiptVisible = ref(false)
const receiptCode = ref('')

const remaining = computed(() => bill.value ? +(bill.value.amount_due - bill.value.amount_received).toFixed(2) : 0)

// 综合账单的费用明细行（只展示有金额的项）
const detailRows = computed(() => {
  const d = bill.value?.detail
  if (!d || typeof d !== 'object') return []
  const rows = []
  if (Number(d.rent) > 0) rows.push({ label: '租金', value: Number(d.rent), color: SEMANTIC.primary })
  if (Number(d.water) > 0) rows.push({ label: '水费', value: Number(d.water), color: SEMANTIC.info })
  if (Number(d.electric) > 0) rows.push({ label: '电费', value: Number(d.electric), color: SEMANTIC.warning })
  if (Number(d.gas) > 0) rows.push({ label: '燃气费', value: Number(d.gas), color: SEMANTIC.danger })
  if (Number(d.other) > 0) rows.push({ label: '其他', value: Number(d.other), color: SEMANTIC.muted })
  return rows
})

watch(visible, async (v) => {
  if (v && props.billId) {
    bill.value = await getBill(props.billId)
    form.amount = remaining.value
    form.pay_method = 'wechat'
    idempotencyKey.value = `web-${props.billId}-${Date.now()}`
  }
})

const submit = async () => {
  if (!form.amount || form.amount <= 0) return ElMessage.warning('请输入收款金额')
  saving.value = true
  try {
    const data = await payBill(props.billId, {
      amount: form.amount,
      pay_method: form.pay_method,
      idempotency_key: idempotencyKey.value,
    })
    if (data.duplicated) {
      ElMessage.info('该收款已提交过，未重复记账')
    } else {
      ElMessage.success(`收款成功，收据号 ${data.payment.voucher_no}`)
    }
    visible.value = false
    emit('success')
    // 收款成功直接给出电子收据分享链接(失败不阻断,列表里仍可补发)
    try {
      const r = await createReceipt(props.billId, data.payment.id)
      receiptCode.value = r.code
      receiptVisible.value = true
    } catch {}
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.bill-summary {
  background: var(--fill);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px;
}
.summary-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.summary-title { font-size:var(--fs-sm); font-weight: 600; color: var(--text-title); }
.summary-tags { display: flex; align-items: center; gap: 8px; margin-top: 8px; }
.summary-no { margin-left: auto; font-size:var(--fs-xs); color: var(--text-muted); }

.due-hero {
  margin-top: 14px;
  text-align: center;
  background: var(--card);
  border: 1px dashed var(--border);
  border-radius: 10px;
  padding: 12px 0 10px;
}
.due-label { font-size:var(--fs-xs); color: var(--text-secondary); }
.due-value { font-size: var(--fs-kpi); font-weight: 700; color: var(--danger); line-height: 1.35; }

.amounts {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  margin-top: 10px;
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 10px;
  overflow: hidden;
}
.cell { display: flex; flex-direction: column; align-items: center; gap: 2px; padding: 9px 0; }
.cell + .cell { border-left: 1px solid var(--border); }
.cell .k { font-size:var(--fs-xs); color: var(--text-muted); }
.cell .v { font-size:var(--fs-md); font-weight: 600; color: var(--text-title); }
.cell .v.ok { color: var(--success); }
.cell .v.bad { color: var(--danger); }

.detail-box {
  margin-top: 10px;
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 6px 14px 8px;
}
.detail-title { font-size:var(--fs-xs); color: var(--text-muted); padding: 6px 0 2px; }
.detail-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 0;
  border-bottom: 1px dashed var(--line-soft);
}
.detail-row:last-child { border-bottom: none; }
.detail-row .k { flex: 1; font-size:var(--fs-sm); color: var(--text-body); }
.detail-row .v { font-weight: 600; color: var(--text-title); }

.section-title {
  font-size:var(--fs-sm);
  font-weight: 600;
  color: var(--text-title);
  margin: 18px 0 12px;
  padding-left: 8px;
  border-left: 3px solid var(--primary);
  line-height: 1.2;
}
</style>
