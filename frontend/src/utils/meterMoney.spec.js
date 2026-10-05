import { describe, expect, it } from 'vitest'
import { headcountWaterAmount, meterAmount, meterUsage, sumAmounts } from './meterMoney'

describe('抄表定点金额计算', () => {
  it('首次读数只建立基线，不预览用量或收费', () => {
    expect(meterUsage('10.00', null)).toBeNull()
    expect(meterAmount('10.00', null, '0.10')).toBeNull()
  })

  it('按原始两位小数计算读数差，不用浮点 toFixed 截断', () => {
    expect(meterUsage('1.15', '0.10')).toBe(1.05)
    expect(meterUsage('1.14', '0.10')).toBe(1.04)
  })

  it('金额使用 ROUND_HALF_UP，1.15 × 0.10 为 0.12', () => {
    expect(meterAmount('1.15', '0.00', '0.10')).toBe(0.12)
    expect(meterAmount('1.25', '0.00', '0.10')).toBe(0.13)
  })

  it('倒退读数不返回负用量或金额', () => {
    expect(meterUsage('9.99', '10.00')).toBeNull()
    expect(meterAmount('9.99', '10.00', '0.10')).toBeNull()
  })
})

describe('押金合计与按人水费', () => {
  it('押金合计定点相加，缺省项按 0 计', () => {
    expect(sumAmounts('1200.10', '300.20')).toBe(1500.3)
    expect(sumAmounts(0.1, 0.2)).toBe(0.3)
    expect(sumAmounts(1200, null, undefined, '')).toBe(1200)
    expect(sumAmounts('abc', 1)).toBeNull()
  })

  it('大人×大人价 + 小孩×小孩价按分精确计算，不走浮点相乘', () => {
    expect(headcountWaterAmount(3, 0, '15.10', '5')).toBe(45.3)
    expect(headcountWaterAmount(2, 1, '15', '5')).toBe(35)
    expect(headcountWaterAmount(3, 3, 0.1, 0.2)).toBe(0.9)
    expect(headcountWaterAmount('2', null, '15', null)).toBe(30)
  })

  it('人数非法或用到的单价缺失时返回 null', () => {
    expect(headcountWaterAmount(0, 1, '15', '5')).toBeNull()
    expect(headcountWaterAmount(1.5, 0, '15', '5')).toBeNull()
    expect(headcountWaterAmount(null, 0, '15', '5')).toBeNull()
    expect(headcountWaterAmount(2, -1, '15', '5')).toBeNull()
    expect(headcountWaterAmount(2, 0, null, '5')).toBeNull()
    expect(headcountWaterAmount(2, 1, '15', null)).toBeNull()
    expect(headcountWaterAmount(2, 0, '15', null)).toBe(30)
    expect(headcountWaterAmount(2, 0, 'x', '5')).toBeNull()
  })
})
