import { reactive } from 'vue'

// ---------- 金额 ----------
/**
 * 金额取数：转不出有限数字就当"无数据"（返回 null），交由调用方显示 '—'。
 *
 * 为什么要多这一层：调用点常写 `money(row.water_price ?? fallback ?? '—')` 这种
 * 兜底链，而 '—' 本身是字符串。旧的 money() 只挡 null/undefined/空串，'—' 会漏过去，
 * 走到 `Number('—')` = NaN，页面直接显示 **¥NaN**（房间详情页真出过这个问题）。
 */
const toAmount = (v) => {
  // 只认数字与数字字符串：布尔、数组、对象、空白串都是「无数据」，不能显示成 ¥1.00 / ¥0.00（U-32）
  if (typeof v === 'number') return Number.isFinite(v) ? v : null
  if (typeof v !== 'string' || !v.trim()) return null
  const n = Number(v)
  return Number.isFinite(n) ? n : null
}

// 负号统一用 U+2212「−」放在 ¥ 前：−¥642.86（与工作台收付流水一致，U-32）
export const MINUS = '−'

export const money = (v) => {
  const n = toAmount(v)
  if (n === null) return '—'
  const text = Math.abs(n).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  // 负零、舍入后为 0 的极小负数不带符号
  const negative = n < 0 && /[1-9]/.test(text)
  return `${negative ? MINUS : ''}¥${text}`
}

/** 方块、标签这种窄位置用：整数金额不带「.00」（¥3,200），有角分时照常两位 */
export const moneyBrief = (v) => {
  const n = toAmount(v)
  if (n === null) return '—'
  return Number.isInteger(n) ? money(n).replace(/\.00$/, '') : money(n)
}

// ---------- 金额大写 ----------
/**
 * 人民币金额转中文大写，收据与合同要写「贰仟肆佰捌拾陆元整」。
 * 自己实现而不是引依赖：本项目只出中文凭证，用不到其他币种。
 *
 * 读法按四位一节（个 / 万 / 亿 / 万亿），连续零合并成一个「零」——
 * 1005 必须读「壹仟零伍」而不是「壹仟零零伍」，1001 必须读「壹仟零壹」
 * 而不是「壹仟壹」。中间整节为零时也要占一个零（10001 → 壹万零壹）。
 */
const CN_DIGITS = ['零', '壹', '贰', '叁', '肆', '伍', '陆', '柒', '捌', '玖']
const CN_UNITS = ['', '拾', '佰', '仟']
const CN_GROUPS = ['', '万', '亿', '万亿']

export const amountToChinese = (value) => {
  const n = toAmount(value)
  if (n === null) return '—'
  if (n === 0) return '零元整'
  // 先按分取整再拆，避免 0.1 + 0.2 这类浮点误差把 0.30 读成「贰角玖分」
  const cents = Math.round(Math.abs(n) * 100)
  const integer = Math.floor(cents / 100)
  const jiao = Math.floor((cents % 100) / 10)
  const fen = cents % 10

  const groups = []
  for (let rest = integer; rest > 0; rest = Math.floor(rest / 10000)) groups.push(rest % 10000)

  let integerText = ''
  for (let gi = groups.length - 1; gi >= 0; gi--) {
    const group = groups[gi]
    if (group === 0) {
      /* 整节为零。只在「更低的节里还有非零内容」时才占一个零 ——
         10000 的个节是 0，读「壹万元整」；100000000 的万节是 0，读「壹亿元整」。
         反过来 1000001 的万节之后还有个 1，就必须是「壹佰万零壹」。 */
      const lowerHasValue = groups.slice(0, gi).some((value) => value !== 0)
      if (integerText && lowerHasValue && !integerText.endsWith(CN_DIGITS[0])) integerText += CN_DIGITS[0]
      continue
    }
    let text = ''
    let pendingZero = false
    for (let i = 3; i >= 0; i--) {
      const digit = Math.floor(group / 10 ** i) % 10
      if (digit === 0) {
        if (text) pendingZero = true
        continue
      }
      if (pendingZero) { text += CN_DIGITS[0]; pendingZero = false }
      text += CN_DIGITS[digit] + CN_UNITS[i]
    }
    // 跨节补零：本节不足四位（高位有零）才补 —— 4567 接在「壹佰贰拾叁万」后面
    // 读「肆仟伍佰陆拾柒」，不该多一个零；1001 接在「壹万」后面才读「零壹」
    if (integerText && group < 1000 && !integerText.endsWith(CN_DIGITS[0])) integerText += CN_DIGITS[0]
    integerText += text + CN_GROUPS[gi]
  }

  /* 不足 1 元不念「零元」：0.50 读「伍角整」而不是「零元伍角整」，
     这才是中文凭证的惯例。整数部分为 0 且角分也全为 0 时才回到「零元整」。 */
  let text = integer > 0 ? integerText + '元' : ''
  if (jiao === 0 && fen === 0) text += integer > 0 ? '整' : CN_DIGITS[0] + '元整'
  else {
    if (jiao > 0) text += CN_DIGITS[jiao] + '角'
    else if (integer > 0) text += CN_DIGITS[0]
    text += fen > 0 ? CN_DIGITS[fen] + '分' : '整'
  }
  return (n < 0 ? '负' : '') + text
}

