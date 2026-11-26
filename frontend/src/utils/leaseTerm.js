/**
 * 租期月数 → 到期日。签约和续约用同一份算法（以前签约页两套、续约弹窗第三套，
 * 月末起租时三处算出来的到期日互相差一天）。
 *
 * 规则（后端没有定义这条，periods.py 只管账期年月；所以写在这里也写进界面 help）：
 *   1) 起租日恰是当月最后一天 → 到期日取目标月最后一天（整月租整月，不因短月少一天）
 *   2) 否则 → 目标月的同一天减一天；目标月没有这一天时先夹到月末（8-30 起租 6 个月 → 2027-02-27）
 */
export const TERM_OPTIONS = [
  { value: 3, label: '3 个月' }, { value: 6, label: '6 个月' },
  { value: 12, label: '12 个月' }, { value: 24, label: '24 个月' },
  { value: 0, label: '自定义（手动填到期日）' },
]

const pad = (n) => String(n).padStart(2, '0')

export function computeEndDate(start, months) {
  if (!start || !months) return ''
  const [y, m, d] = String(start).split('-').map(Number)
  if (!y || !m || !d) return ''
  const target = new Date(y, m - 1 + months, 1) // 目标月 1 号
  const ty = target.getFullYear(), tm = target.getMonth()
  const targetLast = new Date(ty, tm + 1, 0).getDate()
  if (d === new Date(y, m, 0).getDate()) return `${ty}-${pad(tm + 1)}-${pad(targetLast)}`
  const end = new Date(ty, tm, Math.min(d, targetLast))
  end.setDate(end.getDate() - 1)
  return `${end.getFullYear()}-${pad(end.getMonth() + 1)}-${pad(end.getDate())}`
}

