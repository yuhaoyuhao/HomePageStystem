import { reactive } from 'vue'

// ---------- 金额 ----------
export const money = (v, digits = 2) => {
  if (v === null || v === undefined || v === '') return '—'
  return '¥' + Number(v).toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

export const moneyShort = (v) => {
  if (v === null || v === undefined) return '—'
  const n = Number(v)
  if (Math.abs(n) >= 10000) return '¥' + (n / 10000).toFixed(1) + '万'
  return '¥' + n.toLocaleString('zh-CN', { maximumFractionDigits: 0 })
}

// ---------- 日期 ----------
// 本地时区日期（不能用 toISOString：那是 UTC，每天 0-8 点会返回"昨天"）
const pad2 = (n) => String(n).padStart(2, '0')
export const todayStr = () => {
  const d = new Date()
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`
}
export const periodStr = () => todayStr().slice(0, 7)

export const formatDate = (d) => (d ? String(d).slice(0, 10) : '—')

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
 * 传给 Element Plus 组件属性（:color）与内联 style 的语义色。
 * 值是 CSS 变量引用，因此跟随明暗主题；DESIGN.md 禁止在页面里硬编码十六进制。
 * 注意：ECharts 画在 canvas 上，认不了 var()，图表颜色请走 utils/echarts.js 的 chartTokens()。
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
// 颜色与 Element Plus 的 type 属于前端表现，后端不管。
// 改造前前后端各维护一份，后端加一个枚举值前端会静默显示原始 code。
export const ROOM_STATUS = reactive({
  vacant: { label: '空置', color: '#94a3b8', type: 'info' },
  booked: { label: '已预订', color: '#3b82f6', type: 'primary' },
  rented: { label: '在租', color: '#10b981', type: 'success' },
  repairing: { label: '维修中', color: '#f59e0b', type: 'warning' },
  disabled: { label: '停用', color: '#cbd5e1', type: 'info' },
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
  utility: '水电杂费',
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

// 综合账单（租金+水电合并为一条）与周期租金的类型展示
export const billTypeLabelOf = (row) => {
  const d = row.detail
  if (row.type === 'rent' && d && (Number(d.water) > 0 || Number(d.electric) > 0 || Number(d.gas) > 0)) {
    return '租金+水电'
  }
  if (row.type === 'rent' && d?.cycle_months > 1) return '周期租金'
  return BILL_TYPE[row.type] || row.type
}

export const PAY_METHOD = reactive({
  cash: '现金',
  wechat: '微信',
  alipay: '支付宝',
  bank: '银行转账',
})

export const PAY_CYCLE = reactive({
  monthly: '月付',
  quarterly: '季付',
  semiyearly: '半年付',
  yearly: '年付',
})

/**
 * 用后端返回的枚举覆盖本地标签。
 * 纯文本表直接替换；带样式的表只换 label，保留前端的 color / type。
 */
export function applyEnums(meta) {
  if (!meta) return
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

  mergeStyled(ROOM_STATUS, meta.room_status, { color: '#94a3b8', type: 'info' })
  mergeStyled(LEASE_STATUS, meta.lease_status, { type: 'info' })
  mergeStyled(BILL_STATUS, meta.bill_status, { type: 'info' })
  mergeStyled(REPAIR_STATUS, meta.repair_status, { type: 'info' })
  mergeLabels(PAY_METHOD, meta.pay_method)
  mergeLabels(PAY_CYCLE, meta.pay_cycle)
  mergeLabels(REPAIR_CATEGORY, meta.repair_category)
  mergeLabels(REPAIR_BEARER, meta.repair_bearer)

  if (Array.isArray(meta.bill_kind)) {
    for (const kind of meta.bill_kind) BILL_TYPE[kind.code] = kind.label
    // 「能手工开哪些账单」也由后端定义，前端不再自己列一份白名单
    for (const key of Object.keys(MANUAL_BILL_TYPE)) delete MANUAL_BILL_TYPE[key]
    for (const kind of meta.bill_kind) {
      if (kind.manually_creatable) MANUAL_BILL_TYPE[kind.code] = kind.label
    }
  }
}
