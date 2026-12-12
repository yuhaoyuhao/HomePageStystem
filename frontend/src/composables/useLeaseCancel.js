import { ref } from 'vue'
import { money } from '../utils/format'
import { cancelLease } from '../api'
import { confirmAction, notify } from '../services/feedback'

/**
 * 取消待生效合同（误签、选错房）。
 *
 * 待生效合同还没开始履行，不能走退租结算（后端会 400）；后端 `POST /leases/{id}/cancel`
 * 负责作废未收账单、退还预收款、终止合同并重新计算房态。
 * 合同列表与合同详情共用这一份确认文案和防重逻辑。
 */
export function useLeaseCancel() {
  const cancelling = ref(false)

  /** 返回 true 表示已取消成功，调用方据此刷新；用户放弃或请求失败返回 false。 */
  const cancelPendingLease = async (lease) => {
    if (cancelling.value || !lease?.id || lease.status !== 'pending') return false
    cancelling.value = true
    try {
      const accepted = await confirmAction(
        `确定取消合同 ${lease.lease_no || ''} 吗？取消后未收账单会作废，已收押金和预收租金等会生成退还单，需另行登记退款。此操作不可撤销。`,
        { title: '取消合同', confirmLabel: '确认取消合同', cancelLabel: '再想想', tone: 'danger' },
      )
      if (!accepted) return false
      const result = await cancelLease(lease.id)
      const notes = ['合同已取消']
      if (result.room_status === 'vacant') notes.push('房间已释放')
      if (result.room_status === 'booked') notes.push('房间仍有预订')
      if (result.room_status === 'rented') notes.push('房间仍有在租合同')
      if (result.refund > 0) {
        notes.push(`应退 ${money(result.refund)}`)
        if (result.overpaid > 0) notes.push(`其中预收款 ${money(result.overpaid)}`)
        notes.push('请在退还单登记退款')
      }
      notify.success(notes.join('，'))
      return true
    } catch {
      // 请求层已提示后端原因（例如合同已生效），这里不重复提示
      return false
    } finally {
      cancelling.value = false
    }
  }

  return { cancelling, cancelPendingLease }
}
