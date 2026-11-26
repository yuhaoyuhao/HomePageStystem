import request, { signFileUrl } from './request'

export { signFileUrl }

// ---------- 元数据 ----------
// 枚举的中文标签以后端为准，前端只负责颜色与样式（见 utils/format.js 的 applyEnums）
export const listEnums = (config) => request.get('/meta/enums', config)

// ---------- 认证 ----------
export const login = (data, config) => request.post('/auth/login', data, config)
export const changePassword = (data, config) => request.put('/auth/password', data, config)
// 登出即服务端吊销：后端递增令牌版本，这个账号所有已签发令牌（含其他设备）全部失效。
// token 由调用方显式传入——store 先清本地再调用，拦截器已无从取到它。
export const logout = (token) =>
  request.post('/auth/logout', {}, {
    silent: true,
    skipSessionHandling: true,
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
  })

// ---------- 院落 ----------
export const listCourtyards = (config) => request.get('/courtyards', config)
export const createCourtyard = (data) => request.post('/courtyards', data)
export const updateCourtyard = (id, data) => request.put(`/courtyards/${id}`, data)
export const updateCourtyardLayout = (id, layout) => request.put(`/courtyards/${id}/layout`, { layout })
export const deleteCourtyard = (id) => request.delete(`/courtyards/${id}`)

// ---------- 房间 ----------
export const listRooms = (params, config) => request.get('/rooms', { ...config, params })
export const getRoomBoard = () => request.get('/rooms/board')
export const createRoom = (data) => request.post('/rooms', data)
export const updateRoom = (id, data) => request.put(`/rooms/${id}`, data)
export const deleteRoom = (id) => request.delete(`/rooms/${id}`)
export const setRoomStatus = (id, status) => request.put(`/rooms/${id}/status`, { status })
export const getRoomDetail = (id) => request.get(`/rooms/${id}/detail`)

// ---------- 租客 ----------
export const listTenants = (params, config) => request.get('/tenants', { ...config, params })
export const getTenant = (id, reveal) => request.get(`/tenants/${id}`, { params: reveal ? { reveal: 1 } : undefined })
export const createTenant = (data) => request.post('/tenants', data)
export const updateTenant = (id, data) => request.put(`/tenants/${id}`, data)
export const deleteTenant = (id) => request.delete(`/tenants/${id}`)
export const setBlacklist = (id, data) => request.put(`/tenants/${id}/blacklist`, data)

// ---------- 合同 ----------
export const listLeases = (params, config) => request.get('/leases', { ...config, params })
export const getLease = (id) => request.get(`/leases/${id}`)
export const createLease = (data) => request.post('/leases', data)
export const renewLease = (id, data) => request.post(`/leases/${id}/renew`, data)
// 只改入住人数 { adults?, children? }（至少给一个）；已退租合同后端拒绝（lease_terminated_no_edit）
export const updateLease = (id, data) => request.patch(`/leases/${id}`, data)
export const checkoutLease = (id, data) => request.post(`/leases/${id}/checkout`, data)
// 退租预览（D3）：同一 body，dry_run 只算不落库；silent 由弹窗自己给中文提示，预览失败不弹红字
export const previewCheckout = (id, data) => request.post(`/leases/${id}/checkout`, data, { params: { dry_run: true }, silent: true })
// 只对待生效合同：作废未收押金单、已收押金转全额退还单、终止合同并释放房间
export const cancelLease = (id) => request.post(`/leases/${id}/cancel`)

// ---------- 抄表 ----------
export const getMeterSheet = (params) => request.get('/meter-readings/sheet', { params })
export const batchMeter = (data) => request.post('/meter-readings/batch', data)

// ---------- 水费（按人每月计） ----------
export const listWaterCharges = (params) => request.get('/water-charges', { params })
// items 每条二选一：{ lease_id, adults, children } 或 { lease_id, amount }；返回 { saved, errors:[{lease_id,message,code}] }
export const batchWaterCharges = (data) => request.post('/water-charges/batch', data)
export const deleteWaterCharge = (id) => request.delete(`/water-charges/${id}`)

