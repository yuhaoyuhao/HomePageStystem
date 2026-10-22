// 运行方式（在 frontend/ 目录）：
//   npx vitest run --root ../backend/tests_functional/t3_frontend --config vitest.config.mjs
// 说明：T3 对 utils/format.js、utils/meterMoney.js 的独立性质测试（参照实现用 BigInt/字符串自写）。不在 frontend/src 内，不属于 npm test。
// 第二轮（U-32 / U-29 修复后）：负数统一「−¥x」（U+2212 在 ¥ 前），-0 与舍入后为 0 的极小负数不带符号；
// 空白串 / 布尔 / 数组 / 对象显示「—」；回收率 rateText 向下截断，不足 100 不显示 100.00%。
// T3 独立性质测试：frontend/src/utils/format.js 的 money()、meterMoney.js 的定点算法。
// 参照实现用字符串/BigInt 自己写，不复用被测代码。
import { money, rateText, billRemaining, billOverpaid } from '../../../frontend/src/utils/format.js'
import { meterAmount, meterUsage, headcountWaterAmount, sumAmounts } from '../../../frontend/src/utils/meterMoney.js'

// 可复现伪随机
function rng(seed) { let a = seed >>> 0; return () => { a |= 0; a = (a + 0x6D2B79F5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296 } }

// 参照：分(BigInt) -> "¥1,234.56"
function refMoney(cents) {
  const neg = cents < 0n; let c = neg ? -cents : cents
  const whole = (c / 100n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  const frac = (c % 100n).toString().padStart(2, '0')
  return (neg && c !== 0n ? '\u2212' : '') + '¥' + whole + '.' + frac
}

describe('money() 千分位/两位小数/浮点', () => {
  it('随机两位小数金额：与参照格式逐个相等', () => {
    const r = rng(1)
    for (let i = 0; i < 20000; i++) {
      const cents = BigInt(Math.floor(r() * 1e10))        // 0 ~ 99,999,999.99
      const v = Number(cents) / 100                        // 与后端 float(Decimal) 同形态
      expect(money(v)).toBe(refMoney(cents))
      expect(money(String(v))).toBe(refMoney(cents))
    }
  })
  it('极值与边界', () => {
    expect(money(99999999.99)).toBe('¥99,999,999.99')
    expect(money(0)).toBe('¥0.00')
    expect(money(0.01)).toBe('¥0.01')
    expect(money(1000)).toBe('¥1,000.00')
    expect(money(999.999)).toBe('¥1,000.00')
    expect(money(1234567.5)).toBe('¥1,234,567.50')
  })
  it('经典浮点误差：0.1+0.2、1.005、前端自行相减', () => {
    expect(money(0.1 + 0.2)).toBe('¥0.30')
    expect(money(1000.01 - 0.01)).toBe('¥1,000.00')
    expect(money(1234.56 - 634.56)).toBe('¥600.00')
    expect(money(0.3 - 0.1)).toBe('¥0.20')
    expect(money(100000000.1 + 0.2)).toBe('¥100,000,000.30')
    expect(money(809.5200000000001)).toBe('¥809.52')
    expect(money(200258729.82999998)).toBe('¥200,258,729.83')
  })
  it('半分进位口径：与后端 ROUND_HALF_UP 一致？(展示用，输入本应已是两位小数)', () => {
    // 后端永远给 ≤2 位小数；这里只记录前端对 3 位小数输入的行为，便于判断是否会与账面差 1 分
    const got = [money(0.125), money(0.135), money(2.675), money(1.005)]
    console.log('half-cent samples ->', JSON.stringify(got))
  })
  it('缺失值显示 —', () => {
    for (const v of [null, undefined, '', 'abc', NaN, Infinity, -Infinity, '—', '¥1', '1,234.50']) expect(money(v)).toBe('—')
  })
  it('负数：统一 −¥x（U+2212 在 ¥ 前，与工作台收付流水一致）', () => {
    expect(money(-1166.67)).toBe('\u2212¥1,166.67')
    expect(money('-642.86')).toBe('\u2212¥642.86')
    expect(money(-99999999.99)).toBe('\u2212¥99,999,999.99')
    expect(money(-0.01)).toBe('\u2212¥0.01')
    expect(money(-0.005)).toBe('\u2212¥0.01')        // 显示舍入后非 0 仍带符号
  })
  it('负数随机：与 BigInt 参照逐个相等', () => {
    const r = rng(3)
    for (let i = 0; i < 20000; i++) {
      const cents = -BigInt(1 + Math.floor(r() * 1e10))
      const v = Number(cents) / 100
      expect(money(v)).toBe(refMoney(cents))
      expect(money(String(v))).toBe(refMoney(cents))
    }
  })
  it('负零/极小负数不应显示成 ¥-0.00', () => {
    expect(money(-0)).not.toContain('-')
    expect(money(-0.001)).not.toContain('-')
  })
  it('空白字符串/布尔/数组/对象不应被当成 0 元', () => {
    for (const v of ['  ', '\t', '\n', true, false, [], [5], {}, { a: 1 }]) expect(money(v)).toBe('—')
  })
  it('负零/极小负数显示 ¥0.00（不带符号）', () => {
    for (const v of [-0, '-0', -0.001, -0.004, '-0.00']) expect(money(v)).toBe('¥0.00')
  })
})

// ---- 回收率：向下截断（U-29） ----
describe('rateText 向下截断', () => {
  // 参照：received/due 都是分（BigInt），rate = floor(received*10000/due) / 100
  // 两位取整后是 0 但精确率 > 0 → <0.01%（真的是零才写 0.00%）
  const refRate = (rc, dc) => {
    const bp = (rc * 10000n) / dc
    if (bp === 0n) return rc > 0n ? '<0.01%' : '0.00%'
    return `${bp / 100n}.${(bp % 100n).toString().padStart(2, '0')}%`
  }
  it('后端给的两位小数原样显示（含二进制误差形态 99.98、0.29、57.01）', () => {
    for (const v of [99.98, 0.29, 57.01, 59.83, 99.99, 40, 100, 0, 1.1, 8.35]) {
      const cents = BigInt(Math.round(v * 100))
      expect(rateText(v)).toBe(`${cents / 100n}.${(cents % 100n).toString().padStart(2, '0')}%`)
    }
  })
  it('不足 100 的不显示 100.00%', () => {
    for (const v of [99.999, 99.995, 99.9999999, '99.999']) expect(rateText(v)).toBe('99.99%')
  })
  it('随机：rateText(实收/应收×100) 与 BigInt 向下截断一致', () => {
    const r = rng(11)
    for (let i = 0; i < 20000; i++) {
      const dc = 1n + BigInt(Math.floor(r() * 1e10))
      const rc = BigInt(Math.floor(r() * Number(dc)))          // 实收 ≤ 应收
      // 后端给六位小数的传输精度（向下取）；前端再截到两位——向下取幂等，结果与直接取两位相同
      const backend = Number((rc * 1000000n) / dc) / 10000
      expect(rateText(backend)).toBe(refRate(rc, dc))
    }
  })
  it('极小的正数不显示成 0.00%（后端给足传输精度才接得住）', () => {
    // 285864 分 / 9777412559 分 ≈ 0.0029%：两位传输会把它抹成 0，六位才留得住
    const rc = 285864n
    const dc = 9777412559n
    const six = Number((rc * 1000000n) / dc) / 10000
    expect(rateText(six)).toBe('<0.01%')
    // 真的是零还是写零
    expect(rateText(0)).toBe('0.00%')
  })
  it('缺失显示 —', () => {
    for (const v of [null, undefined, '', 'x', NaN, true]) expect(rateText(v)).toBe('—')
  })
})

// ---- 账单余额 / 多缴（显示用） ----
describe('billRemaining / billOverpaid', () => {
  it('待收不为负；作废为 0；多缴取 detail.overpaid_out', () => {
    expect(billRemaining({ amount_due: 1000, amount_received: 980, status: 'partial' })).toBe(20)
    expect(billRemaining({ amount_due: 0.3, amount_received: 0.1, status: 'partial' })).toBe(0.2)
    expect(billRemaining({ amount_due: 666.67, amount_received: 1000, status: 'paid' })).toBe(0)
    expect(billRemaining({ amount_due: 500, amount_received: 0, status: 'voided' })).toBe(0)
    expect(billOverpaid({ amount_due: 666.67, amount_received: 1000, status: 'paid', detail: { overpaid_out: 333.33 } })).toBe(333.33)
    expect(billOverpaid({ amount_due: 741.67, amount_received: 1015, status: 'paid', detail: {} })).toBe(273.33)
    expect(billOverpaid({ amount_due: 1000, amount_received: 1000, status: 'paid', detail: {} })).toBe(0)
    expect(billOverpaid({ amount_due: 1000, amount_received: 1200, status: 'paid', is_refund: true })).toBe(0)
  })
})

// ---- 抄表金额：用量 × 单价，分位，HALF_UP ----
function refAmount(readingC, prevC, priceC) {            // 全部以「分」(BigInt) 传入；usage(分) × price(分) / 100 -> 分，HALF_UP
  const usage = readingC - prevC
  if (usage < 0n) return null
  const prod = usage * priceC                              // 单位 1e-4
  return (prod + 50n) / 100n
}
const fmtC = (c) => (Number(c) / 100)
describe('meterAmount 定点 HALF_UP', () => {
  it('文档 SC-20 中点：1.25 度×0.10=0.125→0.13；2.25×0.10=0.225→0.23', () => {
    expect(meterAmount('1000.00', '998.75', '0.10')).toBe(0.13)
    expect(meterAmount('1002.25', '1000.00', '0.10')).toBe(0.23)
  })
  it('SC-17：150 度 × 1.20 = 180.00；SC-42：130×1.5 = 195.00；SC-46 50×1.5=75', () => {
    expect(meterAmount('1250', '1100', '1.20')).toBe(180)
    expect(meterAmount('1350', '1220', '1.50')).toBe(195)
    expect(meterAmount(1230, 1180, 1.5)).toBe(75)
  })
  it('随机 20000 组：与 BigInt 参照逐个相等', () => {
    const r = rng(7)
    for (let i = 0; i < 20000; i++) {
      const prev = BigInt(Math.floor(r() * 1e8)), use = BigInt(Math.floor(r() * 1e6)), price = BigInt(Math.floor(r() * 2000))
      const s = (c) => (Number(c) / 100).toFixed(2)
      const got = meterAmount(s(prev + use), s(prev), s(price))
      expect(got).toBe(fmtC(refAmount(prev + use, prev, price)))
    }
  })
  it('读数倒退 / 缺基线 → null', () => {
    expect(meterAmount('100', '200', '1.5')).toBeNull()
    expect(meterAmount('100', null, '1.5')).toBeNull()
    expect(meterUsage('100', '200')).toBeNull()
    expect(meterUsage('200.50', '100.25')).toBe(100.25)
  })
  it('大数不丢精度（读数上限 999,999,999,999.99 与金额上限 99,999,999.99 的乘积超过 2^53）', () => {
    // 100,000 度 × 99,999,999.99 单价 = 9,999,999,999,000 分 > 2^53? 2^53≈9.007e15, 这里 ~1e13 仍安全
    expect(meterAmount('100000.00', '0.00', '99999999.99')).toBe(9999999999000)
    // 真正越界：1e9 度 × 1e8 价 = 1e17 分 > 2^53
    const big = meterAmount('1000000000.00', '0.00', '99999999.99')
    console.log('big meterAmount ->', big)
  })
})

describe('headcountWaterAmount / sumAmounts', () => {
  it('大人×15 + 小孩×5（定点）', () => {
    expect(headcountWaterAmount(2, 1, '15', '5')).toBe(35)
    expect(headcountWaterAmount(3, 0, '15.00', '5.00')).toBe(45)
    expect(headcountWaterAmount(3, null, '20', '5')).toBe(60)
    expect(headcountWaterAmount(1, 0, '0.1', '0.2')).toBe(0.1)
    expect(headcountWaterAmount(3, 3, '0.1', '0.2')).toBe(0.9)            // 0.3 + 0.6：浮点会得到 0.8999999999999999
  })
  it('随机：与整数分参照相等', () => {
    const r = rng(99)
    for (let i = 0; i < 5000; i++) {
      const a = 1 + Math.floor(r() * 20), c = Math.floor(r() * 21)
      const ap = BigInt(Math.floor(r() * 10000)), cp = BigInt(Math.floor(r() * 10000))
      const s = (x) => (Number(x) / 100).toFixed(2)
      const exp = (BigInt(a) * ap + BigInt(c) * cp)
      expect(headcountWaterAmount(a, c, s(ap), s(cp))).toBe(Number(exp) / 100)
    }
  })
  it('非法输入返回 null（界面显示 —）', () => {
    expect(headcountWaterAmount(0, 0, '15', '5')).toBeNull()
    expect(headcountWaterAmount(1.5, 0, '15', '5')).toBeNull()
    expect(headcountWaterAmount(21, 0, '15', '5')).not.toBeNull()   // 上限 20 由后端校验
    expect(headcountWaterAmount(2, 1, null, '5')).toBeNull()
    expect(headcountWaterAmount(2, 1, '-1', '5')).toBeNull()
  })
  it('sumAmounts：押金合计 1500+300 = 1800；0.1+0.2 = 0.3；空值按 0', () => {
    expect(sumAmounts(1500, 300)).toBe(1800)
    expect(sumAmounts('0.1', '0.2')).toBe(0.3)
    expect(sumAmounts(800, null)).toBe(800)
    expect(sumAmounts(1000, -300)).toBe(700)
    expect(sumAmounts('x', 1)).toBeNull()
  })
})
