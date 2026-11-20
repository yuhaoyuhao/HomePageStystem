// 测试夹具：按后端 domain/occupancy.lease_actions 的结果给合同补上操作标志。
// 页面只读这三个标志，不自己列状态；夹具里要像真实接口一样带上它们。
export const withLeaseActions = (lease) => {
  const onSite = ['active', 'expiring', 'expired'].includes(lease.status)
  return { can_renew: onSite, can_checkout: onSite, can_cancel: lease.status === 'pending', ...lease }
}