// ---------- 百分比 ----------
/**
 * 比率（回收率等）按后端给的两位小数显示，向下截断：不足 100 的 99.995 不能显示成 100.00%（U-29）。
 * 缺失显示「—」。
 */
export const rateText = (value, digits = 2) => {
  const n = toAmount(value)
  if (n === null) return '—'
  const scale = 10 ** digits
  // 加一个极小量抵消 99.98 * 100 = 9997.999… 这类二进制误差，再向下截断
  const floored = Math.floor(n * scale + 1e-6) / scale
  // 向下截断会把很小的正数压成 0：「已收 3,244 元 / 应收 1 亿」写成 0.00% 是假的，
  // 读起来像一分钱没收到。真的是零才写 0.00%，小的正数写 <0.01%。
  if (floored === 0 && n > 0) return `<${(1 / scale).toFixed(digits)}%`
  return `${floored.toFixed(digits)}%`
}

/**
 * 入住率 / 空置率：后端保留 1 位小数，JSON 里 87.0 会变成 87，这里统一补齐 1 位；缺失（总房日为 0）显示「—」（U-31）。
 * 工作台与报表共用（D-22：以前工作台直接拼 `87%`、报表 `87.0%`，同一个数两种写法）
 */
export const percentText = (value) => {
  const n = toAmount(value)
  return n === null ? '—' : `${n.toFixed(1)}%`
}

/** KPI 金额文字是否偏长（≥13 字符，如 ¥10,000,000.00），手机上需要降一档字号（U-34） */
export const isLongKpiText = (text) => String(text ?? '').length >= 13

// ---------- 账单余额 ----------
const cents = (v) => Math.round(Number(v || 0) * 100)

/** 账单待收（退款单为待退）：不为负，已作废为 0。 */
export const billRemaining = (bill) => {
  if (!bill || bill.status === 'voided') return 0
  return Math.max(0, cents(bill.amount_due) - cents(bill.amount_received)) / 100
}

/**
 * 多缴：月中退租后账单应收改成按天折算的公平值、已收仍是整月，已收 > 应收。
 * 差额已随押金退还单退回（或挪去抵扣欠缴），后端记在 detail.overpaid_out；
 * 老数据没有该字段时按「已收 − 应收」兜底。退款单与作废单不算。
 */
export const billOverpaid = (bill) => {
  if (!bill || bill.is_refund || bill.status === 'voided') return 0
  const recorded = Number(bill.detail?.overpaid_out)
  if (Number.isFinite(recorded) && recorded > 0) return cents(recorded) / 100
  return Math.max(0, cents(bill.amount_received) - cents(bill.amount_due)) / 100
}

/** 多缴说明文案（账单列表、合同详情、房间详情共用） */
export const overpaidNote = (amount) => `多缴 ${money(amount)}，已随押金退还/抵扣欠款`

