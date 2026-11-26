import { reactive, ref } from 'vue'
import { createReceipt, listReceiptStatus, reissueReceipt, revokeReceipt } from '../api'
import { handledByRequestLayer } from '../api/request'
import { confirmAction, notify } from '../services/feedback'

const STALE_HINT = '这张收据是之前签发的，后来金额又有变化。要按最新金额出收据，请让管理员重新签发。'
const STALE_HINT_ADMIN = '这张收据出得早，后来金额又有变化（比如当时只收了一部分）。要发最新的，点「重新出一张」——旧链接会跟着作废，租客手里那条就打不开了。'

/**
 * 账单页的电子收据：已有收款的账单生成免登录分享链接，管理员可撤销或重新签发。
 *
 * 签发 / 撤销 / 重签的规则在后端 receipt_service；这里只管页面状态（哪一行在请求、当前码是什么）。
 * - 整单收据签发后金额又变了（后端给 `stale`）：照给现有链接并写明已过时；管理员要换新的自己点「重新出一张」——
 *   重签会作废发出去的旧链接、不能恢复，点一下「收据」（看着像查看）不能悄悄替人做掉
 * - 被撤销过的整单收据：管理员直接重签，房管员说清楚找谁——不再让人点出一个「请由管理员重新签发」的 409
 * - 撤销 / 重签只在分享弹窗里、只给管理员（不再挂在每一行上，刷新后也不会消失）
 *
 * `isAdmin` 是 ref；`pageActive` 是页面还在不在的 ref，离开页面后到达的响应不再弹窗。
 */
export function useReceiptShare({ isAdmin, pageActive }) {
  const receiptVisible = ref(false)
  const receiptCode = ref('')
  const receiptHint = ref('')
  const receiptRow = ref(null)
  const receiptManaging = ref(false)
  const receiptCodes = reactive(new Map())
  const receiptLoading = reactive(new Set())
  const receiptCodeFor = (id) => receiptCodes.get(id) || ''
  const canShare = (row) => row.status !== 'voided' && (row.amount_received > 0 || ['paid', 'partial'].includes(row.status))
  const receiptBusy = (id) => receiptLoading.has(id)

  const showReceipt = (row, code, hint = '') => {
    receiptRow.value = row ? { id: row.id, bill_no: row.bill_no } : null
    receiptCode.value = code
    receiptHint.value = hint
    if (row) receiptCodes.set(row.id, code)
    receiptVisible.value = true
  }

  const shareReceipt = async (row) => {
    if (!canShare(row) || !pageActive.value || receiptLoading.has(row.id)) return
    receiptLoading.add(row.id)
    try {
      // 先查已签发的：刷新页面后照样能管理旧码；没有当前码时才签发。
      let statuses = []
      try { statuses = await listReceiptStatus(row.id) } catch { statuses = [] }
      const whole = (Array.isArray(statuses) ? statuses : []).filter((item) => item.payment_id == null)
      const current = whole.find((item) => item.active)
      let code = current?.code
      let hint = ''
      if (current?.stale) {
        hint = isAdmin.value ? STALE_HINT_ADMIN : STALE_HINT
      } else if (!current && whole.length) {
        // 只有被撤销过的整单收据：签发会被拒，管理员直接重签，房管员说清楚找谁
        if (!isAdmin.value) {
          notify.warning('这张账单的收据被管理员撤销了，请联系管理员重新签发')
          return
        }
        code = (await reissueReceipt(row.id, { reason: '管理员重新签发收据' })).code
      } else if (!current) {
        code = (await createReceipt(row.id)).code
      }
      if (!pageActive.value) return
      showReceipt(row, code, hint)
    } catch (error) {
      if (pageActive.value && !handledByRequestLayer(error)) notify.error(error?.message || '收据生成失败，请重试')
    } finally {
      receiptLoading.delete(row.id)
    }
  }

  /** 给某一笔收 / 退款出收据并弹出分享窗（登记押金退还之后用） */
  const sharePaymentReceipt = async ({ billId, paymentId, billNo }) => {
    if (!pageActive.value) return
    try {
      const { code } = await createReceipt(billId, paymentId)
      if (pageActive.value) showReceipt({ id: billId, bill_no: billNo }, code)
    } catch (error) {
      if (pageActive.value && !handledByRequestLayer(error)) notify.warning('已登记，但收据没生成出来，可在这张单上点「收据」再试')
    }
  }

  const revokeCurrentReceipt = async () => {
    const row = receiptRow.value
    const code = receiptCode.value
    if (!isAdmin.value || !row || !code || receiptManaging.value) return
    const confirmed = await confirmAction(`作废 ${row.bill_no || '这张账单'} 的收据链接后，发出去的链接立刻打不开，不能恢复（可以再出一张新的）。`, {
      title: '作废收据链接', confirmLabel: '作废链接', cancelLabel: '不作废了', tone: 'danger',
    })
    if (!confirmed) return
    receiptManaging.value = true
    try {
      await revokeReceipt(code, { reason: '管理员撤销分享链接' })
      receiptCodes.delete(row.id)
      receiptCode.value = ''
      receiptVisible.value = false
      notify.success('收据链接已作废')
    } catch (error) {
      if (!handledByRequestLayer(error)) notify.error(error?.message || '收据撤销失败，请重试')
    } finally {
      receiptManaging.value = false
    }
  }

  const reissueCurrentReceipt = async () => {
    const row = receiptRow.value
    const code = receiptCode.value
    if (!isAdmin.value || !row || !code || receiptManaging.value) return
    receiptManaging.value = true
    try {
      const result = await reissueReceipt(row.id, { code, reason: '管理员重新签发收据' })
      showReceipt(row, result.code)
      notify.success('已出了一张新收据，旧链接已作废')
    } catch (error) {
      if (!handledByRequestLayer(error)) notify.error(error?.message || '收据重签失败，请重试')
    } finally {
      receiptManaging.value = false
    }
  }

  /** 页面卸载时调：收起弹窗并清掉各行的请求状态与已记下的码。 */
  const disposeReceipts = () => {
    receiptVisible.value = false
    receiptLoading.clear()
    receiptCodes.clear()
  }

  return {
    receiptVisible, receiptCode, receiptHint, receiptRow, receiptManaging, receiptCodes, receiptLoading,
    receiptCodeFor, canShare, receiptBusy,
    shareReceipt, sharePaymentReceipt, revokeCurrentReceipt, reissueCurrentReceipt, disposeReceipts,
  }
}
