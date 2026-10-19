<template>
  <DialogPanel v-model="visible" :title="title" :description="description" width="40rem" :busy="saving">
    <LoadState v-if="loadError && !done.length" :error="loadError" error-description="没取到这间房的账单，请点重试" @retry="load" />
    <LoadState v-else-if="loading && !done.length" loading />
    <div v-else class="collect-body">
      <div v-if="loadError" class="collect-left" role="alert">已收的记录保留在下面，剩余账单暂时没取到，请重新加载后核对。<UButton color="neutral" variant="outline" @click="load">重新加载</UButton></div>
      <section v-if="done.length" class="collect-done" data-test="collect-done">
        <p class="done-head"><UIcon name="i-lucide-circle-check" />已收 <AmountValue :value="doneTotal" tone="ok" strong /></p>
        <ul class="bill-list">
          <li v-for="item in done" :key="item.payment.id" class="done-row">
            <span>{{ item.bill.period }} {{ item.bill.type_label }} · <AmountValue :value="item.payment.amount" /></span>
            <UButton color="neutral" variant="outline" icon="i-lucide-receipt" :loading="receiptBusy === item.payment.id" @click="sendReceipt(item)">发收据</UButton>
          </li>
        </ul>
      </section>
      <p v-if="!bills.length && !others.length && !done.length" class="collect-empty" data-test="collect-empty"><UIcon name="i-lucide-circle-check" />这间房没有要收的钱。</p>
      <p v-if="done.length && bills.length" class="collect-left" role="alert" data-test="collect-left">下面这些还没收上，请看提示后再点「收齐」。</p>
      <p v-if="saving && collectCount" class="collect-progress" role="status" data-test="collect-progress">正在处理第 {{ collectStep }} / {{ collectCount }} 笔，已收 {{ completedCount }} 笔</p>
      <ul v-if="bills.length" class="bill-list">
        <li v-for="bill in bills" :key="bill.id" class="bill-item" data-test="collect-bill">
          <div class="bill-head">
            <strong>{{ bill.period }} {{ bill.type_label }}</strong>
            <span class="bill-left">还差 <AmountValue :value="remainingOf(bill)" tone="bad" strong /></span>
          </div>
          <span v-if="collectProgress[bill.id]" class="collect-item-status" :class="'is-' + collectProgress[bill.id]">{{ PROGRESS_LABEL[collectProgress[bill.id]] }}</span>
          <ChargeBreakdown :lines="bill.charge_lines || []" />
          <div v-if="warningOf(bill)" class="bill-warning" role="alert" data-test="collect-warning">
            <UIcon name="i-lucide-triangle-alert" /><p>{{ warningOf(bill) }}</p>
            <UButton color="warning" variant="outline" :disabled="saving" :to="{ path: '/meters', query: { period: bill.period, room_id: bill.room_id, return_bill_id: bill.id } }" @click="visible = false">先去抄表</UButton>
          </div>
          <UButton v-if="bills.length > 1" color="neutral" variant="ghost" class="pay-one" :disabled="saving" @click="paymentBill = bill.id">只收这一笔</UButton>
        </li>
      </ul>
      <!-- 同一间房以前住过的人欠的钱：不算进「收齐」，避免收到现在这位租客头上 -->
      <section v-if="others.length" class="other-bills" data-test="collect-others">
        <h3>以前租客的欠款</h3>
        <ul class="bill-list">
          <li v-for="bill in others" :key="bill.id" class="done-row">
            <span>{{ bill.tenant_name || '未填租客' }} · {{ bill.period }} {{ bill.type_label }} · 还差 <AmountValue :value="remainingOf(bill)" tone="bad" /></span>
            <UButton color="neutral" variant="outline" :disabled="saving" @click="paymentBill = bill.id">单独收</UButton>
          </li>
        </ul>
      </section>
      <fieldset v-if="bills.length" class="method-group">
        <legend>收款方式</legend>
        <UButton v-for="item in methodItems" :key="item.value" size="lg" :disabled="saving" :color="payMethod === item.value ? 'primary' : 'neutral'" :variant="payMethod === item.value ? 'solid' : 'outline'" :aria-pressed="payMethod === item.value" @click="payMethod = item.value">{{ item.label }}</UButton>
      </fieldset>
    </div>
    <template #footer>
      <template v-if="bills.length && !loadError">
        <UButton color="neutral" variant="outline" :disabled="saving" @click="visible = false">取消</UButton>
        <UButton size="xl" color="primary" icon="i-lucide-circle-dollar-sign" :loading="saving" :disabled="loading" data-test="collect-all" @click="collectAll">收齐 {{ money(total) }}</UButton>
      </template>
      <UButton v-else-if="!loading || loadError" color="neutral" variant="outline" @click="visible = false">关闭</UButton>
    </template>
  </DialogPanel>
  <PaymentDrawer v-model="paymentOpen" :bill-id="paymentBill" @success="onSinglePaid" />
  <ReceiptShareDialog v-model="receiptVisible" :code="receiptCode" />