// ---------- 账单 / 收款 ----------
export const generateBills = (period) => request.post('/bills/generate', { period })
export const listBills = (params, config) => request.get('/bills', { ...config, params })
// 账单页月柱：近 N 个账期的应收 / 实收，一次拿完，不在前端循环请求
export const getPeriodSummary = (params, config) => request.get('/bills/period-summary', { ...config, params })
export const getBill = (id) => request.get(`/bills/${id}`)
export const createBill = (data) => request.post('/bills', data)
export const updateBill = (id, data) => request.put(`/bills/${id}`, data)
export const voidBill = (id) => request.post(`/bills/${id}/void`)
export const payBill = (id, data) => request.post(`/bills/${id}/pay`, data)
export const refundBill = (id, data) => request.post(`/bills/${id}/refund`, data)
// 普通账单退款必须绑定原收款流水；服务器按管理员选择恢复待收或同步减免，
// 采用与收款相同的幂等/行锁规则，前端只负责传递来源与表现选择。
export const refundPayment = (billId, paymentId, data) => request.post(`/bills/${billId}/payments/${paymentId}/refund`, data)
export const createReceipt = (id, paymentId) => request.post(`/bills/${id}/receipt`, paymentId ? { payment_id: paymentId } : {})
export const revokeReceipt = (code, data = {}) => request.post(`/receipts/${code}/revoke`, data)
export const reissueReceipt = (id, data = {}) => request.post(`/bills/${id}/receipt/reissue`, data)
export const reissueReceiptByCode = (code, data = {}) => request.post(`/receipts/${code}/reissue`, data)
export const listReceiptStatus = (id, paymentId) => request.get(`/bills/${id}/receipts`, { params: paymentId ? { payment_id: paymentId } : undefined })
export const getPublicReceipt = (code) => request.get(`/public/receipts/${code}`, { silent: true, skipAuth: true })
// 导出走 axios blob（带 Authorization 头）；window.open 裸 URL 会 401。
// 截断要看得见：后端导出超过阈值时只给前 N 条，并在响应头里回 X-Total-Count /
// X-Exported-Count。响应拦截器只把 body 交出来、头就丢了，所以这里用 transformResponse
// 把两个计数截下来，连同 blob 一起交回；调用点据此提示「只导出了一部分」。
// 默认的 transformResponse 一并保留，不改变原有的解析行为。
export const exportBills = async (params) => {
  const counts = { totalCount: 0, exportedCount: 0 }
  const blob = await request.get('/bills/export', {
    params: { ...(params || {}), _t: Date.now() },
    responseType: 'blob',
    transformResponse: [
      ...(request.defaults.transformResponse || []),
      (data, headers) => {
        counts.totalCount = Number(headers?.get?.('X-Total-Count')) || 0
        counts.exportedCount = Number(headers?.get?.('X-Exported-Count')) || 0
        return data
      },
    ],
  })
  return { blob, totalCount: counts.totalCount, exportedCount: counts.exportedCount }
}

// ---------- 报修工单 ----------
export const listRepairs = (params, config) => request.get('/repairs', { ...config, params })
export const createRepair = (data) => request.post('/repairs', data)
export const updateRepair = (id, data) => request.put(`/repairs/${id}`, data)
export const deleteRepair = (id) => request.delete(`/repairs/${id}`)

// ---------- 工作台 / 报表 ----------
export const getDashboardStats = (params = {}) => request.get('/dashboard/stats', { params })
// 「本月要做的事」：{ period, rows: [{ room_id, room_no, tenant_name, missing:['electric'|'water'], locked, bill:{id,status,remaining,...}|null }] }
export const getMonthlyTasks = (params = {}, config) => request.get('/dashboard/monthly-tasks', { ...config, params })
export const exportIncomeReport = (params) => request.get('/reports/income/export', { params: { ...params, _t: Date.now() }, responseType: 'blob' })
export const getIncomeReport = (params) => request.get('/reports/income', { params })
export const getOccupancyReport = (params) => request.get('/reports/occupancy', { params })
export const getVacancyReport = (params) => request.get('/reports/vacancy', { params })
export const getCostReport = (params) => request.get('/reports/cost', { params })
export const getDepositReport = () => request.get('/reports/deposit')

// ---------- 系统 ----------
export const listUsers = () => request.get('/users')
export const createUser = (data) => request.post('/users', data)
export const updateUser = (id, data) => request.put(`/users/${id}`, data)
export const resetUserPassword = (id, data) => request.put(`/users/${id}/reset-password`, data)
export const unlockUser = (id) => request.put(`/users/${id}/unlock`)
export const deleteUser = (id) => request.delete(`/users/${id}`)
export const listLogs = (params, config) => request.get('/logs', { ...config, params })
export const listLogModules = () => request.get('/logs/modules')
export const getConfig = (config) => request.get('/config', config)
export const updateConfig = (data) => request.put('/config', data)
export const uploadFile = (formData) => request.post('/uploads', formData)
export const getSystemInvariants = (params) => request.get('/system/invariants', { params })
// 为在租合同补开电费押金：dryRun=true 只预览，false 实际开单（幂等，不重复开）
export const fixRoomStatus = (roomId) => request.post('/system/invariants/room-status/fix', null, { params: { room_id: roomId } })
export const backfillElectricDeposit =(dryRun) => request.post('/system/electric-deposit-backfill', null, { params: { dry_run: dryRun } })

// ---------- 数据导入（仅管理员） ----------
export const downloadImportTemplate = () => request.get('/imports/template', { responseType: 'blob' })
export const importPreview = (kind, file) => {
  const fd = new FormData()
  fd.append('file', file)
  fd.append('dry_run', 'true')
  return request.post(`/imports/${kind}`, fd, { headers: { 'Content-Type': 'multipart/form-data' } })
}
export const importCommit = (kind, file) => {
  const fd = new FormData()
  fd.append('file', file)
  fd.append('dry_run', 'false')
  return request.post(`/imports/${kind}`, fd, { headers: { 'Content-Type': 'multipart/form-data' } })
}
