/**
 * 一条自检异常去哪儿处理：后端按条给出处理目标（targets，与 samples 一一对应），
 * 这里只负责拼成页面地址。系统设置的「数据自检」与工作台的异常提醒共用这一份，
 * 同一条异常在两处是同一个跳转按钮。
 *
 * 自检只报告、不改账（AGENTS.md）：这里只有「去看」，没有「去改」。
 */
export const issueLink = (target) => {
  if (target?.type === 'bill' && target.bill_no) return { label: '查看账单', to: { path: '/bills', query: { keyword: target.bill_no } } }
  if (target?.type === 'room' && target.room_id) return { label: '查看房间', to: `/rooms/${target.room_id}` }
  if (target?.type === 'lease' && target.lease_id) return { label: '查看合同', to: `/leases/${target.lease_id}` }
  if (target?.type === 'meter' && target.period) return { label: '去抄表页', to: { path: '/meters', query: { period: target.period } } }
  return null
}

/** 系统设置里「数据自检」页签的地址 */
export const INTEGRITY_PAGE = { path: '/system', query: { tab: 'integrity' } }