</template>
<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { createReceipt, getBill, listBills, payBill } from '../api'
import { manualPayMethodItems, money } from '../utils/format'
import { newIdempotencyKey } from '../utils/idempotency'
import { rememberPayMethod, rememberedPayMethod, settleWarning } from '../utils/collect'
import { confirmAction, notify } from '../services/feedback'
import DialogPanel from './ui/DialogPanel.vue'
import LoadState from './ui/LoadState.vue'
import AmountValue from './ui/AmountValue.vue'
import ChargeBreakdown from './ui/ChargeBreakdown.vue'
import PaymentDrawer from './PaymentDrawer.vue'
import ReceiptShareDialog from './ReceiptShareDialog.vue'

/**
 * 按房间收租：现在这位租客所有没收齐的钱放在一屏，一个按钮收齐。
 * 每张单各记一笔流水（register_payment 按单记账），幂等键在取到账单时生成一次，
 * 中途失败后重试沿用同一个键，已记过的那笔不会重复入账。
 */
const props = defineProps({ room: { type: Object, default: null } })
const emit = defineEmits(['success'])
const visible = defineModel({ type: Boolean, default: false })

const bills = ref([]), others = ref([]), done = ref([])
const PROGRESS_LABEL = { waiting: '等待收款', running: '正在收款', success: '已登记', error: '未收成功，可重试' }
const collectProgress = reactive({})
const collectStep = ref(0), collectCount = ref(0), completedCount = ref(0)
const loading = ref(false), loadError = ref(null), saving = ref(false)
const payMethod = ref('cash')
const keys = new Map()
const paymentBill = ref(null)
const paymentOpen = computed({ get: () => paymentBill.value != null, set: (value) => { if (!value) paymentBill.value = null } })
const receiptVisible = ref(false), receiptCode = ref(''), receiptBusy = ref(null)
const methodItems = computed(() => manualPayMethodItems())

const lease = computed(() => props.room?.current_lease || {})
const title = computed(() => `${props.room?.room_no || ''} 收租`)
const description = computed(() => [lease.value.tenant_name, lease.value.tenant_phone].filter(Boolean).join(' · ') || '收这间房没交齐的钱')
const cents = (value) => Math.round(Number(value || 0) * 100)
const remainingOf = (bill) => Math.max(0, cents(bill.amount_due) - cents(bill.amount_received)) / 100
const total = computed(() => bills.value.reduce((sum, bill) => sum + cents(remainingOf(bill)), 0) / 100)
const doneTotal = computed(() => done.value.reduce((sum, item) => sum + cents(item.payment.amount), 0) / 100)
const warningOf = (bill) => settleWarning(bill.utility_missing, bill.period)
// 续约后合同换了，人没换：按租客认，不按合同认
const isCurrentTenant = (bill) => bill.lease_id === lease.value.id || (bill.tenant_id != null && bill.tenant_id === lease.value.tenant_id)

let loadVersion = 0, disposed = false
async function load() {
  const version = ++loadVersion
  const roomId = props.room?.id
  loadError.value = null
  if (!visible.value || !roomId) {
    bills.value = []
    others.value = []
    return
  }
  loading.value = true
  try {
    const page = await listBills({ room_id: roomId, status: 'unpaid', page_size: 100 })
    // 退还单是房东付钱给租客，不在收租里
    const ids = (page?.items || []).filter((bill) => bill.direction === 'in' && !bill.is_refund).map((bill) => bill.id)
    // 详情带 utility_missing（收齐前还没录的水电）；一间房待收的单一般只有一两张
    const details = await Promise.all(ids.map((id) => getBill(id)))
    if (disposed || version !== loadVersion) return
    const open = details
      .filter((bill) => remainingOf(bill) > 0)
      .sort((a, b) => String(a.due_date).localeCompare(String(b.due_date)) || a.id - b.id)
    bills.value = open.filter(isCurrentTenant)
    others.value = open.filter((bill) => !isCurrentTenant(bill))
    bills.value.forEach((bill) => { if (!keys.has(bill.id)) keys.set(bill.id, newIdempotencyKey(`room-${bill.id}`)) })
  } catch (error) {
    if (!disposed && version === loadVersion) loadError.value = error
  } finally {
    if (!disposed && version === loadVersion) loading.value = false
  }
}

watch([visible, () => props.room?.id], ([open]) => {
  if (open) {
    done.value = []; keys.clear(); payMethod.value = rememberedPayMethod()
    Object.keys(collectProgress).forEach(id => delete collectProgress[id])
    collectStep.value = 0; collectCount.value = 0; completedCount.value = 0
  }
  load()
}, { immediate: true })
onBeforeUnmount(() => { disposed = true; ++loadVersion })

