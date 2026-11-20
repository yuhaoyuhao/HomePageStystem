import { computed, reactive, ref, watch } from 'vue'
import { getBill, refundPayment } from '../api'
import { handledByRequestLayer } from '../api/request'
import { notify } from '../services/feedback'
import { money, toCents } from '../utils/format'
import { newIdempotencyKey } from '../utils/idempotency'

/**
 * 普通账单退款（仅管理员）：先取账单详情，再让管理员选择原收款流水与退款效果，
 * 避免列表摘要缺字段时误退款。每笔原收款能退多少以后端给的 `refundable_amount` 为准。
 *
 * `isAdmin` 是 ref；`onDone` 在退款成功后调用（页面用它刷新列表）。
 */
export function useOrdinaryRefund({ isAdmin, onDone }) {
  const ordinaryRefundVisible = ref(false)
  const ordinaryRefundLoading = ref(false)
  const ordinaryRefunding = ref(false)
  const ordinaryRefundTarget = ref(null)
  const ordinaryRefundDetail = ref(null)
  const ordinaryRefundForm = reactive({
    payment_id: null,
    amount: null,
    pay_method: 'cash',
    effect: 'restore_due',
    idempotency_key: '',
    remark: '',
  })
  const ordinaryRefundEffectItems = [
    { label: '恢复待收', value: 'restore_due' },
    { label: '同步减免', value: 'discount' },
  ]
  const canOrdinaryRefund = (row) => isAdmin.value && !row?.is_refund && row?.status !== 'voided' && Number(row?.amount_received || 0) > 0
  const ordinaryRefundPaymentItems = computed(() => (ordinaryRefundDetail.value?.payments || [])
    .filter((payment) => payment.direction === 'in' && Number(payment.refundable_amount || 0) > 0)
    .map((payment) => ({
      value: payment.id,
      label: `${payment.voucher_no || `流水 #${payment.id}`} · 可退 ${money(payment.refundable_amount)} · ${payment.paid_at || '—'}`,
    })))
  const ordinaryRefundPayment = computed(() => (ordinaryRefundDetail.value?.payments || []).find((payment) => payment.id === ordinaryRefundForm.payment_id) || null)
  const ordinaryRefundRemaining = computed(() => Number(ordinaryRefundPayment.value?.refundable_amount || 0))
  const selectOrdinaryRefundPayment = (paymentId) => {
    const payment = (ordinaryRefundDetail.value?.payments || []).find((item) => item.id === paymentId)
    ordinaryRefundForm.amount = payment ? Number(payment.refundable_amount) : null
    ordinaryRefundForm.idempotency_key = newIdempotencyKey(`ordinary-refund-${ordinaryRefundTarget.value?.id || 'bill'}-${paymentId || 'payment'}`)
  }
  watch(() => ordinaryRefundForm.payment_id, (paymentId, previous) => {
    if (paymentId !== previous) selectOrdinaryRefundPayment(paymentId)
  })

  const openOrdinaryRefund = async (row) => {
    if (!canOrdinaryRefund(row) || ordinaryRefundLoading.value || ordinaryRefunding.value) return
    ordinaryRefundTarget.value = { ...row }
    ordinaryRefundDetail.value = null
    ordinaryRefundForm.payment_id = null
    ordinaryRefundForm.amount = null
    ordinaryRefundForm.effect = 'restore_due'
    ordinaryRefundForm.pay_method = 'cash'
    ordinaryRefundForm.remark = ''
    ordinaryRefundLoading.value = true
    ordinaryRefundVisible.value = true
    try {
      ordinaryRefundDetail.value = await getBill(row.id)
      const first = ordinaryRefundPaymentItems.value[0]
      if (first) ordinaryRefundForm.payment_id = first.value
      else notify.warning('没有可退款的原收款')
    } catch (error) {
      ordinaryRefundVisible.value = false
      if (!handledByRequestLayer(error)) notify.error(error?.message || '读取账单收款失败，请重试')
    } finally {
      ordinaryRefundLoading.value = false
    }
  }

  const submitOrdinaryRefund = async () => {
    if (ordinaryRefunding.value || !isAdmin.value || !ordinaryRefundTarget.value || !ordinaryRefundPayment.value) return
    const amount = Number(ordinaryRefundForm.amount)
    if (!Number.isFinite(amount) || amount <= 0) return notify.warning('请输入退款金额')
    if (toCents(amount) > toCents(ordinaryRefundRemaining.value)) return notify.warning(`退款金额不能超过原收款可退余额 ${money(ordinaryRefundRemaining.value)}`)
    ordinaryRefunding.value = true
    try {
      await refundPayment(ordinaryRefundTarget.value.id, ordinaryRefundForm.payment_id, {
        amount,
        pay_method: ordinaryRefundForm.pay_method,
        effect: ordinaryRefundForm.effect,
        idempotency_key: ordinaryRefundForm.idempotency_key || newIdempotencyKey(`ordinary-refund-${ordinaryRefundTarget.value.id}-${ordinaryRefundForm.payment_id}`),
        remark: ordinaryRefundForm.remark || undefined,
      })
      notify.success(ordinaryRefundForm.effect === 'discount' ? '已退款并同步减免应收' : '已退款，账单恢复待收')
      ordinaryRefundVisible.value = false
      onDone()
    } catch (error) {
      if (!handledByRequestLayer(error)) notify.error(error?.message || '退款失败，请重试')
    } finally {
      ordinaryRefunding.value = false
    }
  }

  return {
    ordinaryRefundVisible, ordinaryRefundLoading, ordinaryRefunding, ordinaryRefundTarget, ordinaryRefundDetail,
    ordinaryRefundForm, ordinaryRefundEffectItems, canOrdinaryRefund, ordinaryRefundPaymentItems,
    ordinaryRefundPayment, ordinaryRefundRemaining, selectOrdinaryRefundPayment,
    openOrdinaryRefund, submitOrdinaryRefund,
  }
}
