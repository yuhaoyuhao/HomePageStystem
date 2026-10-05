// 入住人数（大人 / 小孩）：水费按「大人数 × 大人单价 + 小孩数 × 小孩单价」每月计。
// 范围与后端 LeaseCreateIn / RenewIn / PATCH /leases / CheckoutIn / 水费批量录入一致：
// 大人 1-20、小孩 0-20。小孩由录入人判断，系统不按年龄自动算。

export const ADULTS_MIN = 1
export const ADULTS_MAX = 20
export const CHILDREN_MIN = 0
export const CHILDREN_MAX = 20

const isBlank = (value) => value === null || value === undefined || value === ''
const inRange = (value, min, max) => {
  const n = Number(value)
  return Number.isInteger(n) && n >= min && n <= max
}

/**
 * 校验大人、小孩数，返回中文错误或 null。
 * 小孩留空按 0 处理（没有小孩的房间不需要用户操作）。
 */
export const headcountError = (adults, children, prefix = '') => {
  if (isBlank(adults) || !inRange(adults, ADULTS_MIN, ADULTS_MAX)) return `${prefix}大人数需为 ${ADULTS_MIN}-${ADULTS_MAX} 的整数`
  if (!isBlank(children) && !inRange(children, CHILDREN_MIN, CHILDREN_MAX)) return `${prefix}小孩数需为 ${CHILDREN_MIN}-${CHILDREN_MAX} 的整数`
  return null
}

/** 小孩数规范化：留空按 0 */
export const childrenOrZero = (children) => (isBlank(children) ? 0 : Number(children))

/** 展示文字：「大人 2 · 小孩 1」；小孩为 0 时只写大人，避免一串「小孩 0」 */
export const headcountText = (adults, children) => {
  if (isBlank(adults)) return '—'
  const kids = childrenOrZero(children)
  return kids ? `大人 ${adults} · 小孩 ${kids}` : `大人 ${adults}`
}
