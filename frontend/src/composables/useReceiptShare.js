import { reactive, ref } from 'vue'
import { createReceipt, listReceiptStatus, reissueReceipt, revokeReceipt } from '../api'
import { handledByRequestLayer } from '../api/request'
import { confirmAction, notify } from '../services/feedback'

/**
 * 账单页的电子收据：已有收款的账单生成免登录分享链接，管理员可撤销或重新签发。
 *
 * 签发 / 撤销 / 重签的规则在后端 receipt_service；这里只管页面状态（哪一行在请求、当前码是什么）。
 * `isAdmin` 是 ref；`pageActive` 是页面还在不在的 ref，离开页面后到达的响应不再弹窗。
 */
export function useReceiptShare({ isAdmin, pageActive }) {
  const receiptVisible = ref(false)
  const receiptCode = ref('')
  const receiptCodes = reactive(new Map())
  const receiptLoading = reactive(new Set())
  const receiptAdminLoading = reactive(new Set())
  const receiptCodeFor = (id) => receiptCodes.get(id) || ''
  const receiptAdminBusy = (id) => receiptAdminLoading.has(id)
  const canShare = (row) => row.status !== 'voided' && (row.amount_received > 0 || ['paid', 'partial'].includes(row.status))
  const receiptBusy = (id) => receiptLoading.has(id)

  const shareReceipt = async (row) => {
    if (!canShare(row) || !pageActive.value || receiptLoading.has(row.id)) return
    receiptLoading.add(row.id)
    try {
      // 先查询已签发状态，刷新页面后可以继续管理旧码；只有用户明确点击分享且没有当前码时才签发。
      let active = []
      try { active = await listReceiptStatus(row.id) } catch { active = [] }
      const current = Array.isArray(active) ? active.find((item) => item.active && item.payment_id == null) : null
      const r = current || await createReceipt(row.id)
      if (!pageActive.value) return
      receiptCode.value = r.code
      receiptCodes.set(row.id, r.code)
      receiptVisible.value = true
    } catch (error) {
      if (pageActive.value && !handledByRequestLayer(error)) notify.error(error?.message || '收据生成失败，请重试')
    } finally {
      receiptLoading.delete(row.id)
    }
  }

  const revokeSharedReceipt = async (row) => {
    if (!isAdmin.value || !row?.id || receiptAdminLoading.has(row.id)) return
    const code = receiptCodeFor(row.id)
    if (!code) return notify.warning('请先生成收据链接')
    const confirmed = await confirmAction(`撤销 ${row.bill_no || '这张账单'} 的收据链接？旧链接撤销后立即失效。`, {
      title: '撤销收据', confirmLabel: '确认撤销', cancelLabel: '取消', tone: 'danger',
    })
    if (!confirmed) return
    receiptAdminLoading.add(row.id)
    try {
      await revokeReceipt(code, { reason: '管理员撤销分享链接' })
      receiptCodes.delete(row.id)
      if (receiptCode.value === code) {
        receiptCode.value = ''
        receiptVisible.value = false
      }
      notify.success('收据链接已撤销')
    } catch (error) {
      if (!handledByRequestLayer(error)) notify.error(error?.message || '收据撤销失败，请重试')
    } finally {
      receiptAdminLoading.delete(row.id)
    }
  }

  const reissueSharedReceipt = async (row) => {
    if (!isAdmin.value || !row?.id || receiptAdminLoading.has(row.id)) return
    if (!receiptCodeFor(row.id)) return notify.warning('请先生成收据链接')
    receiptAdminLoading.add(row.id)
    try {
      const result = await reissueReceipt(row.id, { code: receiptCodeFor(row.id), reason: '管理员重新签发收据' })
      receiptCodes.set(row.id, result.code)
      receiptCode.value = result.code
      receiptVisible.value = true
      notify.success('收据已重新签发，旧链接已失效')
    } catch (error) {
      if (!handledByRequestLayer(error)) notify.error(error?.message || '收据重签失败，请重试')
    } finally {
      receiptAdminLoading.delete(row.id)
    }
  }

  /** 页面卸载时调：收起弹窗并清掉各行的请求状态与已记下的码。 */
  const disposeReceipts = () => {
    receiptVisible.value = false
    receiptLoading.clear()
    receiptAdminLoading.clear()
    receiptCodes.clear()
  }

  return {
    receiptVisible, receiptCode, receiptCodes, receiptLoading, receiptAdminLoading,
    receiptCodeFor, receiptAdminBusy, canShare, receiptBusy,
    shareReceipt, revokeSharedReceipt, reissueSharedReceipt, disposeReceipts,
  }
}
