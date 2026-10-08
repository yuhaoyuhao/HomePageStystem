/**
 * 抄表页的纯规则：分段区间与水费格的状态判定。
 *
 * 从 MeterSheet.vue 搬出（D-24）：那个页面 800 多行，这些函数不碰页面状态，
 * 放在 setup 里没法单测。页面只保留与渲染、提交相关的部分。
 */
import { addDays, money } from './format'
import { headcountWaterAmount } from './meterMoney'
import { childrenOrZero, headcountError } from './headcount'

// ---------- 分段（月中换租时同一房间同月有两行） ----------
// 后端只给 segment_start；本段止日 = 同房间下一段起始日的前一天。
export const monthDay = (iso) => {
  const [, month, day] = String(iso || '').split('-')
  return month && day ? `${Number(month)}/${Number(day)}` : ''
}
export const segmentRange = (rows, row) => {
  const startsMidMonth = !!row.segment_start && !String(row.segment_start).endsWith('-01')
  const nextStart = rows
    .filter((other) => other.room_id === row.room_id && other !== row && String(other.segment_start || '') > String(row.segment_start || ''))
    .map((other) => other.segment_start)
    .sort()[0]
  return { start: startsMidMonth ? monthDay(row.segment_start) : '', end: nextStart ? monthDay(addDays(nextStart, -1)) : '' }
}
export const segmentLabel = (rows, row) => {
  const { start, end } = segmentRange(rows, row)
  if (start && end) return `${start}–${end}`
  if (start) return `${start} 起`
  if (end) return `至 ${end}`
  return ''
}
export const segmentHint = (rows, row) => {
  const { start, end } = segmentRange(rows, row)
  if (start) return `本月 ${start} 起由该租客使用，上次读数为上一段的终读`
  if (end) return `该租客本月只到 ${end}，之后为下一段`
  return undefined
}

// ---------- 水费（按大人、小孩数每月计） ----------
// 每格二选一：按人数（金额 = 大人数 × 大人单价 + 小孩数 × 小孩单价）或按金额直接填（不满一个月等）。
// 无记录的格按合同大人/小孩数预填，预填值视为「待保存」，随「保存本页」一起提交。
export const isBlankValue = (value) => value === null || value === undefined || value === '' || !Number.isFinite(Number(value))
export const waterHasRecord = (cell) => cell.charge_id !== null && cell.charge_id !== undefined
// 旧账期按水表计过的段：后端带 legacy_reading_id / legacy_amount，只读展示，不预填也不新录
export const waterIsLegacy = (cell) => !waterHasRecord(cell) && cell.legacy_reading_id !== null && cell.legacy_reading_id !== undefined
const sameNumber = (a, b) => !isBlankValue(a) && !isBlankValue(b) && Number(a) === Number(b)

/** 把后端的水费格整理成可编辑状态（就地写 edit* 字段与「取消改动」的基线） */
export const bindWater = (cell) => {
  const hasRecord = waterHasRecord(cell)
  // 本段不满一个月（月中换租等）：默认按金额、留空，让录入人按实际天数填；按整月人数预填会让同一间房本月收两整月（C-10）
  const partial = !hasRecord && !!cell.partial_month
  cell.editMode = (hasRecord && cell.mode === 'amount') || partial ? 'amount' : 'persons'
  // 后端金额是字符串（"8.00"），输入框需要数字
  const toNumber = (value) => (isBlankValue(value) ? null : Number(value))
  const prefill = !hasRecord && !partial && !cell.locked && !waterIsLegacy(cell)
  cell.editAdults = toNumber(hasRecord ? cell.adults : (prefill ? cell.default_adults : null))
  // 小孩缺省按 0：没有小孩的房间不需要操作
  cell.editChildren = childrenOrZero(toNumber(hasRecord ? cell.children : (prefill ? cell.default_children : null)))
  cell.editAmount = hasRecord && cell.mode === 'amount' ? toNumber(cell.amount) : null
  // 「取消改动」恢复到这里：有记录 = 记录值；无记录 = 预填值
  cell.__baseline = { mode: cell.editMode, adults: cell.editAdults, children: cell.editChildren, amount: cell.editAmount }
  cell.error = null
}

/** 水费格的状态：legacy / locked / saved（与记录一致）/ prefill（预填待保存）/ dirty（用户改动）/ empty（无记录且留空） */
export const waterState = (cell) => {
  if (waterIsLegacy(cell)) return 'legacy'
  if (cell.locked) return 'locked'
  const amountMode = cell.editMode === 'amount'
  if (!waterHasRecord(cell)) {
    if (isBlankValue(amountMode ? cell.editAmount : cell.editAdults)) return 'empty'
    const base = cell.__baseline || {}
    const matchesPrefill = !amountMode && base.mode === 'persons' &&
      sameNumber(cell.editAdults, base.adults) && childrenOrZero(cell.editChildren) === childrenOrZero(base.children)
    return matchesPrefill ? 'prefill' : 'dirty'
  }
  const recordMode = cell.mode === 'amount' ? 'amount' : 'persons'
  if (cell.editMode !== recordMode) return 'dirty'
  if (amountMode) return sameNumber(cell.editAmount, cell.amount) ? 'saved' : 'dirty'
  return sameNumber(cell.editAdults, cell.adults) && childrenOrZero(cell.editChildren) === childrenOrZero(cell.children) ? 'saved' : 'dirty'
}

// 已有记录按快照单价算，新录按当前配置单价
const waterPrices = (cell) => ({
  adult: cell.adult_price ?? cell.default_adult_price ?? null,
  child: cell.child_price ?? cell.default_child_price ?? null,
})
export const waterPriceText = (cell) => {
  if (waterIsLegacy(cell)) return '按水表'
  if (cell.editMode === 'amount') return '按金额'
  const { adult, child } = waterPrices(cell)
  return `${adult === null ? '—' : money(adult)} / ${child === null ? '—' : money(child)}`
}
/** 金额预览：按人数用定点计算；未改动的已有记录直接显示后端金额 */
export const waterPreview = (cell) => {
  const state = waterState(cell)
  if (state === 'legacy') return cell.legacy_amount ?? null
  if ((state === 'saved' || state === 'locked') && waterHasRecord(cell)) return cell.amount
  if (cell.editMode === 'amount') return isBlankValue(cell.editAmount) ? null : cell.editAmount
  const { adult, child } = waterPrices(cell)
  return headcountWaterAmount(cell.editAdults, cell.editChildren, adult, child)
}

/** 提交前校验一格水费，返回 { item } 或 { error }。moneyMax 取自 GET /config 的 `_limits` */
export const waterItem = (row, moneyMax) => {
  const cell = row.water
  if (cell.editMode === 'amount') {
    const amount = cell.editAmount
    const max = Number(moneyMax ?? 99999999.99)
    if (isBlankValue(amount)) return { error: '请填写水费金额；不录请点删除或改回按人数' }
    if (Number(amount) < 0 || Number(amount) > max) return { error: `水费金额需在 0 到 ${max} 元之间` }
    if (!/^\d+(\.\d{1,2})?$/.test(String(Number(amount)))) return { error: '水费金额最多两位小数' }
    return { item: { lease_id: row.lease_id, amount: Number(amount) } }
  }
  const invalid = headcountError(cell.editAdults, cell.editChildren)
  if (invalid) return { error: invalid }
  return { item: { lease_id: row.lease_id, adults: Number(cell.editAdults), children: childrenOrZero(cell.editChildren) } }
}
