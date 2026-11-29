import { beforeEach, describe, expect, it } from 'vitest'
import {
  addDays,
  amountToChinese,
  normalizePeriod,
  addMonths,
  applyEnums,
  manualPayMethodItems,
  MANUAL_PAY_METHOD_CODES,
  PAY_METHOD,
  billTypeLabelOf,
  CHARGE_LABEL,
  configValueOf,
  daysBetween,
  formatDateTime,
  money,
  billRemaining,
  billOverpaid,
  overpaidNote,
  rateText,
  isLongKpiText,
  BILL_TYPE,
  LEASE_STATUS,
  MANUAL_BILL_TYPE,
  PAY_CYCLE,
  ROOM_STATUS,
  syncBusinessClock,
  todayStr,
  periodStr,
} from './format'

describe('业务时钟（C-17）', () => {
  it('按后端业务时间换算今天与账期，不取浏览器本地日期；拿不到 _now 时退回本机', () => {
    try {
      syncBusinessClock('2026-09-29T23:30:00')
      expect(todayStr()).toBe('2026-09-29')
      expect(periodStr()).toBe('2026-09')
      syncBusinessClock(null)
      const d = new Date()
      expect(todayStr()).toBe(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`)
    } finally { syncBusinessClock(null) }
  })
})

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

  it('formatDateTime 统一后端时间展示格式', () => {
    expect(formatDateTime('2026-09-29T10:20:30.123')).toBe('2026-09-29 10:20')
    expect(formatDateTime('2026-09-29T10:20:30.123', true)).toBe('2026-09-29 10:20:30')
    expect(formatDateTime(null)).toBe('—')
  })
})

describe('金额', () => {
  it('money', () => {
    expect(money(1234.5)).toBe('¥1,234.50')
    expect(money(0)).toBe('¥0.00')
    expect(money(1200)).toBe('¥1,200.00')
  })

  it('空值显示占位符而不是 ¥NaN', () => {
    expect(money(null)).toBe('—')
    expect(money(undefined)).toBe('—')
    expect(money('')).toBe('—')
  })

  // 回归：房间详情页写过 `money(x ?? '—')` 这种兜底链，'—' 漏过空值判断、
  // Number('—') = NaN，页面上真的显示过「水价 ¥NaN/吨」。现在转不出有限数字
  // 一律当无数据。
  it('非数字输入（兜底占位符、脏数据）也显示占位符', () => {
    expect(money('—')).toBe('—')
    expect(money('abc')).toBe('—')
    expect(money(NaN)).toBe('—')
  })

  it('图表回调传入数据索引也始终显示两位小数', () => {
    for (let dataIndex = 0; dataIndex < 12; dataIndex++) {
      expect(money(11362.900000000001, dataIndex)).toBe('¥11,362.90')
    }
    expect(money('0.1')).toBe('¥0.10')
    // 规则变化（U-32）：负数统一为「−¥」，不再是 ¥-
    expect(money(-1200.5)).toBe('−¥1,200.50')
  })

  it('U-32：负数统一 −¥ 格式，负零与舍入为 0 的极小负数不带符号', () => {
    expect(money(-642.86)).toBe('−¥642.86')
    expect(money('-642.86')).toBe('−¥642.86')
    expect(money(-0)).toBe('¥0.00')
    expect(money(-0.001)).toBe('¥0.00')
    expect(money(-0.004)).toBe('¥0.00')
    expect(money(-0.01)).toBe('−¥0.01')
    expect(money(-1166.67)).toBe('−¥1,166.67')
    expect(money(-100041059.94)).toBe('−¥100,041,059.94')
  })

  it('U-32：空白串、布尔、数组、对象都不是金额，显示 —', () => {
    for (const value of ['  ', '\t', true, false, [], [5], {}, Infinity, -Infinity, '¥1', '1,234.50']) {
      expect(money(value)).toBe('—')
    }
    expect(money(' 12.5 ')).toBe('¥12.50')
  })
})

describe('账单余额与多缴', () => {
  const bill = (overrides = {}) => ({ amount_due: 1000, amount_received: 0, status: 'unpaid', is_refund: false, ...overrides })

  it('待收不为负，作废为 0，按分计算无浮点噪声', () => {
    expect(billRemaining(bill({ amount_received: 400.1 }))).toBe(599.9)
    expect(billRemaining(bill({ amount_due: 357.14, amount_received: 1000, status: 'paid' }))).toBe(0)
    expect(billRemaining(bill({ status: 'voided' }))).toBe(0)
    expect(billRemaining(bill({ amount_due: 0.3, amount_received: 0.1 }))).toBe(0.2)
  })

  it('月中退租后已收 > 应收：优先取 detail.overpaid_out，没有就按差额', () => {
    expect(billOverpaid(bill({ amount_due: 357.14, amount_received: 1000, status: 'paid', detail: { overpaid_out: 642.86 } }))).toBe(642.86)
    expect(billOverpaid(bill({ amount_due: 357.14, amount_received: 1000, status: 'paid' }))).toBe(642.86)
    expect(billOverpaid(bill({ amount_received: 1000, status: 'paid' }))).toBe(0)
    expect(billOverpaid(bill({ amount_received: 300, status: 'partial' }))).toBe(0)
  })

  it('退款单、作废单不算多缴', () => {
    expect(billOverpaid(bill({ is_refund: true, amount_due: 100, amount_received: 200 }))).toBe(0)
    expect(billOverpaid(bill({ status: 'voided', amount_due: 100, amount_received: 200 }))).toBe(0)
  })

  it('多缴说明文案', () => {
    expect(overpaidNote(642.86)).toBe('多缴 ¥642.86，已随押金退还/抵扣欠款')
  })
})

describe('账单类型标签', () => {
  it('随明细变化', () => {
    expect(billTypeLabelOf({ type: 'rent', detail: { rent: 1000 } })).toBe('租金')
    expect(billTypeLabelOf({ type: 'rent', detail: { rent: 1000, water: 90 } })).toBe('租金+水电')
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
    applyEnums({ room_status: { reserved_by_gov: '政府征用' } })
    expect(ROOM_STATUS.reserved_by_gov.label).toBe('政府征用')
    expect(ROOM_STATUS.reserved_by_gov.type).toBe('info')
  })

  it('纯文本表直接替换', () => {
    applyEnums({ pay_cycle: { monthly: '按月付' } })
    expect(PAY_CYCLE.monthly).toBe('按月付')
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

describe('normalizePeriod（Safari 无 month 输入框时的账期规范化）', () => {
  it.each([
    ['2026-09', '2026-09'], ['2026-9', '2026-09'], ['2026/9', '2026-09'], ['2026.09', '2026-09'],
    ['202609', '2026-09'], ['2026年9月', '2026-09'], [' 2026 / 12 ', '2026-12'], ['', ''], [null, ''],
  ])('%s → %s', (input, expected) => {
    expect(normalizePeriod(input)).toBe(expected)
  })

  it.each(['2026-13', '2026-0', '26-09', '九月', '2026-09-01'])('无法识别的 %s 返回 null', (input) => {
    expect(normalizePeriod(input)).toBeNull()
  })
})

describe('手工收款方式', () => {
  it('后端未下发 manual_pay_methods 时排除押金抵扣；下发后以后端为准', () => {
    MANUAL_PAY_METHOD_CODES.splice(0)
    expect(manualPayMethodItems().map((item) => item.value)).not.toContain('deposit')
    expect(PAY_METHOD.deposit).toBe('押金抵扣')
    applyEnums({ pay_method: { cash: '现金', bank: '银行转账', deposit: '押金抵扣' }, manual_pay_methods: ['cash', 'bank'] })
    expect(manualPayMethodItems()).toEqual([{ value: 'cash', label: '现金' }, { value: 'bank', label: '银行转账' }])
    MANUAL_PAY_METHOD_CODES.splice(0)
  })
})

describe('行项目标签与配置取值', () => {
  beforeEach(() => { for (const key of Object.keys(CHARGE_LABEL)) delete CHARGE_LABEL[key] })

  it('applyEnums 合并行项目标签（字典或列表）', () => {
    applyEnums({ charge_labels: { deposit: '押金', electric_deposit: '电费押金' } })
    expect(CHARGE_LABEL.electric_deposit).toBe('电费押金')
    applyEnums({ charge_items: [{ code: 'water', label: '水费' }] })
    expect(CHARGE_LABEL.water).toBe('水费')
  })

  it('configValueOf 兼容 { value } 与直接字符串，空值返回 null', () => {
    expect(configValueOf({ a: { value: '300', remark: '' } }, 'a')).toBe('300')
    expect(configValueOf({ a: '15' }, 'a')).toBe('15')
    expect(configValueOf({ a: { value: '' } }, 'a')).toBeNull()
    expect(configValueOf({}, 'a')).toBeNull()
    expect(configValueOf(null, 'a')).toBeNull()
  })
})

describe('比率与 KPI 长度', () => {
  it('U-29：回收率两位小数向下截断，不足 100 不进位到 100', () => {
    expect(rateText(99.98)).toBe('99.98%')
    expect(rateText(99.999)).toBe('99.99%')
    expect(rateText(99.9999)).toBe('99.99%')
    expect(rateText(100)).toBe('100.00%')
    expect(rateText(0)).toBe('0.00%')
    expect(rateText(57.3)).toBe('57.30%')
    expect(rateText('83.33')).toBe('83.33%')
  })

  it('比率缺失显示 —', () => {
    for (const value of [null, undefined, '', true, NaN]) expect(rateText(value)).toBe('—')
  })

  it('很小的正数不显示成 0.00%：0.0032% 是「几乎没收到」，不是「零」', () => {
    // 向下截断会把 0.0032% 压成 0.00%，读起来像一分钱没收到
    expect(rateText(0.0032)).toBe('<0.01%')
    expect(rateText(0.000001)).toBe('<0.01%')
    expect(rateText(0.009)).toBe('<0.01%')
    // 真的是零还是写零
    expect(rateText(0)).toBe('0.00%')
    // 刚好到一位小数就正常显示
    expect(rateText(0.01)).toBe('0.01%')
    expect(rateText(0.1)).toBe('0.10%')
  })

  it('U-34：13 个字符以上算长 KPI', () => {
    expect(isLongKpiText('¥100,041,059.94')).toBe(true)
    expect(isLongKpiText('¥10,000,000.00')).toBe(true)
    expect(isLongKpiText('¥9,999,999.99')).toBe(true)
    expect(isLongKpiText('¥999,999.99')).toBe(false)
    expect(isLongKpiText(null)).toBe(false)
  })
})

describe('金额大写（收据凭证）', () => {
  // 连续零合并成一个「零」，中间整节为零也要占位 —— 这是中文大写最容易读错的地方
  it.each([
    [2486, '贰仟肆佰捌拾陆元整'],
    [86, '捌拾陆元整'],
    [2000, '贰仟元整'],
    [100, '壹佰元整'],
    [1005, '壹仟零伍元整'],
    [1001, '壹仟零壹元整'],
    [1050, '壹仟零伍拾元整'],
  ])('%s → %s', (input, want) => {
    expect(amountToChinese(input)).toBe(want)
  })

  // 整节为零：低位节不该念「零」（10000 是「壹万元整」不是「壹万零元整」），
  // 但低位还有非零内容时必须补（10001 是「壹万零壹」）
  it.each([
    [10000, '壹万元整'],
    [10001, '壹万零壹元整'],
    [100000, '壹拾万元整'],
    [1000000, '壹佰万元整'],
    [1000001, '壹佰万零壹元整'],
    [100000000, '壹亿元整'],
    [1234567.89, '壹佰贰拾叁万肆仟伍佰陆拾柒元捌角玖分'],
    [999999.99, '玖拾玖万玖仟玖佰玖拾玖元玖角玖分'],
  ])('%s → %s', (input, want) => {
    expect(amountToChinese(input)).toBe(want)
  })

  // 不足 1 元不念「零元」：0.50 读「伍角整」，这才是中文凭证惯例
  it.each([
    [0, '零元整'],
    [0.05, '伍分'],
    [0.3, '叁角整'],
    [0.5, '伍角整'],
    [0.86, '捌角陆分'],
    [-2486, '负贰仟肆佰捌拾陆元整'],
  ])('%s → %s', (input, want) => {
    expect(amountToChinese(input)).toBe(want)
  })

  it('缺失与非数字显示 —，不给一个假的零元整', () => {
    for (const value of [null, undefined, '', NaN]) expect(amountToChinese(value)).toBe('—')
  })

  // 0.1 + 0.2 在浮点里是 0.30000000000000004，按分取整后必须读「叁角整」而不是「贰角玖分」
  it('浮点误差不改变读法', () => {
    expect(amountToChinese(0.1 + 0.2)).toBe('叁角整')
  })
})
