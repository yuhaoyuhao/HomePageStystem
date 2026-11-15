<template>
  <DialogPanel v-model="visible" title="登记收款" description="核对账单后登记本次收款，可分次收款。" width="54rem" :busy="saving">
    <LoadState v-if="loadError" :error="loadError" :error-description="loadError?.message || '账单加载失败，请重试'" @retry="loadBill" />
    <LoadState v-else-if="loading" loading />

    <div v-else-if="bill" class="payment-content">
      <div class="bill-summary">
        <div class="summary-top"><span class="summary-title">{{ bill.courtyard_name }} · {{ bill.room_no }} · {{ bill.tenant_name }}</span></div>
        <div class="summary-tags">
          <span class="bill-type-badge">{{ bill.type_label }}</span>
          <span class="text-muted num">{{ bill.period }}</span>
          <span class="summary-no num">{{ bill.bill_no }}</span>
        </div>

        <div class="amounts">
          <div class="cell"><span class="k">应收</span><AmountValue :value="bill.amount_due" /></div>
          <div class="cell"><span class="k">已收</span><AmountValue :value="bill.amount_received" /></div>
          <div class="cell"><span class="k">本次待收</span><AmountValue :value="remaining" :tone="bill.effective_status === 'overdue' ? 'bad' : 'default'" strong /></div>
        </div>
        <p v-if="billOverpaid(bill) > 0" class="overpaid-note" data-test="overpaid-note">{{ overpaidNote(billOverpaid(bill)) }}</p>

        <details v-if="detailRows.length" class="payment-details">
          <summary>查看费用明细</summary>
          <ChargeBreakdown :lines="detailRows" />
        </details>
      </div>

      <section class="payment-form" aria-label="收款信息">
      <div class="section-title-bar">本次收款</div>
      <div class="form-grid">
        <UFormField label="收款金额（元）" name="payment-amount" required :error="amountError || undefined">
          <UInputNumber ref="amountInput" v-model="form.amount" class="w-full payment-amount" :disabled="saving" :increment="false" :decrement="false" disable-wheel-change :min="0" :step="0.01" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" />
        </UFormField>
        <UFormField label="收款方式" name="payment-method">
          <USelect v-model="form.pay_method" :items="payMethodItems" value-key="value" class="w-full" :disabled="saving" />
        </UFormField>
        <UFormField label="备注（选填）" name="payment-remark">
          <UTextarea v-model="form.remark" :rows="2" class="w-full" :disabled="saving" placeholder="例如：房东代收、分次缴纳" />
        </UFormField>
      </div>
      <div class="text-muted payment-help">可分次收款，每次收款都会更新账单余额。</div>
      <div v-if="meterWarning" class="settle-warning" role="alert" data-test="settle-warning">
        <UIcon name="i-lucide-triangle-alert" />
        <p>{{ meterWarning }}</p>
        <UButton color="warning" variant="outline" :disabled="saving" :to="meterLink" @click="visible = false">先去抄表</UButton>
      </div>
      <details v-if="paymentRecords.length" class="payment-records" aria-label="已有收款记录">
        <summary>已有收款记录（{{ paymentRecords.length }}）</summary>
        <ul>
          <li v-for="record in paymentRecords" :key="record.id" class="payment-record">
            <span class="record-main">
              <AmountValue :value="record.amount" :tone="record.direction === 'out' ? 'bad' : 'default'" strong />
              <span class="text-muted">{{ record.direction === 'out' ? '退款' : '收款' }} · {{ record.pay_method_label || PAY_METHOD[record.pay_method] || record.pay_method || '—' }} · <span class="num">{{ formatPaidAt(record.paid_at) }}</span></span>
            </span>
            <span class="record-voucher num text-muted">{{ record.voucher_no }}</span>
            <span v-if="record.remark" class="record-remark">备注：{{ record.remark }}</span>
          </li>
        </ul>
      </details>
      </section>
    </div>

    <template #footer>
      <template v-if="bill && !loading && !loadError">
        <UButton color="neutral" variant="outline" :disabled="saving" @click="visible = false">取消</UButton>
        <UButton color="primary" :loading="saving" :disabled="bill.id !== billId" @click="submit">确认收款</UButton>
      </template>
    </template>
  </DialogPanel>
  <ReceiptShareDialog v-model="receiptVisible" :code="receiptCode" :next-label="nextBillId ? '下一笔待收' : ''" @continue="continueNext" />
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { getBill, payBill, createReceipt } from '../api'
import ReceiptShareDialog from './ReceiptShareDialog.vue'
import DialogPanel from './ui/DialogPanel.vue'
import AmountValue from './ui/AmountValue.vue'
import LoadState from './ui/LoadState.vue'
import ChargeBreakdown from './ui/ChargeBreakdown.vue'
import { PAY_METHOD, billOverpaid, manualPayMethodItems, money, overpaidNote } from '../utils/format'
import { newIdempotencyKey } from '../utils/idempotency'
import { rememberPayMethod, rememberedPayMethod, settleWarning, settlesBill } from '../utils/collect'
import { confirmAction, notify } from '../services/feedback'

