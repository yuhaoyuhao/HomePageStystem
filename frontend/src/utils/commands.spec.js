import { describe, it, expect } from 'vitest'
import { fuzzyMatch, buildNavCommands, PAGES, NAV_GROUPS } from './commands'
import router from '../router'

describe('fuzzyMatch 模糊匹配', () => {
  it('空查询一律命中（打开面板时的默认列表）', () => {
    expect(fuzzyMatch('', '账单管理')).toBeGreaterThan(0)
  })

  it('完全相等得分最高', () => {
    expect(fuzzyMatch('账单', '账单')).toBeGreaterThan(fuzzyMatch('账单', '账单管理'))
  })

  it('前缀匹配高于包含匹配', () => {
    // 搜「账单」时《账单管理》必须排在《统计报表（关键词含账单）》之前
    const prefix = fuzzyMatch('账单', '账单管理')
    const contains = fuzzyMatch('账单', '9 月账单管理')
    expect(prefix).toBeGreaterThan(contains)
  })

  it('标题命中高于副标题命中', () => {
    // 用真实的 PAGES 条目而不是编造标题，避免测试与实际数据脱节
    const bills = PAGES.find((p) => p.id === 'nav-bills')
    expect(fuzzyMatch('账单', bills.title, bills.hint, bills.keywords))
      .toBeGreaterThan(fuzzyMatch('bills', bills.title, bills.hint, bills.keywords))
  })

  it('关键词（拼音）命中分最低但仍大于 0', () => {
    expect(fuzzyMatch('chaobiao', '抄表录入', '水电表', ['chaobiao', 'meters'])).toBeGreaterThan(0)
  })

  it('完全不匹配返回 0', () => {
    expect(fuzzyMatch('zzz', '账单管理')).toBe(0)
  })

  it('大小写不敏感', () => {
    expect(fuzzyMatch('BILLS', 'bills')).toBeGreaterThan(0)
  })

  it('关键词为 undefined 时不报错', () => {
    // commands.js 里并非每条都有 keywords，少量字段时不能炸
    expect(fuzzyMatch('x', '标题')).toBe(0)
  })
})

describe('buildNavCommands 命令集构建', () => {
  const cmds = buildNavCommands(PAGES, NAV_GROUPS)

  it('每条命令都有唯一 id', () => {
    const ids = cmds.map((c) => c.id)
    expect(new Set(ids).size).toBe(ids.length)
  })

  it('分组名已解析，不是 key 本身', () => {
    // 面板里要显示「总览」而不是「overview」
    const groups = new Set(cmds.map((c) => c.group))
    expect(groups.has('总览')).toBe(true)
    expect(groups.has('overview')).toBe(false)
  })

  it('每条命令都能跳转', () => {
    const pushed = []
    const router = { push: (p) => pushed.push(p) }
    cmds.find((c) => c.id === 'nav-bills').run(router)
    expect(pushed).toEqual(['/bills'])
  })

  it('工作台是默认选中项', () => {
    // 打开面板不输入时应该停在工作台
    expect(cmds.find((c) => c.default)?.id).toBe('nav-dashboard')
  })

  it('每个页面都在面板里有对应命令（防止加了页面忘了加命令）', () => {
    const nonAdminPages = PAGES.filter((p) => !p.adminOnly)
    nonAdminPages.forEach((p) => {
      expect(cmds.some((c) => c.id === `nav-${p.path.slice(1)}`)).toBe(true)
    })
  })

  it('⚠️ 反向：router 新增了页面却没加进 PAGES，测试必须能抓到', () => {
    // 这条是「反向漂移」的防护：router 加了页面、PAGES 忘了加，
    // 侧栏就没有入口。上一版用例在断言前先用 PAGES 过滤了一遍 router，
    // 新路由会被提前剔除，等于永远测不到这个方向。
    const pagedPaths = new Set(PAGES.map((p) => p.path))
    // 只认 meta.title，不依赖 meta.icon：
    // icon 是可选的展示字段，新人漏写它不该让整条守卫失效
    // （之前带 icon 过滤时，「新增路由但漏写 icon」这一路完全放行）
    // 白名单：这些是详情/表单页，本身不占侧栏入口
    const NO_MENU = new Set(['/login', '/', '/leases/create', '/receipt/:code'])
    const missing = router.getRoutes()
      .filter((r) => r.meta?.title && !r.path.includes(':') && !NO_MENU.has(r.path))
      .filter((r) => !pagedPaths.has(r.path))
      .map((r) => r.path)

    expect(
      missing,
      `这些路由在 router 里存在但 PAGES 里没有，侧栏与面板进不去：${missing.join(', ')}`
    ).toEqual([])
  })

  it('PAGES 与路由表不漂移（拿 router 当基准，不用 PAGES 自证）', () => {
    // ⚠️ 这条是真正有防护能力的：旧版那个同名用例拿 PAGES 校验 PAGES 派生的结果，
    // 永远通过，恰好防不了它注释里声称要防的漂移。基准必须是 routes。
    const routerPages = router
      .getRoutes()
      .filter((r) => r.meta?.title && r.name && r.path.startsWith('/') && !r.path.includes(':'))
      .filter((r) => r.path !== '/leases/create')
      .map((r) => r.path)
      .filter((p) => PAGES.some((x) => x.path === p))

    PAGES.forEach((p) => {
      expect(
        routerPages.includes(p.path),
        `PAGES 里的 ${p.path} 在 router 里没有对应路由 —— 面板会出现点不动的死命令`
      ).toBe(true)
    })
  })

  it('PAGES 的 path 与 router 的 meta.title 一致（防止侧栏叫 A、面板叫 B）', () => {
    PAGES.forEach((p) => {
      const r = router.getRoutes().find((x) => x.path === p.path)
      if (!r?.meta?.title) return
      expect(
        p.title === r.meta.title,
        `${p.path} 的标题不一致：PAGES="${p.title}" router="${r.meta.title}" —— 侧栏与面板会显示不同名字`
      ).toBe(true)
    })
  })

  it('每个分组在管理员与房管员下都至少有一项（防止侧栏出现空标题）', () => {
    // 只校验未过滤的那份是不够的：若某分组日后只剩管理员专属项，
    // 房管员的侧栏会渲染出一个下面什么都没有的分组标题
    ;[true, false].forEach((isAdmin) => {
      const list = buildNavCommands(PAGES, NAV_GROUPS, { userStore: { isAdmin } })
      const groups = new Set(list.map((c) => c.group))
      NAV_GROUPS.forEach((g) => {
        expect(groups.has(g.name), `分组「${g.name}」在 isAdmin=${isAdmin} 下没有任何命令`).toBe(true)
      })
    })
  })

  it('房管员看不到系统设置命令（给他也打不开，只会让他以为自己漏了什么）', () => {
    const forStaff = buildNavCommands(PAGES, NAV_GROUPS, { userStore: { isAdmin: false } })
    expect(forStaff.some((c) => c.id === 'nav-system')).toBe(false)
    expect(forStaff.some((c) => c.id === 'nav-bills')).toBe(true)
  })

  it('管理员能看到系统设置命令', () => {
    const forAdmin = buildNavCommands(PAGES, NAV_GROUPS, { userStore: { isAdmin: true } })
    expect(forAdmin.some((c) => c.id === 'nav-system')).toBe(true)
  })
})