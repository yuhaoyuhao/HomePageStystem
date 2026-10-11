/**
 * 命令面板的命令集与匹配算法。
 *
 * 单独抽出来而不是写在组件里，有两个原因：
 *   1. 匹配算法是纯函数，可以直接测 —— 组件里就没法脱离 DOM 测排序了；
 *   2. 命令集是数据，不是 UI。新增页面时只改这里，组件不用动；
 *      与 router 的一致性由 commands.spec.js 的双向断言守住。
 */

/** 页面分组：与侧栏的分组标题一一对应，避免「面板里的分组」和「侧栏里的分组」各写一套 */
export const NAV_GROUPS = [
  { key: 'overview', name: '总览' },
  { key: 'housing', name: '房源与客源' },
  { key: 'ops', name: '抄表记账' },
  { key: 'biz', name: '经营' },
]

/**
 * 页面清单。path / title / icon 与 router/index.js 保持一致。
 * group 决定它落在哪个分组下；adminOnly 的项在非管理员面前不出现。
 */
export const PAGES = [
  { id: 'nav-dashboard', path: '/dashboard', title: '工作台', group: 'overview', icon: 'i-lucide-layout-dashboard', keywords: ['gongzuotai', 'dashboard', 'home', '首页', '概览'], default: true },
  { id: 'nav-monthly', path: '/monthly', title: '本月要做的事', group: 'overview', icon: 'i-lucide-list-checks', keywords: ['benyue', 'monthly', '待办', '抄表', '出账', '收租', '收房租'] },
  { id: 'nav-board', path: '/board', title: '房态看板', group: 'housing', icon: 'i-lucide-layout-grid', keywords: ['fangtai', 'board', '房间', '房态'] },
  { id: 'nav-rooms', path: '/rooms', title: '院落与房间', group: 'housing', icon: 'i-lucide-house', keywords: ['yuanluo', 'rooms', '房间列表'] },
  { id: 'nav-tenants', path: '/tenants', title: '租客管理', group: 'housing', icon: 'i-lucide-user-round', keywords: ['zuke', 'tenants', '住户'] },
  { id: 'nav-leases', path: '/leases', title: '合同管理', group: 'housing', icon: 'i-lucide-scroll-text', keywords: ['hetong', 'leases', '合同'] },
  { id: 'nav-repairs', path: '/repairs', title: '报修工单', group: 'housing', icon: 'i-lucide-wrench', keywords: ['baoxiu', 'repairs', '维修', '工单'] },
  { id: 'nav-meters', path: '/meters', title: '抄表录入', group: 'ops', icon: 'i-lucide-clipboard-check', keywords: ['chaobiao', 'meters', '水电表'] },
  { id: 'nav-bills', path: '/bills', title: '账单管理', group: 'ops', icon: 'i-lucide-wallet', keywords: ['zhangdan', 'bills', '账单', '欠费'] },
  // 「欠费」挂在账单下而不是独立命令：房管员找逾期账单时打的是这个词
  { id: 'nav-reports', path: '/reports', title: '统计报表', group: 'biz', icon: 'i-lucide-chart-no-axes-combined', keywords: ['baobiao', 'reports', '报表', '收入'] },
  { id: 'nav-system', path: '/system', title: '系统设置', group: 'biz', icon: 'i-lucide-settings', adminOnly: true, keywords: ['xitong', 'system', '设置', '用户管理'] },
]

/**
 * 模糊匹配。
 *
 * 不是真正的模糊匹配（不需要拼音串），而是「标题/副标题/关键词任一命中」。
 * 返回分值而非布尔，是为了让「标题命中」排在「关键词命中」前面 ——
 * 搜「账单」时《账单管理》应该排在《统计报表（关键词含账单）》之前。
 * 返回 0 表示不命中。
 */
export function fuzzyMatch(query, title, hint, keywords) {
  const q = query.toLowerCase().trim()
  if (!q) return 1
  const t = (title || '').toLowerCase()
  const h = (hint || '').toLowerCase()
  if (t === q) return 100
  if (t.startsWith(q)) return 80
  if (t.includes(q)) return 60
  if (h.includes(q)) return 40
  if ((keywords || []).some((k) => k.toLowerCase().includes(q))) return 20
  return 0
}

/**
 * 把页面清单编译成命令对象。
 *
 * @param {Array} pages   页面清单（PAGES）
 * @param {Array} groups  分组定义（NAV_GROUPS）
 * @param {object} [ctx]  运行时上下文；传 { router, userStore } 时按用户角色过滤。
 *   不传则只按 p.adminOnly 静态过滤 —— 纯函数测试走的就是这条路径。
 * @returns {Array} 命令对象数组
 *
 * 管理员专属项对非管理员直接剔除 —— 系统设置里的用户管理、参数配置不该出现在
 * 房管员的命令面板里，给了他也打不开，只会让他以为自己漏了什么。
 */
export function buildNavCommands(pages, groups, ctx) {
  const nameOf = new Map(groups.map((g) => [g.key, g.name]))
  const isAdmin = ctx?.userStore?.isAdmin
  return pages
    // 角色未知时（测试/预取）保留 adminOnly 项，避免菜单在登录前就空掉一块
    .filter((p) => !p.adminOnly || isAdmin === undefined || isAdmin)
    .map((p) => ({
      id: p.id,
      group: nameOf.get(p.group) || '其它',
      title: p.title,
      hint: p.path,
      icon: p.icon,
      keywords: p.keywords,
      default: !!p.default,
      run: (router) => router.push(p.path),
    }))
}