async function collectAll() {
  if (saving.value || loading.value || !bills.value.length) return
  // 确认框开着时也算忙：连点两下不会排出两个确认、跑两遍收款
  saving.value = true
  const method = payMethod.value
  const paid = []
  try {
    const warned = bills.value.filter((bill) => warningOf(bill))
    if (warned.length) {
      const go = await confirmAction(warned.map(warningOf).join('\n'), { title: '还没抄表', confirmLabel: '仍然收齐', cancelLabel: '先不收', tone: 'warning' })
      if (!go || disposed || !visible.value) return
    }
    const queue = [...bills.value]
    collectCount.value = queue.length
    collectStep.value = 0
    completedCount.value = 0
    queue.forEach(bill => { collectProgress[bill.id] = 'waiting' })
    try {
      for (const [index, bill] of queue.entries()) {
        collectStep.value = index + 1
        collectProgress[bill.id] = 'running'
        try {
          const data = await payBill(bill.id, { amount: remainingOf(bill), pay_method: method, remark: '', idempotency_key: keys.get(bill.id) })
          paid.push({ bill, payment: data.payment })
          collectProgress[bill.id] = 'success'
          completedCount.value += 1
        } catch (error) {
          collectProgress[bill.id] = 'error'
          throw error
        }
      }
      rememberPayMethod(method)
      notify.success(`已收齐 ${money(paid.reduce((sum, item) => sum + cents(item.payment.amount), 0) / 100)}`)
    } catch {
      // 出错的那张由请求层提示原因；已收的照常列出，没收上的重新取数后留在下面，可以再点一次
      for (const bill of queue) if (collectProgress[bill.id] === 'waiting') delete collectProgress[bill.id]
      if (paid.length) notify.warning(`已收 ${paid.length} 笔，还有没收上的，请看提示后再试`)
    }
  } finally {
    saving.value = false
  }
  if (paid.length) {
    done.value = [...done.value, ...paid]
    emit('success')
  }
  await load()
}

function onSinglePaid() {
  emit('success')
  load()
}

async function sendReceipt(item) {
  if (receiptBusy.value) return
  receiptBusy.value = item.payment.id
  try {
    const receipt = await createReceipt(item.bill.id, item.payment.id)
    receiptCode.value = receipt.code
    receiptVisible.value = true
  } finally {
    receiptBusy.value = null
  }
}
</script>
<style scoped>
.bill-list { display: grid; gap: var(--sp-15); margin: 0; padding: 0; list-style: none; }
.bill-item { display: grid; gap: var(--sp-1); padding: var(--sp-2); border: 1px solid var(--line); border-radius: var(--radius); background: var(--card); }
.bill-head { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: var(--sp-1); color: var(--text-title); font-size: var(--fs-md); }
.bill-left { color: var(--text-body); }
.bill-left :deep(.amount-value) { font-size: var(--fs-section); }
.bill-warning { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: var(--sp-1); padding: var(--sp-15); border: 1px solid var(--warning-border); border-radius: var(--radius-control); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-sm); }
.bill-warning p { margin: 0; line-height: 1.5; }
.bill-warning > :last-child { grid-column: 2; justify-self: start; }
.pay-one { justify-self: start; }
.collect-body { display: grid; gap: var(--sp-2); }
.collect-progress { padding: var(--sp-1) var(--sp-15); border-radius: var(--radius-control); background: var(--primary-light); color: var(--primary); font-size: var(--fs-sm); }
.collect-item-status { font-size: var(--fs-xs); color: var(--text-secondary); }
.collect-item-status.is-running { color: var(--primary); }
.collect-item-status.is-success { color: var(--success); }
.collect-item-status.is-error { color: var(--danger); }
.method-group { display: flex; flex-wrap: wrap; gap: var(--sp-1); margin: 0; padding: 0; border: 0; }
.method-group legend { width: 100%; margin-bottom: var(--sp-1); padding: 0; color: var(--text-title); font-size: var(--fs-md); font-weight: 600; }
.collect-empty, .done-head { display: flex; align-items: center; gap: var(--sp-1); color: var(--success); font-size: var(--fs-section); }
.collect-done { display: grid; gap: var(--sp-15); }
.collect-left { padding: var(--sp-1) var(--sp-15); border-radius: var(--radius-control); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-sm); }
.other-bills { display: grid; gap: var(--sp-1); }
.other-bills h3 { color: var(--text-secondary); font-size: var(--fs-sm); }
.done-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--sp-1); padding: var(--sp-15) 0; border-bottom: 1px solid var(--line-soft); font-size: var(--fs-md); }
</style>
