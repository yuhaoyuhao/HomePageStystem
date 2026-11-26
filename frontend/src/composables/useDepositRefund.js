import { computed, nextTick, reactive, ref, watch } from 'vue'
import { refundBill } from '../api'
import { confirmAction, notify } from '../services/feedback'
import { PAY_METHOD, money, toCents } from '../utils/format'
import { rememberedPayMethod } from '../utils/collect'
import { newIdempotencyKey } from '../utils/idempotency'
import { useFormSnapshot } from '../utils/formSnapshot'

/**
 * 登记押金退还（仅管理员，ADR-0007）：在押金退还单上记一笔退给租客的钱。
 *
 * `isAdmin` 是 ref；`onDone` 在登记成功后调用（页面用它刷新列表）；
 * `onRefunded({ billId, paymentId })` 登记成功后调用，页面用它给租客出一张退款收据——
 * 退押金正是租客最需要凭证的时候。
 */
export function useDepositRefund({ isAdmin, onDone, onRefunded }) {
  const refundVisible = ref(false)
  const refunding = ref(false)
  const refundTarget = ref(null)
  const refundForm = reactive({ amount: null, pay_method: 'cash' })
  const refundAmountError = ref('')
  const refundAmountInput = ref(null)
  const { take: snapshotRefund, dirty: refundDirty } = useFormSnapshot(() => ({ amount: refundForm.amount, pay_method: refundForm.pay_method }))
  watch(() => refundForm.amount, () => { refundAmountError.value = '' }, { flush: 'sync' })
  // 已退超过待退（不该出现，出现说明账有问题）时不再返回负数，避免把负值当退款上限
  const refundRemaining = computed(() =>
    refundTarget.value ? Math.max(0, +(refundTarget.value.amount_due - refundTarget.value.amount_received).toFixed(2)) : 0
  )
  const openRefund = (row) => {
    if (!isAdmin.value || refunding.value || !row.is_refund) return
    refundTarget.value = { ...row }
    refundForm.amount = Math.max(0, +(row.amount_due - row.amount_received).toFixed(2))
    // 和收款一样记住上次用的方式：老用户每次都用同一种
    refundForm.pay_method = rememberedPayMethod()
    refundAmountError.value = ''
    // 与收款抽屉同防：幂等键在弹窗打开时生成，重复提交只入一笔。
    // 生成器带兜底，纯 HTTP 部署下 crypto.randomUUID 不存在也不会抛——
    // 抛在这里会让 refundVisible 永远置不上，退款弹窗打不开。
    refundForm.idempotency_key = newIdempotencyKey(`refund-${row.id}`)
    snapshotRefund()
    refundVisible.value = true
  }
  const showAmountError = (message) => {
    refundAmountError.value = message
    nextTick(() => {
      const root = refundAmountInput.value?.$el
      const input = root?.matches?.('input') ? root : root?.querySelector?.('input')
      input?.focus()
    })
  }
  const submitRefund = async () => {
    if (refunding.value || !isAdmin.value || !refundTarget.value?.is_refund) return
    if (!refundForm.amount || refundForm.amount <= 0) return showAmountError('请输入退款金额')
    if (toCents(refundForm.amount) > toCents(refundRemaining.value)) return showAmountError(`退款金额不能超过待退 ${money(refundRemaining.value)}`)
    const target = refundTarget.value
    const amount = Number(refundForm.amount)
    // 钱往外走一律先复述「退给谁、退多少、怎么退」。确认框开着就算忙：连点两下不会叠出两个确认框
    refunding.value = true
    try {
      const sure = await confirmAction(
        `用${PAY_METHOD[refundForm.pay_method] || refundForm.pay_method}退给 ${target.tenant_name || '租客'}（${target.room_no || '—'}）押金 ${money(amount)}。请确认钱已经实际退出去了。`,
        { title: '确认已退押金', confirmLabel: '确认已退', cancelLabel: '再看看', tone: 'danger' },
      )
      if (!sure) return
      const data = await refundBill(target.id, { ...refundForm })
      notify.success(`已登记退给 ${target.tenant_name || '租客'} ${money(amount)}`)
      refundVisible.value = false
      onDone()
      const paymentId = data?.payment?.id
      if (paymentId && !data?.duplicated && onRefunded) onRefunded({ billId: target.id, paymentId })
    } finally {
      refunding.value = false
    }
  }

  return {
    refundVisible, refunding, refundTarget, refundForm, refundRemaining, refundAmountError, refundAmountInput, refundDirty,
    openRefund, submitRefund,
  }
}
