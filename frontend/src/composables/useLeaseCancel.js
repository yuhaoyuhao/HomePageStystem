import { ref } from 'vue'
import { cancelLease } from '../api'
import { confirmAction, notify } from '../services/feedback'
import { useUserStore } from '../stores/user'

/**
 * 取消待生效合同（误签、选错房）。
 *
 * 待生效合同还没开始履行，不能走退租结算（后端会 400）；后端 `POST /leases/{id}/cancel`
 * 负责作废未收的押金单、把已收押金转成全额押金退还单、终止合同并释放房间。
 * 合同列表与合同详情共用这一份确认文案和防重逻辑。
 */
export function useLeaseCancel() {
  const cancelling = ref(false)
  const userStore = useUserStore()

  /** 返回 true 表示已取消成功，调用方据此刷新；用户放弃或请求失败返回 false。 */
  const cancelPendingLease = async (lease) => {
    if (cancelling.value || !lease?.id || !lease.can_cancel) return false
    // 退款登记只有管理员能做（ADR-0007）：房管员看到的是该找谁，而不是去做一件他做不了的事
    const refundStep = userStore.isAdmin ? '退钱给租客后，到账单里登记一下' : '退钱给租客后，请管理员登记'
    const accepted = await confirmAction(
      `取消合同 ${lease.lease_no || ''}${lease.tenant_name ? `（${lease.tenant_name}）` : ''}：合同作废、房间空出来，没收的押金单一并作废；已经收了的押金会开一张退还单，${refundStep}。取消后不能恢复。`,
      { title: '取消合同', confirmLabel: '取消合同', cancelLabel: '不取消了', tone: 'danger' },
    )
    if (!accepted) return false
    cancelling.value = true
    try {
      await cancelLease(lease.id)
      notify.success(`合同 ${lease.lease_no || ''} 已取消，房间空出来了`)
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
