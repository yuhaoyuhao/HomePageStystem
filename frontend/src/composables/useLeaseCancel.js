import { ref } from 'vue'
import { cancelLease } from '../api'
import { confirmAction, notify } from '../services/feedback'

/**
 * 取消待生效合同（误签、选错房）。
 *
 * 待生效合同还没开始履行，不能走退租结算（后端会 400）；后端 `POST /leases/{id}/cancel`
 * 负责作废未收的押金单、把已收押金转成全额押金退还单、终止合同并释放房间。
 * 合同列表与合同详情共用这一份确认文案和防重逻辑。
 */
export function useLeaseCancel() {
  const cancelling = ref(false)

  /** 返回 true 表示已取消成功，调用方据此刷新；用户放弃或请求失败返回 false。 */
  const cancelPendingLease = async (lease) => {
    if (cancelling.value || !lease?.id || lease.status !== 'pending') return false
    const accepted = await confirmAction(
      `确定取消合同 ${lease.lease_no || ''} 吗？取消后合同终止并释放房间；未收款的押金单会作废，已收的押金会生成押金退还单，需另行登记退款。此操作不可撤销。`,
      { title: '取消合同', confirmLabel: '确认取消合同', cancelLabel: '再想想', tone: 'danger' },
    )
    if (!accepted) return false
    cancelling.value = true
    try {
      await cancelLease(lease.id)
      notify.success('合同已取消，房间已释放')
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
