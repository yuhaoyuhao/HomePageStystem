import { computed, nextTick, reactive, ref, watch } from 'vue'
import { getBill, refundPayment } from '../api'
import { handledByRequestLayer } from '../api/request'
import { confirmAction, notify } from '../services/feedback'
import { PAY_METHOD, manualPayMethodItems, money, toCents } from '../utils/format'
import { rememberedPayMethod } from '../utils/collect'
import { newIdempotencyKey } from '../utils/idempotency'
import { useFormSnapshot } from '../utils/formSnapshot'

/**
 * 普通账单退款（仅管理员）：先取账单详情，再让管理员选这次退的是哪一笔收款、退了以后怎么算。
 * 每笔收款能退多少以后端给的 `refundable_amount` 为准；这张单有没有能退的，以列表行的
 * `can_refund` 为准（后端 payment_service.refundable_receipts），页面不再自己猜。
 *
 * `isAdmin` 是 ref；`onDone` 在退款成功后调用（页面用它刷新列表）。
 */
export function useOrdinaryRefund({ isAdmin, onDone }) {
  const ordinaryRefundVisible = ref(false)
  const ordinaryRefundLoading = ref(false)
  const ordinaryRefunding = ref(false)
  const ordinaryRefundTarget = ref(null)
  const ordinaryRefundDetail = ref(null)
  const ordinaryRefundAmountError = ref('')
  const ordinaryRefundAmountInput = ref(null)
  const ordinaryRefundForm = reactive({
    payment_id: null,
    amount: null,
    pay_method: 'cash',
    effect: 'restore_due',
    idempotency_key: '',
    remark: '',
  })
  const { take: snapshotRefund, clear: clearRefundSnapshot, dirty: ordinaryRefundDirty } = useFormSnapshot(() => ({
    payment_id: ordinaryRefundForm.payment_id, amount: ordinaryRefundForm.amount, pay_method: ordinaryRefundForm.pay_method,
    effect: ordinaryRefundForm.effect, remark: ordinaryRefundForm.remark,
  }))
  // 说人话：管理员要回答的其实是「退了以后，租客还要不要再交这笔钱」
  const ordinaryRefundEffectItems = [
    { label: '租客还要补交（账单恢复待收）', value: 'restore_due' },
    { label: '不用再交了（应收同步减少）', value: 'discount' },
  ]
  const canOrdinaryRefund = (row) => isAdmin.value && row?.can_refund === true
  const refundablePayments = computed(() => (ordinaryRefundDetail.value?.payments || [])
    .filter((payment) => payment.direction === 'in' && Number(payment.refundable_amount || 0) > 0))
  const paymentLabel = (payment) => {
    const when = String(payment.paid_at || '').replace('T', ' ').slice(0, 10) || '—'
    const method = payment.pay_method_label || PAY_METHOD[payment.pay_method] || payment.pay_method || ''
    return `${when} ${method}收的 ${money(payment.amount)} · 最多可退 ${money(payment.refundable_amount)}`
  }
  const ordinaryRefundPaymentItems = computed(() => refundablePayments.value.map((payment) => ({ value: payment.id, label: paymentLabel(payment) })))
  // 只有一笔能退时不让人再选，直接写出来是哪一笔
  const ordinaryRefundOnlyPayment = computed(() => (refundablePayments.value.length === 1 ? paymentLabel(refundablePayments.value[0]) : ''))
  const ordinaryRefundPayment = computed(() => (ordinaryRefundDetail.value?.payments || []).find((payment) => payment.id === ordinaryRefundForm.payment_id) || null)
  const ordinaryRefundRemaining = computed(() => Number(ordinaryRefundPayment.value?.refundable_amount || 0))
  const selectOrdinaryRefundPayment = (paymentId) => {
    const payment = (ordinaryRefundDetail.value?.payments || []).find((item) => item.id === paymentId)
    ordinaryRefundForm.amount = payment ? Number(payment.refundable_amount) : null
    // 退回去的方式默认跟当初收的方式一样（微信收的就微信退）；押金抵扣这类系统方式不在手工下拉里，退回上次用的方式
    const manual = manualPayMethodItems().some((item) => item.value === payment?.pay_method)
    ordinaryRefundForm.pay_method = manual ? payment.pay_method : rememberedPayMethod()
    ordinaryRefundAmountError.value = ''
    ordinaryRefundForm.idempotency_key = newIdempotencyKey(`ordinary-refund-${ordinaryRefundTarget.value?.id || 'bill'}-${paymentId || 'payment'}`)
  }
  watch(() => ordinaryRefundForm.payment_id, (paymentId, previous) => {
    if (paymentId !== previous) selectOrdinaryRefundPayment(paymentId)
  })
  watch(() => ordinaryRefundForm.amount, () => { ordinaryRefundAmountError.value = '' }, { flush: 'sync' })

  const openOrdinaryRefund = async (row) => {
    if (!canOrdinaryRefund(row) || ordinaryRefundLoading.value || ordinaryRefunding.value) return
    ordinaryRefundTarget.value = { ...row }
    ordinaryRefundDetail.value = null
    ordinaryRefundForm.payment_id = null
    ordinaryRefundForm.amount = null
    ordinaryRefundForm.effect = 'restore_due'
    ordinaryRefundForm.pay_method = rememberedPayMethod()
    ordinaryRefundForm.remark = ''
    ordinaryRefundAmountError.value = ''
    clearRefundSnapshot()
    ordinaryRefundLoading.value = true
    ordinaryRefundVisible.value = true
    try {
      ordinaryRefundDetail.value = await getBill(row.id)
      const first = ordinaryRefundPaymentItems.value[0]
      if (first) {
        ordinaryRefundForm.payment_id = first.value
      }
      // 预填写完后再拍快照，即使没有可退流水也要清掉上一次弹窗的快照。
      await nextTick()
      snapshotRefund()
    } catch (error) {
      ordinaryRefundVisible.value = false
      if (!handledByRequestLayer(error)) notify.error(error?.message || '读取账单收款失败，请重试')
    } finally {
      ordinaryRefundLoading.value = false
    }
  }

  const showAmountError = (message) => {
    ordinaryRefundAmountError.value = message
    nextTick(() => {
      const root = ordinaryRefundAmountInput.value?.$el
      const input = root?.matches?.('input') ? root : root?.querySelector?.('input')
      input?.focus()
    })
  }

  const submitOrdinaryRefund = async () => {
    if (ordinaryRefunding.value || !isAdmin.value || !ordinaryRefundTarget.value || !ordinaryRefundPayment.value) return
    const amount = Number(ordinaryRefundForm.amount)
    if (!Number.isFinite(amount) || amount <= 0) return showAmountError('请输入退款金额')
    // 不靠输入框 max 夹值：想退 300 敲成 3000，失焦后悄悄变成全部可退，管理员照样点确认（C-08 同理）
    if (toCents(amount) > toCents(ordinaryRefundRemaining.value)) return showAmountError(`这笔收款最多还能退 ${money(ordinaryRefundRemaining.value)}`)
    const target = ordinaryRefundTarget.value
    const method = PAY_METHOD[ordinaryRefundForm.pay_method] || ordinaryRefundForm.pay_method
    // 钱往外走一律先复述「退给谁、退多少、怎么退」。确认框开着就算忙：连点两下不会叠出两个确认框
    ordinaryRefunding.value = true
    try {
      const sure = await confirmAction(
        `用${method}退给 ${target.tenant_name || '租客'}（${target.room_no || '—'}）${money(amount)}。${ordinaryRefundForm.effect === 'discount' ? '这笔钱以后不用再交。' : '退完这张账单恢复待收，租客还要补交。'}`,
        { title: '确认退款', confirmLabel: '确认退款', cancelLabel: '再看看', tone: 'danger' },
      )
      if (!sure) return
      await refundPayment(target.id, ordinaryRefundForm.payment_id, {
        amount,
        pay_method: ordinaryRefundForm.pay_method,
        effect: ordinaryRefundForm.effect,
        idempotency_key: ordinaryRefundForm.idempotency_key || newIdempotencyKey(`ordinary-refund-${target.id}-${ordinaryRefundForm.payment_id}`),
        remark: ordinaryRefundForm.remark || undefined,
      })
      notify.success(ordinaryRefundForm.effect === 'discount' ? `已退 ${money(amount)}，应收同步减少` : `已退 ${money(amount)}，账单恢复待收`)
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
    ordinaryRefundForm, ordinaryRefundEffectItems, canOrdinaryRefund, ordinaryRefundPaymentItems, ordinaryRefundOnlyPayment,
    ordinaryRefundPayment, ordinaryRefundRemaining, selectOrdinaryRefundPayment, ordinaryRefundAmountError, ordinaryRefundAmountInput,
    ordinaryRefundDirty, openOrdinaryRefund, submitOrdinaryRefund,
  }
}