// ---------- 日期 ----------
// 业务日期跟后端时钟走（C-17）：GET /config 的 `_now` 是后端业务时间（Asia/Shanghai，含 TEST_TODAY
// 模拟）。记下它与本机时钟的差，之后每次按「本机现在 + 差值」换算——设备不在东八区、本机时间不准、
// 后端模拟日期、页面开着跨过零点，默认账期 / 退租日 / 剩余天数都和后端一致。
// 没拿到 `_now`（未登录、旧后端）时差值为 0，退回本机时间。
// 不能用 toISOString：那是 UTC，每天 0-8 点会返回"昨天"
const pad2 = (n) => String(n).padStart(2, '0')
let businessOffsetMs = 0
export const syncBusinessClock = (serverNow) => {
  // 按本机时区解析不带时区的业务时间：两者的差就是「业务墙上时间 − 本机墙上时间」
  const parsed = serverNow ? new Date(String(serverNow)) : null
  businessOffsetMs = parsed && !Number.isNaN(parsed.getTime()) ? parsed.getTime() - Date.now() : 0
}
export const businessNow = () => new Date(Date.now() + businessOffsetMs)
export const todayStr = () => {
  const d = businessNow()
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`
}
export const periodStr = () => todayStr().slice(0, 7)

export const formatDate = (d) => (d ? String(d).slice(0, 10) : '—')

/**
 * 账期规范化：Safari 桌面版不支持 <input type="month">，会退化成文本框，
 * 用户可能输入「2026/9」「2026-9」「202609」「2026年9月」。统一规范成 YYYY-MM。
 * 返回 '' 表示空值，返回 null 表示无法识别（调用方给中文提示）。
 */
export const normalizePeriod = (value) => {
  const text = String(value ?? '').trim()
  if (!text) return ''
  const match = text.match(/^(\d{4})\s*(?:[-/.年]\s*)?(\d{1,2})\s*月?$/)
  if (!match) return null
  const month = Number(match[2])
  if (month < 1 || month > 12) return null
  return `${match[1]}-${pad2(month)}`
}

export const daysBetween = (a, b) => Math.round((new Date(b) - new Date(a)) / 86400000)

// 本地时区的日期偏移；不能用 toISOString（UTC）否则东八区 0-8 点会整体差一天
export const addDays = (dateStr, n) => {
  const d = new Date(`${dateStr}T00:00:00`)
  d.setDate(d.getDate() + n)
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`
}