const props = defineProps({ billId: { type: Number, default: null }, nextBillId: { type: Number, default: null } })
const emit = defineEmits(['success', 'next'])

const visible = defineModel({ type: Boolean, default: false })
const bill = ref(null)
const loading = ref(false)
const loadError = ref(null)
const saving = ref(false)
const form = reactive({ amount: null, pay_method: 'cash', remark: '' })
const amountInput = ref(null)
const amountError = ref('')
const idempotencyKey = ref('')
const receiptVisible = ref(false)
const receiptCode = ref('')
const continueNext = async () => {
  const id = props.nextBillId
  if (!id) return
  receiptVisible.value = false
  await nextTick()
  emit('next', id)
}
watch(() => form.amount, () => { amountError.value = '' }, { flush: 'sync' })
// 押金抵扣只由退租结算产生，手工收款/退款下拉不提供
const payMethodItems = computed(() => manualPayMethodItems())

// 已收超过应收（退租截断后押金里有结余）时不再显示负数：这里只回答「还能收多少」
const remaining = computed(() => (bill.value ? Math.max(0, +(bill.value.amount_due - bill.value.amount_received).toFixed(2)) : 0))

// 名称和完整行项目由 Charges 提供，前端只决定表现（包括负数减免）。
const detailRows = computed(() => (bill.value?.charge_lines || []).map((line) => ({
  ...line,
  value: line.amount,
})))
// 账单详情带回的收款流水；备注由后端 payment.remark 提供，有值才展示
const paymentRecords = computed(() => (Array.isArray(bill.value?.payments) ? bill.value.payments : []))
// 只在「这次会收齐」时提醒：分次收款不锁读数，提醒了反而让人不敢收
const meterWarning = computed(() => (bill.value && settlesBill(form.amount, remaining.value) ? settleWarning(bill.value.utility_missing, bill.value.period) : ''))
const meterLink = computed(() => ({ path: '/meters', query: { period: bill.value?.period, room_id: bill.value?.room_id, return_bill_id: props.billId } }))
const formatPaidAt = (value) => (value ? String(value).replace('T', ' ').slice(0, 16) : '—')

let loadVersion = 0
let disposed = false
const loadBill = async () => {
  const version = ++loadVersion
  const id = props.billId
  bill.value = null
  form.amount = null
  amountError.value = ''
  form.remark = ''
  idempotencyKey.value = ''
  loadError.value = null
  loading.value = false
  if (!visible.value || !id) return
  loading.value = true
  try {
    const data = await getBill(id)
    if (disposed || version !== loadVersion || !visible.value || props.billId !== id) return
    if (data.is_refund) throw new Error('退款单请使用登记退款')
    bill.value = data
    form.amount = remaining.value
    form.pay_method = rememberedPayMethod()
    form.remark = ''
  } catch (error) {
    if (!disposed && version === loadVersion) loadError.value = error
    return
  } finally {
    if (!disposed && version === loadVersion) loading.value = false
  }
  // 幂等键生成放在 try 之外：它只服务于「提交去重」，不是取数的一环；
  // 取数失败时也不该带着半个键去提交。
  if (!disposed && version === loadVersion) idempotencyKey.value = newIdempotencyKey(`web-${id}`)
}
watch([visible, () => props.billId], loadBill, { immediate: true })
onBeforeUnmount(() => { disposed = true; ++loadVersion })

const submit = async () => {
  if (saving.value || loading.value || loadError.value || !visible.value || !bill.value || bill.value.id !== props.billId) return
  const showAmountError = (message) => {
    amountError.value = message
    nextTick(() => {
      const root = amountInput.value?.$el
      const input = root?.matches?.('input') ? root : root?.querySelector?.('input')
      input?.focus()
    })
  }
  if (!form.amount || form.amount <= 0) return showAmountError('请输入收款金额')
  // 不靠输入框 max 夹值：想收 500 敲成 5000，失焦后悄悄变成全部待收额，用户照样点确认（C-08）
  if (Math.round(form.amount * 100) > Math.round(remaining.value * 100)) return showAmountError(`收款金额不能超过本次待收 ${money(remaining.value)}`)
  // 确认框开着时就算忙：连点两下不会排出两个确认框
  saving.value = true
  if (meterWarning.value) {
    const go = await confirmAction(meterWarning.value, { title: '还没抄表', confirmLabel: '仍然收齐', cancelLabel: '先不收', tone: 'warning' })
    if (!go || disposed || !visible.value || bill.value?.id !== props.billId) {
      saving.value = false
      return
    }
  }
  const id = bill.value.id
  const version = loadVersion
  const payload = { ...form, idempotency_key: idempotencyKey.value }
  try {
    const data = await payBill(id, payload)
    rememberPayMethod(payload.pay_method)
    if (data.duplicated) {
      notify.info('该收款已提交过，未重复记账')
    } else {
      notify.success(`收款成功，收据号 ${data.payment.voucher_no}`)
    }
    if (!disposed && version === loadVersion) visible.value = false
    emit('success')
    // 收款成功直接给出电子收据分享链接(失败不阻断,列表里仍可补发)
    try {
      const r = await createReceipt(id, data.payment.id)
      if (!disposed && !visible.value) {
        receiptCode.value = r.code
        receiptVisible.value = true
      }
    } catch {}
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.payment-content { display: grid; grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr); align-items: start; gap: var(--sp-2); }
.payment-form { display: grid; min-width: 0; gap: var(--sp-15); }
.section-title-bar { padding-bottom: var(--sp-05); border-bottom: 1px solid var(--line-soft); color: var(--text-title); font-size: var(--fs-sm); font-weight: 600; }
.bill-summary {
  background: var(--fill);
  border-radius: var(--radius);
  padding: var(--sp-2);
}
.summary-top { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-1); }
.summary-title { font-size:var(--fs-sm); font-weight: 600; color: var(--text-title); }
.summary-tags { display: flex; align-items: center; flex-wrap: wrap; gap: var(--sp-1); margin-top: var(--sp-1); }
.summary-no { margin-left: auto; max-width: 100%; font-size:var(--fs-xs); color: var(--text-muted); overflow-wrap: anywhere; text-align: right; }

