import { computed, nextTick, reactive, ref, watch } from 'vue'
import { updateBill } from '../api'
import { confirmAction, notify } from '../services/feedback'
import { money, toCents } from '../utils/format'
import { useFormSnapshot } from '../utils/formSnapshot'

/**
 * 账单「调整」：改应收金额、应缴日、备注。规则都在后端 refund_adjustment.edit_bill（D2 / D4 / ADR-0007），
 * 这里只做填写提示与确认：
 *
 * - 能不能改金额由后端给（列表行的 `amount_edit`：all 谁都能改 / admin 仅管理员 / none 不能改），
 *   前端只对上当前角色，不重推规则
 * - 押金退还单改低会生成「退租后追加扣款」，提交前先确认
 *
 * `isAdmin` 是 ref；`onDone` 在保存成功后调用（页面用它刷新列表）。
 */
export function useBillEdit({ isAdmin, onDone }) {
  const editVisible = ref(false)
  const editSaving = ref(false)
  const editTarget = ref(null)
  const editForm = reactive({ id: null, amount_due: 0, due_date: '', remark: '' })
  const editAmountError = ref('')
  const editAmountInput = ref(null)
  const { take: snapshotEdit, dirty: editDirty } = useFormSnapshot(editForm)
  watch(() => editForm.amount_due, () => { editAmountError.value = '' }, { flush: 'sync' })
  // 能不能打开「调整」：未作废的单都能改应缴日与备注（含已结清的单、房管员改押金单），与后端 edit_bill 一致。
  // 以前只对未结清的单放出入口，已结清单补不了一句备注（C-11）
  const canEdit = (row) => row.status !== 'voided'
  const canEditAmount = (row) => row?.amount_edit === 'all' || (row?.amount_edit === 'admin' && isAdmin.value)
  const editAmountLocked = computed(() => !canEditAmount(editTarget.value))
  const editIsRefund = computed(() => !!editTarget.value?.is_refund)
  const editReceived = computed(() => Number(editTarget.value?.amount_received || 0))
  // 说明跟着「金额能不能改」走：金额锁着时只说能改什么，不再写「可调整应收」又在下面说不能改
  const editDescription = computed(() => {
    if (editAmountLocked.value) return '这张单只能改应缴日和备注。'
    if (editIsRefund.value) return '可以改应退金额、应缴日和备注。'
    return editReceived.value > 0 ? '已经收了一部分：可以改应收（比如抹零）、应缴日和备注。' : '可以改应收金额、应缴日和备注。'
  })
  const openEdit = (row) => {
    if (editSaving.value) return
    editTarget.value = { ...row }
    Object.assign(editForm, { id: row.id, amount_due: row.amount_due, due_date: row.due_date, remark: row.remark })
    editAmountError.value = ''
    snapshotEdit()
    editVisible.value = true
  }
  const saveEdit = async () => {
    if (editSaving.value) return
    const target = editTarget.value
    const { id, ...payload } = editForm
    const amount = Number(payload.amount_due)
    // 押金退还单允许改成 0（= 全部扣下，差额走追加扣款）；其他账单须大于 0
    const belowFloor = editIsRefund.value ? amount < 0 : amount <= 0
    // 错误写在金额框下面、光标回到金额框，和收款弹窗一个做法
    const showAmountError = (message) => {
      editAmountError.value = message
      nextTick(() => {
        const root = editAmountInput.value?.$el
        const input = root?.matches?.('input') ? root : root?.querySelector?.('input')
        input?.focus()
      })
    }
    if (payload.amount_due === null || payload.amount_due === undefined || payload.amount_due === '' || !Number.isFinite(amount) || belowFloor) {
      return showAmountError(editIsRefund.value ? '请填写应退金额，不能为负（改成 0 即全部扣下）' : '请填写应收金额，需大于 0')
    }
    const received = editReceived.value
    if (received > 0 && toCents(amount) < toCents(received)) {
      return showAmountError(editIsRefund.value
        ? `应退金额不能低于已退金额 ${money(received)}`
        : `新应收不能低于已收金额 ${money(received)}；等于已收即结清（抹零）`)
    }
    const original = Number(target?.amount_due)
    if (editIsRefund.value && toCents(amount) < toCents(original)) {
      const diff = (toCents(original) - toCents(amount)) / 100
      const confirmed = await confirmAction(
        `应退从 ${money(original)} 改为 ${money(amount)}，差额 ${money(diff)} 将生成一张「退租后追加扣款」从押金中扣除，并计入收入。确定吗？`,
        { title: '改低押金退还', confirmLabel: '确认改低', cancelLabel: '再看看', tone: 'danger' },
      )
      if (!confirmed) return
    }
    editSaving.value = true
    try {
      const data = await updateBill(id, payload)
      const deduction = data?.deduction_bill
      // 调高押金退还单时后端按后进先出撤销此前的追加扣款（必要时按差额重开一张），返回撤销的单号
      const undone = Array.isArray(data?.undone_bills) ? data.undone_bills.filter(Boolean) : []
      if (deduction || undone.length) {
        const parts = []
        if (undone.length) parts.push(`已撤销追加扣款 ${undone.join('、')}（冲回收入与押金抵扣）`)
        if (deduction) parts.push(`已生成退租后追加扣款 ${deduction.bill_no || ''}（${money(deduction.amount)}），计入收入`)
        notify.success(`已调整，${parts.join('；')}`)
      } else if (!editIsRefund.value && received > 0 && toCents(amount) === toCents(received)) {
        notify.success('已调整，账单按已收金额结清')
      } else {
        notify.success('已调整')
      }
      editVisible.value = false
      onDone()
    } finally { editSaving.value = false }
  }

  return {
    editVisible, editSaving, editTarget, editForm, canEdit, canEditAmount, editAmountLocked,
    editIsRefund, editReceived, editDescription, editAmountError, editAmountInput, editDirty, openEdit, saveEdit,
  }
}