export const addMonths = (dateStr, n) => {
  const d = new Date(`${dateStr}T00:00:00`)
  const day = d.getDate()
  d.setMonth(d.getMonth() + n)
  if (d.getDate() !== day) d.setDate(0) // 落到月末，避免 1/31 + 1 月变成 3/3
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`
}

// ---------- 语义色 ----------
/**
 * 传给组件属性（:color、FilterTabs 的 color）与内联 style 的语义色。
 * 值是 CSS 变量引用，因此跟随明暗主题；DESIGN.md 禁止在页面里硬编码十六进制。
 * 注意：ECharts 画在 canvas 上，认不了 var()，图表颜色请走 utils/echarts.js 的 chartTokens()。
 */
/**
 * ⚠️ 前五项是**填充/图形色**（--primary / --success / --warning / --danger / --info），
 * 它们在卡片上只有 3.48:1 ~ 4.4:1，作正文不合格。当前全部流向 FilterTabs →
 * StateMarker 的 backgroundColor（8px 圆点，aria-hidden），对 WCAG 非文字 3:1 是合规的。
 * 若要拿来上文字，请改用 muted / title，或直接写 var(--primary-ink)（6.11:1）。
 * ⚠️ 这一层是 JS 变量，check-tokens 的「--primary 不得当文字色」规则抓不到，
 * 所以别把 `color: SEMANTIC.primary` 写进 style —— 那是钻静态检查的空子。
 */
export const SEMANTIC = {
  primary: 'var(--primary)',
  success: 'var(--success)',
  warning: 'var(--warning)',
  danger: 'var(--danger)',
  info: 'var(--info)',
  muted: 'var(--text-muted)',
  title: 'var(--text-title)',
}

// ---------- 状态映射 ----------
// 中文标签以后端 /meta/enums 为准（applyEnums 覆盖），这里的值是首屏兜底；
// 颜色与 type（StatusBadge 的色调）属于前端表现，后端不管。
//
// color 走 CSS 变量而不是写死十六进制：换品牌色/语义色时只改 :root 一处，
// 这里跟着走。写死的后果是品牌色换了、状态色没换，两套色系并排出现在同一屏。
// （本文件在 check-tokens 的整文件白名单里，正是因为它需要承载这种引用。）
export const ROOM_STATUS = reactive({
  vacant: { label: '空置', color: 'var(--neutral)', type: 'info' },
  booked: { label: '已预订', color: 'var(--info)', type: 'primary' },
  rented: { label: '在租', color: 'var(--success)', type: 'success' },
  repairing: { label: '维修中', color: 'var(--warning)', type: 'warning' },
  disabled: { label: '停用', color: 'var(--neutral)', type: 'info' },
})

export const LEASE_STATUS = reactive({
  pending: { label: '待生效', type: 'info' },
  active: { label: '履行中', type: 'success' },
  expiring: { label: '即将到期', type: 'warning' },
  // 到期不等于人搬走：房间仍占用，需要办理退租结算才释放
  expired: { label: '到期待退租', type: 'danger' },
  terminated: { label: '已退租', type: 'info' },
})

export const BILL_STATUS = reactive({
  unpaid: { label: '待收', type: 'warning' },
  partial: { label: '部分已收', type: 'primary' },
  paid: { label: '已收', type: 'success' },
  overdue: { label: '逾期', type: 'danger' },
  voided: { label: '已作废', type: 'info' },
})

export const BILL_TYPE = reactive({
  rent: '租金',
  water: '水费',
  electric: '电费',
  gas: '燃气费',
  network: '网费',
  other: '其他',
  deposit: '押金',
  deposit_refund: '押金退还',
  compensation: '赔偿',
})

// 手工只能开这几类杂费账单：租金/水电由出账流程生成，押金由签约与退租结算生成
export const MANUAL_BILL_TYPE = reactive({
  water: '水费',
  electric: '电费',
  gas: '燃气费',
  network: '网费',
  other: '其他',
  compensation: '赔偿',
})

export const REPAIR_CATEGORY = reactive({
  water_electric: '水电',
  door_window: '门窗',
  appliance: '家电',
  furniture: '家具',
  other: '其他',
})

export const REPAIR_STATUS = reactive({
  pending: { label: '待受理', type: 'warning' },
  processing: { label: '处理中', type: 'primary' },
  done: { label: '已完成', type: 'success' },
  cancelled: { label: '已取消', type: 'info' },
})

export const REPAIR_BEARER = reactive({ landlord: '房东承担', tenant: '租客承担' })

// 综合账单（租金+水电合并为一条）的类型展示
export const billTypeLabelOf = (row) => {
  const d = row.detail
  if (row.type === 'rent' && d && (Number(d.water) > 0 || Number(d.electric) > 0 || Number(d.gas) > 0)) {
    return '租金+水电'
  }
  return BILL_TYPE[row.type] || row.type
}

// 费用行项目标签（rent / water / electric / deposit / electric_deposit …），来自 /meta/enums 的 charge_labels。
// 不设首屏兜底：账单自带的 charge_lines[].label 与 type_label 已是后端口径（电费押金单的
// type_label 后端直接给「电费押金」），这里只作为行项目没带 label 时的补充。
export const CHARGE_LABEL = reactive({})

/** sys_config 的值：GET /config 下发 { key: { value, remark } }，兼容直接给字符串。 */
export const configValueOf = (config, key) => {
  const entry = config?.[key]
  if (entry === null || entry === undefined) return null
  const value = typeof entry === 'object' ? entry.value : entry
  return value === null || value === undefined || value === '' ? null : value
}

export const PAY_METHOD = reactive({
  cash: '现金',
  wechat: '微信',
  alipay: '支付宝',
  bank: '银行转账',
  // 退租结算把押金核销到欠缴账单时记的流水，只做展示；手工收款/退款选不到
  deposit: '押金抵扣',
})

// 手工收款/退款下拉可选的方式（后端 meta.manual_pay_methods 下发的 code 列表）。
// 未下发时按「排除押金抵扣」兜底——后端会以 422 拒绝手工选 deposit。
export const MANUAL_PAY_METHOD_CODES = reactive([])
const SYSTEM_ONLY_PAY_METHODS = ['deposit']
export const manualPayMethodItems = () => {
  const codes = MANUAL_PAY_METHOD_CODES.length
    ? MANUAL_PAY_METHOD_CODES
    : Object.keys(PAY_METHOD).filter((code) => !SYSTEM_ONLY_PAY_METHODS.includes(code))
  return codes.map((value) => ({ value, label: PAY_METHOD[value] || value }))
}

// 平房只有月付（D1）
export const PAY_CYCLE = reactive({
  monthly: '月付',
})

/**
 * 用后端返回的枚举覆盖本地标签。
 * 纯文本表直接替换；带样式的表只换 label，保留前端的 color / type。
 */
// 性别：后端 domain/enums.GENDER 下发（key 是字符串 "1" / "2"，另有 unknown 的标签）。
// null = 未填（C-26：以前默认记成男）。这里只是首屏兜底
export const GENDER = reactive({ 1: '男', 2: '女', unknown: '未填' })
export const genderLabel = (gender) => GENDER[gender] || GENDER.unknown
export const genderOptions = () => [1, 2].map((value) => ({ label: GENDER[value], value }))

export function applyEnums(meta) {
  if (!meta) return
  if (meta.gender) Object.assign(GENDER, meta.gender)
  const mergeLabels = (target, source) => {
    if (!source) return
    for (const [code, label] of Object.entries(source)) {
      if (typeof target[code] === 'object' && target[code] !== null) target[code].label = label
      else target[code] = label
    }
  }
  const mergeStyled = (target, source, fallbackStyle) => {
    if (!source) return
    for (const [code, label] of Object.entries(source)) {
      if (target[code]) target[code].label = label
      else target[code] = { label, ...fallbackStyle }
    }
  }

  mergeStyled(ROOM_STATUS, meta.room_status, { color: 'var(--neutral)', type: 'info' })
  mergeStyled(LEASE_STATUS, meta.lease_status, { type: 'info' })
  mergeStyled(BILL_STATUS, meta.bill_status, { type: 'info' })
  mergeStyled(REPAIR_STATUS, meta.repair_status, { type: 'info' })
  mergeLabels(PAY_METHOD, meta.pay_method)
  if (Array.isArray(meta.manual_pay_methods)) MANUAL_PAY_METHOD_CODES.splice(0, MANUAL_PAY_METHOD_CODES.length, ...meta.manual_pay_methods)
  mergeLabels(PAY_CYCLE, meta.pay_cycle)
  mergeLabels(REPAIR_CATEGORY, meta.repair_category)
  mergeLabels(REPAIR_BEARER, meta.repair_bearer)
  // 费用行项目标签：字典 { code: label }，或 [{ code, label }] 列表
  const chargeSource = meta.charge_labels ?? meta.charge_items
  if (Array.isArray(chargeSource)) {
    for (const item of chargeSource) if (item?.code) CHARGE_LABEL[item.code] = item.label
  } else {
    mergeLabels(CHARGE_LABEL, chargeSource)
  }

  if (Array.isArray(meta.bill_kind)) {
    for (const kind of meta.bill_kind) BILL_TYPE[kind.code] = kind.label
    // 「能手工开哪些账单」也由后端定义，前端不再自己列一份白名单
    for (const key of Object.keys(MANUAL_BILL_TYPE)) delete MANUAL_BILL_TYPE[key]
    for (const kind of meta.bill_kind) {
      if (kind.manually_creatable) MANUAL_BILL_TYPE[kind.code] = kind.label
    }
  }
}

export function skippedBillsMessage(result) {
  const rows = result?.skipped || []
  const count = rows.length || result?.skipped_count
  if (!count) return ''
  const reasons = rows.map(row => `${row.lease_no || '合同'}（${row.reason || '已跳过'}）`)
  return `有 ${count} 份合同未出账，${reasons.join('，') || '请到账单管理核对'}`
}