.amounts {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  margin-top: var(--sp-1);
  background: var(--card);
  border-radius: var(--radius-control);
  overflow: hidden;
}
.cell { display: flex; flex-direction: column; align-items: center; gap: var(--sp-05); padding: var(--sp-1) 0; min-width: 0; container-type: inline-size; }
.cell + .cell { border-left: 1px solid var(--line); }
.cell .k { font-size:var(--fs-xs); color: var(--text-muted); }
/* 金额按格子自己的宽度缩放：这一格只有抽屉半宽的三分之一，
   写死 17px / 32px 时，「¥1,040.00」会顶出格子右缘被裁掉一半。 */
.cell :deep(.amount-value) { font-size: clamp(var(--fs-sm), 20cqi, var(--fs-section)); font-weight: 600; color: var(--text-title); }
.cell:last-child :deep(.amount-value) { font-size: clamp(var(--fs-md), 23cqi, var(--fs-kpi)); }
.cell :deep(.amount-value.tone-bad) { color: var(--danger); }
.payment-details, .payment-records { border-top: 1px solid var(--line); }
.payment-details { margin-top: var(--sp-15); }
.payment-details summary, .payment-records summary { min-height: var(--control-height); display: flex; align-items: center; cursor: pointer; color: var(--primary-ink); font-size: var(--fs-sm); font-weight: 550; list-style: none; }
.payment-details summary::-webkit-details-marker, .payment-records summary::-webkit-details-marker { display: none; }
.payment-details summary::after, .payment-records summary::after { content: '⌄'; margin-left: auto; transition: transform var(--dur-fast) var(--ease-out); }
.payment-details[open] summary::after, .payment-records[open] summary::after { transform: rotate(180deg); }
.payment-details summary:focus-visible, .payment-records summary:focus-visible { outline: 2px solid var(--primary-ink); outline-offset: 2px; border-radius: var(--radius-xs); }
.bill-summary :deep(.charge-breakdown) { padding-top: var(--sp-05); }
.bill-summary :deep(.charge-row) { padding-block: var(--sp-1); font-size: var(--fs-sm); }
.bill-summary :deep(.charge-row .amount-value) { font-size: var(--fs-section); font-weight: 600; }
.payment-amount :deep(input) { padding-inline: var(--sp-15); text-align: left; font-size: var(--fs-section); }

.payment-records ul { display: grid; gap: var(--sp-1); margin: var(--sp-1) 0 0; padding: 0; list-style: none; }
.payment-record { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: var(--sp-05) var(--sp-1); padding: var(--sp-1) 0; border-bottom: 1px solid var(--line-soft); font-size: var(--fs-xs); }
.record-main { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--sp-1); min-width: 0; }
.record-voucher { overflow-wrap: anywhere; text-align: right; }
.record-remark { grid-column: 1 / -1; color: var(--text-secondary); overflow-wrap: anywhere; }
.payment-content .form-grid > :last-child { grid-column: 1 / -1; }
.payment-help { padding: var(--sp-1) var(--sp-15); background: var(--fill); border-radius: var(--radius-control); font-size: var(--fs-xs); }

@media (max-width: 767px) {
  .payment-content { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 430px) {
  .payment-content .form-grid { grid-template-columns: minmax(0, 1fr); }
  .amounts { grid-template-columns: 1fr; }
  .cell + .cell { border-left: 0; border-top: 1px solid var(--line); }
  .cell { flex-direction: row; justify-content: space-between; padding-inline: var(--sp-1); }
}

.settle-warning { display: grid; grid-template-columns: auto minmax(0, 1fr); align-items: start; gap: var(--sp-1); padding: var(--sp-15); border: 1px solid var(--warning-border); border-radius: var(--radius-control); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-sm); }
.settle-warning p { margin: 0; line-height: 1.5; }
.settle-warning > :last-child { grid-column: 2; justify-self: start; }
.overpaid-note { margin: var(--sp-1) 0 0; color: var(--text-muted); font-size: var(--fs-xs); line-height: 1.5; }
</style>
