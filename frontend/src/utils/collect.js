import { manualPayMethodItems } from './format'

/**
 * 收款的两条交互约定，收款弹窗与按房间收租共用。
 *
 * 1. 记住上次的收款方式：老人用户每次都用同一种（现金或微信），不必每次重选。
 *    只记在本机浏览器，取不到（隐私模式、存储被禁）时退回现金。
 * 2. 收齐前提醒先抄表：承载单收齐后本月读数与水费锁定（后端 utility_billing），
 *    账单详情的 utility_missing 列出还没录的项。
 */
const PAY_METHOD_KEY = 'pay-method'

export const rememberedPayMethod = () => {
  let saved = null
  try { saved = localStorage.getItem(PAY_METHOD_KEY) } catch {}
  return manualPayMethodItems().some((item) => item.value === saved) ? saved : 'cash'
}

export const rememberPayMethod = (code) => {
  try { localStorage.setItem(PAY_METHOD_KEY, code) } catch {}
}

const UTILITY_ITEM = { electric: '电表读数', water: '水费' }

/** ['electric', 'water'] → 「电表读数和水费」 */
export const missingUtilityText = (missing) => (missing || []).map((key) => UTILITY_ITEM[key] || key).join('和')

/** 收齐前的白话提醒；没有缺项时返回空串 */
export const settleWarning = (missing, period) => {
  if (!missing?.length) return ''
  return `${period || '这个月'}的${missingUtilityText(missing)}还没录。这次收齐以后，这个月就不能再录了。`
}

/** 本次金额会不会把账单收齐（按分比较） */
export const settlesBill = (amount, remaining) => Number(remaining) > 0 && Math.round(Number(amount || 0) * 100) >= Math.round(Number(remaining) * 100)
