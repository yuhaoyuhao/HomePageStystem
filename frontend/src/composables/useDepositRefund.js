import { computed, reactive, ref } from 'vue'
import { refundBill } from '../api'
import { notify } from '../services/feedback'
import { money, toCents } from '../utils/format'
import { newIdempotencyKey } from '../utils/idempotency'

/**
 * 登记押金退还（仅管理员，ADR-0007）：在押金退还单上记一笔退给租客的钱。
 *
 * `isAdmin` 是 ref；`onDone` 在登记成功后调用（页面用它刷新列表）。
 */
export function useDepositRefund({ isAdmin, onDone }) {
  const refundVisible = ref(false)
  const refunding = ref(false)
  const refundTarget = ref(null)
  const refundForm = reactive({ amount: null, pay_method: 'cash' })
  // 已退超过待退（不该出现，出现说明账有问题）时不再返回负数，避免把负值当退款上限
  const refundRemaining = computed(() =>
    refundTarget.value ? Math.max(0, +(refundTarget.value.amount_due - refundTarget.value.amount_received).toFixed(2)) : 0
  )
  const openRefund = (row) => {
    if (!isAdmin.value || refunding.value || !row.is_refund) return
    refundTarget.value = { ...row }
    refundForm.amount = Math.max(0, +(row.amount_due - row.amount_received).toFixed(2))
    refundForm.pay_method = 'cash'
    // 与收款抽屉同防：幂等键在弹窗打开时生成，重复提交只入一笔。
    // 生成器带兜底，纯 HTTP 部署下 crypto.randomUUID 不存在也不会抛——
    // 抛在这里会让 refundVisible 永远置不上，退款弹窗打不开。
    refundForm.idempotency_key = newIdempotencyKey(`refund-${row.id}`)
    refundVisible.value = true
  }
  const submitRefund = async () => {
    if (refunding.value || !isAdmin.value || !refundTarget.value?.is_refund) return
    if (!refundForm.amount || refundForm.amount <= 0) return notify.warning('请输入退款金额')
    if (toCents(refundForm.amount) > toCents(refundRemaining.value)) return notify.warning(`退款金额不能超过待退 ${money(refundRemaining.value)}`)
    refunding.value = true
    try {
      await refundBill(refundTarget.value.id, { ...refundForm })
      notify.success('已登记退款')
      refundVisible.value = false
      onDone()
    } finally {
      refunding.value = false
    }
  }

  return { refundVisible, refunding, refundTarget, refundForm, refundRemaining, openRefund, submitRefund }
}
