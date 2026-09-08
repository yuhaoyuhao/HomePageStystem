import { beforeEach, describe, expect, it } from 'vitest'
import {
  addDays,
  addMonths,
  applyEnums,
  billTypeLabelOf,
  daysBetween,
  money,
  moneyShort,
  BILL_TYPE,
  LEASE_STATUS,
  MANUAL_BILL_TYPE,
  PAY_CYCLE,
  ROOM_STATUS,
} from './format'

describe('日期工具', () => {
  // 这几个函数存在的理由：原来用 toISOString()（UTC），东八区 0-8 点会整体差一天
  it('addDays 走本地时区', () => {
    expect(addDays('2026-03-01', -1)).toBe('2026-02-28')
    expect(addDays('2026-03-01', 1)).toBe('2026-03-02')
    expect(addDays('2026-12-31', 1)).toBe('2027-01-01')
  })

  it('addMonths 跨年', () => {
    expect(addMonths('2026-01-15', 12)).toBe('2027-01-15')
    expect(addMonths('2026-12-01', 1)).toBe('2027-01-01')
  })

  it('addMonths 落到月末而不是溢出到下个月', () => {
    // 1/31 + 1 个月，朴素实现会得到 3/3
    expect(addMonths('2026-01-31', 1)).toBe('2026-02-28')
    expect(addMonths('2028-01-31', 1)).toBe('2028-02-29')
    expect(addMonths('2026-03-31', 1)).toBe('2026-04-30')
  })

  it('签约向导的默认租期：一年减一天', () => {
    expect(addDays(addMonths('2026-03-01', 12), -1)).toBe('2027-02-28')
  })

  it('daysBetween', () => {
    expect(daysBetween('2026-03-01', '2026-03-11')).toBe(10)
    expect(daysBetween('2026-03-11', '2026-03-01')).toBe(-10)
  })
})

describe('金额', () => {
  it('money', () => {
    expect(money(1234.5)).toBe('¥1,234.50')
    expect(money(0)).toBe('¥0.00')
    expect(money(1200, 0)).toBe('¥1,200')
  })

  it('空值显示占位符而不是 ¥NaN', () => {
    expect(money(null)).toBe('—')
    expect(money(undefined)).toBe('—')
    expect(money('')).toBe('—')
  })

  it('moneyShort 万元', () => {
    expect(moneyShort(12345)).toBe('¥1.2万')
    expect(moneyShort(9999)).toBe('¥9,999')
    expect(moneyShort(null)).toBe('—')
  })
})

describe('账单类型标签', () => {
  it('随明细变化', () => {
    expect(billTypeLabelOf({ type: 'rent', detail: { rent: 1000 } })).toBe('租金')
    expect(billTypeLabelOf({ type: 'rent', detail: { rent: 1000, water: 90 } })).toBe('租金+水电')
    expect(billTypeLabelOf({ type: 'rent', detail: { rent: 3000, cycle_months: 3 } })).toBe('周期租金')
  })

  it('无明细时退回类型名', () => {
    expect(billTypeLabelOf({ type: 'deposit', detail: null })).toBe('押金')
    expect(billTypeLabelOf({ type: 'deposit_refund', detail: {} })).toBe('押金退还')
  })
})

describe('applyEnums', () => {
  beforeEach(() => {
    // 这些表是 reactive 的，测试之间会互相影响，先复原关键项
    ROOM_STATUS.vacant = { label: '空置', color: '#94a3b8', type: 'info' }
    delete ROOM_STATUS.reserved_by_gov
  })

  it('用后端 label 覆盖，但保留前端的颜色与 type', () => {
    applyEnums({ room_status: { vacant: '闲置中' } })
    expect(ROOM_STATUS.vacant.label).toBe('闲置中')
    expect(ROOM_STATUS.vacant.color).toBe('#94a3b8')
    expect(ROOM_STATUS.vacant.type).toBe('info')
  })

  it('后端新增的枚举值会出现，带兜底样式', () => {
    // 改造前：后端加一个值，前端字典查不到就显示原始 code
    applyEnums({ room_status: { reserved_by_gov: '政府征用' } })
    expect(ROOM_STATUS.reserved_by_gov.label).toBe('政府征用')
    expect(ROOM_STATUS.reserved_by_gov.type).toBe('info')
  })

  it('纯文本表直接替换', () => {
    applyEnums({ pay_cycle: { monthly: '按月付', quarterly: '按季付' } })
    expect(PAY_CYCLE.monthly).toBe('按月付')
    expect(PAY_CYCLE.quarterly).toBe('按季付')
  })

  it('账单类型与手工白名单都由后端定义', () => {
    applyEnums({
      bill_kind: [
        { code: 'rent', label: '房租', manually_creatable: false },
        { code: 'other', label: '其他', manually_creatable: true },
        { code: 'parking', label: '车位费', manually_creatable: true },
      ],
    })
    expect(BILL_TYPE.rent).toBe('房租')
    expect(BILL_TYPE.parking).toBe('车位费')
    // 白名单是替换而不是叠加：后端撤掉某个类型，前端下拉里也要消失
    expect(Object.keys(MANUAL_BILL_TYPE).sort()).toEqual(['other', 'parking'])
    expect(MANUAL_BILL_TYPE.rent).toBeUndefined()
  })

  it('空输入不炸也不清表', () => {
    const before = LEASE_STATUS.active.label
    applyEnums(null)
    applyEnums({})
    expect(LEASE_STATUS.active.label).toBe(before)
  })
})
