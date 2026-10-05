// 抄表金额的定点十进制计算。
// 后端读数和单价均为 DECIMAL(..., 2)，所以这里以「百分之一」为单位计算，
// 避免 JavaScript Number 在 0.005 这类中间值上的二进制浮点误差。

const SCALE = 2
const BASE = 10n ** BigInt(SCALE)

const toScaledInteger = (value) => {
  if (value === null || value === undefined || value === '') return null
  let input = String(value).trim()
  if (!input) return null

  let sign = 1n
  if (input.startsWith('-')) {
    sign = -1n
    input = input.slice(1)
  } else if (input.startsWith('+')) {
    input = input.slice(1)
  }

  const match = input.match(/^(\d+(?:\.\d*)?|\.\d+)(?:e([+-]?\d+))?$/i)
  if (!match) throw new TypeError(`Invalid decimal value: ${value}`)

  const [wholePart, fractionPart = ''] = match[1].split('.')
  const exponent = Number(match[2] || 0)
  // 保留整数部分的前导 0，decimalIndex 仍以原始整数位数为基准。
  const digits = `${wholePart}${fractionPart}` || '0'
  let decimalIndex = wholePart.length + exponent

  let whole
  let fraction
  if (decimalIndex <= 0) {
    whole = '0'
    fraction = `${'0'.repeat(-decimalIndex)}${digits}`
  } else if (decimalIndex >= digits.length) {
    whole = `${digits}${'0'.repeat(decimalIndex - digits.length)}`
    fraction = ''
  } else {
    whole = digits.slice(0, decimalIndex)
    fraction = digits.slice(decimalIndex)
  }

  // 抄表接口只接受 2 位小数。允许额外的尾随 0，拒绝静默截断有效数字。
  if (fraction.length > SCALE && /[^0]/.test(fraction.slice(SCALE))) {
    throw new RangeError(`Decimal value has more than ${SCALE} fractional digits: ${value}`)
  }
  const scaledFraction = fraction.slice(0, SCALE).padEnd(SCALE, '0')
  return sign * (BigInt(whole || '0') * BASE + BigInt(scaledFraction || '0'))
}

const fromScaledInteger = (value) => Number(value) / Number(BASE)

/** 返回读数差；首次读数没有 previous_reading 时返回 null，表示只建立基线。 */
export const meterUsage = (reading, previousReading) => {
  const current = toScaledInteger(reading)
  const previous = toScaledInteger(previousReading)
  if (current === null || previous === null) return null
  const usage = current - previous
  return usage < 0n ? null : fromScaledInteger(usage)
}

/** 返回用量 × 单价按 ROUND_HALF_UP 舍入到分后的金额。 */
export const meterAmount = (reading, previousReading, unitPrice) => {
  const current = toScaledInteger(reading)
  const previous = toScaledInteger(previousReading)
  const price = toScaledInteger(unitPrice)
  if (current === null || previous === null || price === null) return null

  const usage = current - previous
  if (usage < 0n) return null

  // 两个 2 位小数相乘得到 4 位小数；除以 100 时加 50 实现非负数 HALF_UP。
  const amountMinor = (usage * price + 50n) / 100n
  return fromScaledInteger(amountMinor)
}

/**
 * 若干金额定点相加（单位分），用于押金合计这类展示；任一项无法解析时返回 null。
 * 空值按 0 计：没有电费押金的老合同字段可能缺省。
 */
export const sumAmounts = (...values) => {
  let total = 0n
  for (const value of values) {
    let scaled
    try {
      scaled = toScaledInteger(value)
    } catch {
      return null
    }
    if (scaled !== null) total += scaled
  }
  return fromScaledInteger(total)
}

const scaledPrice = (value) => {
  try {
    const price = toScaledInteger(value)
    return price === null || price < 0n ? null : price
  } catch {
    return null
  }
}
const headcount = (value, min) => {
  if (value === null || value === undefined || value === '') return null
  const count = Number(value)
  return Number.isInteger(count) && count >= min ? BigInt(count) : null
}

/**
 * 水费按人计（大人、小孩分开计价）：大人数 × 大人单价 + 小孩数 × 小孩单价，定点计算精确到分。
 * 大人数须为 ≥1 的整数；小孩数可空（按 0 计）。任一人数非法或用到的单价缺失时返回 null（界面显示「—」）。
 */
export const headcountWaterAmount = (adults, children, adultPrice, childPrice) => {
  const adultCount = headcount(adults, 1)
  const childCount = children === null || children === undefined || children === '' ? 0n : headcount(children, 0)
  if (adultCount === null || childCount === null) return null
  const adultUnit = scaledPrice(adultPrice)
  if (adultUnit === null) return null
  let total = adultCount * adultUnit
  if (childCount > 0n) {
    const childUnit = scaledPrice(childPrice)
    if (childUnit === null) return null
    total += childCount * childUnit
  }
  return fromScaledInteger(total)
}
