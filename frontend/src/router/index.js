import { createRouter, createWebHistory } from 'vue-router'
import { useUserStore } from '../stores/user'

const routes = [
  { path: '/login', name: 'login', component: () => import('../views/Login.vue'), meta: { title: '登录' } },
  {
    path: '/',
    component: () => import('../layout/MainLayout.vue'),
    redirect: '/dashboard',
    children: [
      { path: 'dashboard', name: 'dashboard', component: () => import('../views/Home.vue'), meta: { title: '工作台', icon: 'Odometer' } },
      { path: 'monthly', name: 'monthly', component: () => import('../views/MonthlyTasks.vue'), meta: { title: '本月要做的事', icon: 'ListChecks' } },
      { path: 'board', name: 'board', component: () => import('../views/RoomBoard.vue'), meta: { title: '房态看板', icon: 'Grid' } },
      { path: 'rooms', name: 'rooms', component: () => import('../views/RoomManage.vue'), meta: { title: '院落与房间', icon: 'OfficeBuilding' } },
      { path: 'rooms/:id', name: 'roomDetail', component: () => import('../views/RoomDetail.vue'), meta: { title: '房间详情' } },
      { path: 'tenants', name: 'tenants', component: () => import('../views/TenantList.vue'), meta: { title: '租客管理', icon: 'User' } },
      { path: 'leases', name: 'leases', component: () => import('../views/LeaseList.vue'), meta: { title: '合同管理', icon: 'Tickets' } },
      { path: 'leases/create', name: 'leaseCreate', component: () => import('../views/LeaseCreate.vue'), meta: { title: '新签合同' } },
      { path: 'leases/:id', name: 'leaseDetail', component: () => import('../views/LeaseDetail.vue'), meta: { title: '合同详情' } },
      { path: 'repairs', name: 'repairs', component: () => import('../views/RepairList.vue'), meta: { title: '报修工单', icon: 'Tools' } },
      { path: 'meters', name: 'meters', component: () => import('../views/MeterSheet.vue'), meta: { title: '抄表录入', icon: 'Stopwatch' } },
      { path: 'bills', name: 'bills', component: () => import('../views/BillList.vue'), meta: { title: '账单管理', icon: 'Wallet' } },
      { path: 'reports', name: 'reports', component: () => import('../views/Reports.vue'), meta: { title: '统计报表', icon: 'TrendCharts' } },
      { path: 'system', name: 'system', component: () => import('../views/System.vue'), meta: { title: '系统设置', icon: 'Setting', adminOnly: true } },
    ],
  },
  { path: '/receipt/:code', name: 'receipt', component: () => import('../views/Receipt.vue'), meta: { title: '电子收据' } },
  { path: '/:pathMatch(.*)*', redirect: '/dashboard' },
]

const router = createRouter({
  history: createWebHistory(), routes,
  scrollBehavior: (to, from, savedPosition) => savedPosition || (to.path !== from.path ? { left: 0, top: 0 } : undefined),
})

/** 登录守卫。单独导出是为了能直接测它——注册进 router 之后就只能靠真导航间接覆盖。 */
export const authGuard = (to) => {
  if (to.path.startsWith('/receipt/')) return true // 收据页免登录(租客打开分享链接)
  // 登录态只从 store 读，不再自己解 localStorage（那份状态归 stores/user.js 持有）
  const user = useUserStore()
  // 带上来源：未登录直接深链访问时，重新登录后能回到原来那一页，
  // 而不是一律丢到工作台（正在填的表单、筛选条件全丢）
  if (to.name !== 'login' && !user.isLoggedIn) return { name: 'login', query: { redirect: to.fullPath } }
  if (to.name === 'login' && user.isLoggedIn) return { name: 'dashboard' }
  if (to.meta.adminOnly && !user.isAdmin) return { name: 'dashboard' }
  document.title = to.meta.title ? `${to.meta.title} · 院落经营台` : '院落经营台'
}

router.beforeEach(authGuard)

export default router
