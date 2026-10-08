// 入住人数（大人 / 小孩）：水费按「大人数 × 大人单价 + 小孩数 × 小孩单价」每月计。
// 上下限的唯一所有者是后端 domain/limits.py，经 GET /config 的 `_limits` 下发（meta store 的
// limits），这里不抄字面量。小孩由录入人判断，系统不按年龄自动算。
import { useMetaStore } from '../stores/meta'

// 配置还没取回（或没有 Pinia 的单元测试）时的回落值，与后端默认一致；取回后以后端为准
const FALLBACK = { adultsMin: 1, adultsMax: 20, childrenMin: 0, childrenMax: 20 }

/** 当前的人数上下限 { adultsMin, adultsMax, childrenMin, childrenMax }（组件里包一层 computed 用） */
export const headcountLimits = () => {
  let limits = {}
  try {
    limits = useMetaStore().limits || {}
  } catch {
    // 没有激活的 Pinia：只用回落值
  }
  const pick = (key) => (Number.isInteger(limits[key]) ? limits[key] : FALLBACK[key])
  return {
    adultsMin: pick('adultsMin'),
    adultsMax: pick('adultsMax'),
    childrenMin: pick('childrenMin'),
    childrenMax: pick('childrenMax'),
  }
}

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
  const { adultsMin, adultsMax, childrenMin, childrenMax } = headcountLimits()
  if (isBlank(adults) || !inRange(adults, adultsMin, adultsMax)) return `${prefix}大人数需为 ${adultsMin}-${adultsMax} 的整数`
  if (!isBlank(children) && !inRange(children, childrenMin, childrenMax)) return `${prefix}小孩数需为 ${childrenMin}-${childrenMax} 的整数`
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
