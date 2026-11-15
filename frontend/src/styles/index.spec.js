import { readdirSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// 这个测试只读源码文本，不需要 DOM。按本文件位置定位仓库根，避免依赖 cwd。
const here = dirname(fileURLToPath(import.meta.url))
const root = resolve(here, '../..')

// 这些断言锁的是「已经踩过的坑」，不是样式偏好。
// 每条都对应一次真实回归：改的时候看不出来，上线后才会被用户看到。
const css = readFileSync(resolve(here, 'index.css'), 'utf8')

const rule = (selector) => {
  const i = css.indexOf(selector + ' {')
  if (i < 0) throw new Error(`找不到规则 ${selector}`)
  const start = css.indexOf('{', i)
  const end = css.indexOf('}', start)
  return css.slice(start + 1, end)
}

describe('全局样式契约', () => {
  it('概览条允许换行：格数会从 4 变到 8，硬撑一行会把长金额压成省略号', () => {
    // grid 的 auto-fit + minmax 天然换行，列数只由容器宽度决定，格数增加也撑不破
    expect(rule('.stat-strip')).toMatch(/grid-template-columns:\s*repeat\(auto-fit/)
  })

  it('概览格有最小宽度：8 格等分时每格放不下 ¥250,197,666.08', () => {
    expect(rule('.stat-strip')).toMatch(/minmax\(min\(9rem, 100%\), 1fr\)/)
  })

  it('概览条的分隔线不靠每格的左边框：窄带会换行，行首格子会多挂一条竖线', () => {
    // 竖线只在「每格一条边框」的写法下成立，nth-child(odd) 那种补丁在换行后必然错位。
    // 现在用「1px 间隙 + 容器底色」画线，任何列数都正确。
    expect(rule('.stat-strip')).toMatch(/gap:\s*1px/)
    expect(rule('.stat')).not.toMatch(/border-left/)
    expect(css).not.toMatch(/stat:nth-child/)
  })

  it('状态徽标不自带圆点：圆点归 StatusBadge 组件的 .status-marker，两处都画会出现两个点', () => {
    const badge = rule('.status-badge')
    expect(badge).not.toMatch(/::before/)
    expect(css).not.toMatch(/\.status-badge::before/)
  })

  it('表格表头允许换行：nowrap 会让表头撑宽表格，把最后一列挤出视口', () => {
    expect(rule('.business-th')).not.toMatch(/white-space:\s*nowrap/)
  })

  it('表格数字列右对齐：金额上下对不齐时表格就只剩一堆文字', () => {
    expect(css).toMatch(/\.business-td\.is-numeric\s*\{[^}]*text-align:\s*right/)
  })

  it('导航不靠横向滚动藏入口：被裁掉的导航项等于入口消失', () => {
    const layout = readFileSync(resolve(root, 'src/layout/MainLayout.vue'), 'utf8')
    // 侧栏改版后顶栏导航条没了，入口全在侧栏的 .sidebar-nav 里。
    // 原来这条断言切的是已不存在的 .topbar-nav，indexOf 返回 -1，
    // slice(-1, ...) 拿到空串，于是 expect('').not.toMatch(...) 恒真——护栏空转。
    const navStart = layout.indexOf('.sidebar-nav {')
    expect(navStart).toBeGreaterThan(-1)
    const nav = layout.slice(navStart, layout.indexOf('}', navStart))
    expect(nav).not.toMatch(/overflow-x:\s*auto/)
    // 工具区不能被挤走：两者抢空间时会叠在一起
    expect(layout).toMatch(/\.topbar-tools \{[^}]*flex:\s*0 0 auto/)
  })

  it('页面内容区宽度走令牌，不写死像素', () => {
    expect(css).toMatch(/--content-max-width:/)
  })

  it('最小字号不低于 12px：10~11px 的表头与徽标在桌面上已经看不清', () => {
    // 只查默认档。html.font-sm 是「紧凑模式」，用户主动选的，11.5px 是它的卖点，不算违规。
    const rootBlock = css.slice(css.indexOf(':root {'), css.indexOf('html.font-sm'))
    const sizes = [...rootBlock.matchAll(/--fs-(?:2xs|xs|sm|md|lg|section|title|kpi|hero|display):\s*([\d.]+)px/g)]
      .map((m) => Number(m[1]))
    expect(Math.min(...sizes)).toBeGreaterThanOrEqual(12)
  })

  it('字号四档覆盖全部字号令牌：漏掉一个，那个元素就永远不随适老字号变', () => {
    // --fs-display 曾经漏在缩放档外，92px 的工作台主数字在四档里恒定不变，
    // 而全站最大的元素反而是唯一不受控的。
    const rootBlock = css.slice(css.indexOf(':root {'), css.indexOf('html.font-sm'))
    const tokens = [...rootBlock.matchAll(/--fs-([a-z0-9-]+):/g)].map((m) => m[1])
    expect(tokens.length).toBeGreaterThan(0)
    for (const scale of ['font-sm', 'font-xl', 'font-max']) {
      const start = css.indexOf(`html.${scale} {`)
      expect(start).toBeGreaterThan(-1)
      const block = css.slice(start, css.indexOf('}', start))
      for (const name of tokens) {
        expect(block, `html.${scale} 缺少 --fs-${name}`).toContain(`--fs-${name}:`)
      }
    }
  })

  it('字号随档位递增：档位排错会让「特大」比默认还小', () => {
    const pick = (scale) => {
      const start = css.indexOf(scale === 'root' ? ':root {' : `html.${scale} {`)
      const block = css.slice(start, css.indexOf('}', start))
      return Number(block.match(/--fs-display:\s*([\d.]+)px/)[1])
    }
    const values = [pick('root'), pick('font-sm'), pick('font-xl'), pick('font-max')]
    expect(values[0]).toBeGreaterThan(values[1])
    expect(values[2]).toBeGreaterThan(values[0])
    expect(values[3]).toBeGreaterThan(values[2])
  })

  it('主数字是白底大字号，不用深色块抢注意力；全站不用渐变', () => {
    // 改版后不再有深色 centerpiece：一屏只留一个主数字，靠字号不靠底色
    expect(rule('.key-panel')).toMatch(/background:\s*var\(--card\)/)
    expect(rule('.key-panel')).not.toMatch(/gradient/)
    // 全局不允许有渐变：这套设计里没有「发光表面」这种东西
    expect(css).not.toMatch(/linear-gradient|radial-gradient/)
  })

  it('主面板的形态只有一份：工作台与报表页共用全局 .key-panel', () => {
    const dashboard = readFileSync(resolve(root, 'src/views/Dashboard.vue'), 'utf8')
    const reports = readFileSync(resolve(root, 'src/views/Reports.vue'), 'utf8')
    expect(dashboard).toMatch(/class="key-panel/)
    expect(reports).toMatch(/class="key-panel/)
    // 页面里不该再有自己抄一份的面板
    expect(dashboard).not.toMatch(/\.panel-key\s*\{/)
    expect(reports).not.toMatch(/\.panel-key\s*\{/)
  })

  it('窄屏下 数据条改用 flex：grid 固定两列时 5 个格子会排成 2+2+1，最后一格旁边空一块', () => {
    const css = readFileSync(resolve(root, 'src/styles/index.css'), 'utf8')
    const narrow = css.slice(css.indexOf('@media (max-width: 1100px)'))
    expect(narrow).toMatch(/\.stat-strip \{[^}]*display:\s*flex/)
    expect(narrow).toMatch(/\.stat \{[^}]*flex:\s*1 1 calc\(50% - \.5px\)/)
  })

  it('手机上导航是侧滑菜单，不是折行的导航条：10 个入口折三行像一堵字墙', () => {
    const layout = readFileSync(resolve(root, 'src/layout/MainLayout.vue'), 'utf8')
    // 平板（1023 以下）就收起侧栏：767 的窄屏规则在它之后，检查点放对断点
    const tablet = layout.slice(layout.indexOf('@media (max-width: 1023px)'))
    expect(tablet).toMatch(/\.app-sidebar \{[^}]*display:\s*none/)
    expect(tablet).toMatch(/\.topbar-menu-trigger \{[^}]*display:\s*inline-flex/)
    // 菜单按钮的基础规则必须在媒体查询之前：同特异性下后出现者生效，写反了手机上不显示
    expect(layout.indexOf('.topbar-menu-trigger { display: none')).toBeLessThan(layout.indexOf('@media (max-width: 767px)'))
    // 抽屉里的入口来自同一套页面清单，不另维护一份
    expect(layout).toMatch(/visiblePages\.value\.filter\(\(page\) => page\.group === group\.key\)/)
  })

  it('表格文本列不能是 nowrap：DataTable 给 td 带了 Tailwind 的 whitespace-nowrap，长文本会把整张表撑到几千 px', () => {
    // 右边的「操作」列要拖很久才点得到 —— 实测能撑到 11101px
    expect(css).toMatch(/\.business-td:not\(\.is-numeric\) \{[^}]*white-space:\s*normal/)
    // 数字列例外：金额折行会读成两行数
    expect(css).toMatch(/\.business-td\.is-numeric \{[^}]*white-space:\s*nowrap/)
  })

  it('窄带里的焦点环向内画：格子贴着容器边缘，向外画会被裁掉半截', () => {
    // 键盘用户 Tab 过去只看到两条短线，就不知道焦点落在哪一格了
    expect(css).toMatch(/\.stat-strip :focus-visible \{[^}]*outline-offset:\s*-3px/)
  })

  it('面板头右侧的操作区不能被标题挤扁：按钮会被压到两个字宽，文字竖排成两行', () => {
    expect(rule('.panel-header > :last-child')).toMatch(/flex-shrink:\s*0/)
  })

  it('媒体查询必须写在基础规则之后', () => {
    // 同特异性下只有后出现的规则生效。报表页 hero 的窄屏回退规则曾写在基础规则之前，
    // 被后面那行 color 整段压掉，浅底浅字等于看不见。
    const reports = readFileSync(resolve(root, 'src/views/Reports.vue'), 'utf8')
    const heroBase = reports.indexOf('.report-stat-value {')
    const heroMedia = reports.indexOf('@media (max-width: 767px) {')
    expect(heroBase).toBeGreaterThan(-1)
    expect(heroMedia).toBeGreaterThan(heroBase)
  })

  it('概览金额不允许靠 nowrap 溢出格子：相邻两格的数字会叠在一起', () => {
    const reports = readFileSync(resolve(root, 'src/views/Reports.vue'), 'utf8')
    const rule = reports.slice(reports.indexOf('.report-stats .report-stat-value {'), reports.indexOf('}', reports.indexOf('.report-stats .report-stat-value {')))
    expect(rule).toMatch(/white-space:\s*nowrap/)
    // 配套约束：窄带按列分配宽度（grid），列数写死，金额再长也不叠到隔壁格
    expect(reports).toMatch(/\.income-stats \{[^}]*grid-template-columns:/)
  })

  it('列方向的 flex 容器里，子项不能留 row 方向的 flex-basis', () => {
    // flex-basis 在 flex-direction: column 下作用于高度：
    // 租客页搜索框曾因此被撑成 240px 高，搜索框和筛选条之间出现一大片空白。
    const tenant = readFileSync(resolve(root, 'src/views/TenantList.vue'), 'utf8')
    const mobile = tenant.slice(tenant.indexOf('@media (max-width: 767px)'))
    expect(mobile).toMatch(/\.tenant-search-field \{[^}]*flex:\s*0 0 auto/)
  })

  it('收据是凭证也有品牌色，但必须跟系统主色一致：印出去的那张纸不能是另一个颜色', () => {
    const receipt = readFileSync(resolve(root, 'src/views/Receipt.vue'), 'utf8')
    const index = readFileSync(resolve(root, 'src/styles/index.css'), 'utf8')
    // 收据的品牌色就是系统主色本身，不写死某个值——主色一改，这里必须跟着改
    const primary = index.match(/--primary:\s*(#[0-9a-f]{6})/i)[1]
    expect(receipt).toMatch(new RegExp(`--rc-brand:\\s*${primary}`))
    expect(receipt).toMatch(new RegExp(`--rc-seal:\\s*${primary}`))
    // 旧的琥珀色板整套换掉
    expect(receipt).not.toMatch(/#b87c16/)
    expect(receipt).not.toMatch(/#8f6410/)
  })

  it('面板标题不拆词：中文标题被压窄会断成「可出 / 租」两行', () => {
    // 面板头是可换行的，标题不该被换行规则拆开；该折的是右侧信息，不是标题本身
    expect(rule('.panel-header')).toMatch(/flex-wrap:\s*wrap/)
    expect(rule('.panel-header h2')).toMatch(/white-space:\s*nowrap/)
  })

  it('院落平面复用全局面板头的形态，不自己抄一份', () => {
    const board = readFileSync(resolve(root, 'src/views/RoomBoard.vue'), 'utf8')
    expect(board).toMatch(/class="plan-head panel-header"/)
    // 差异用双类选择器压住全局，不靠「谁写在后面」的顺序碰运气
    expect(board).toMatch(/\.plan-head\.panel-header \{/)
  })

  it('grid 与 flex 子项要允许收缩：默认 min-width:auto 会把容器撑破', () => {
    // 主面板在 320px 下只有 238px 宽，grid 子项的最小宽度 241px 就撑破了
    const reports = readFileSync(resolve(root, 'src/views/Reports.vue'), 'utf8')
    expect(reports).toMatch(/\.report-hero > \* \{[^}]*min-width:\s*0/)
    // 平面图方块里的租金同理：flex 子项 nowrap 文本的完整宽度会把格子撑破
    const board = readFileSync(resolve(root, 'src/views/RoomBoard.vue'), 'utf8')
    expect(board).toMatch(/\.plan-room-rent \{[^}]*min-width:\s*0/)
  })

  it('空置方块显示月租，金额不许折行：折了会被读成两个数', () => {
    const board = readFileSync(resolve(root, 'src/views/RoomBoard.vue'), 'utf8')
    expect(board).toMatch(/\.plan-room-rent \{[^}]*white-space:\s*nowrap/)
    // 格子窄时按容器宽度缩，字号有 12px 下限，不靠省略号糊弄金额
    expect(board).toMatch(/\.plan-room-rent \{[^}]*font-size:\s*clamp\(var\(--fs-2xs\)/)
    // 「可出租」清单已并进方块，不再留一份副本
    expect(board).not.toMatch(/\.vacant-row/)
    expect(board).not.toMatch(/plan-vacant/)
  })

  it('空置方块点开直接进新签合同，在租房点开进房间详情', () => {
    const board = readFileSync(resolve(root, 'src/views/RoomBoard.vue'), 'utf8')
    expect(board).toMatch(/if \(room\.status === 'vacant'\) return rentThis\(room\)/)
    // 方块是按钮，读屏要读出它是什么、能干什么
    expect(board).toMatch(/:aria-label="roomAria\(room\)"/)
  })

  it('后台界面的行里不放着色方块图标：研究里 23 个后台界面一个都没有', () => {
    const css = readFileSync(resolve(root, 'src/styles/index.css'), 'utf8')
    // 这个类曾经是「KPI 卡与待办行共用的图标方块」，现在整类删掉了
    expect(css).not.toMatch(/\.app-icon-chip/)
    const board = readFileSync(resolve(root, 'src/views/Dashboard.vue'), 'utf8')
    expect(board).toMatch(/\.row-icon \{/)
    // 语义色还在（图标本身可以带状态色），只是不再铺底色方块
    expect(board).not.toMatch(/app-icon-chip/)
  })

  it('图表系列色板要能互相认出：图例上两块一样的色块等于没有图例', () => {
    const echarts = readFileSync(resolve(root, 'src/utils/echarts.js'), 'utf8')
    // --success 与 --primary 同值（都是 #2f5d50），不能拿它当第二色相
    expect(echarts).toMatch(/series: \[primary, info, muted\]/)
    const css = readFileSync(resolve(root, 'src/styles/index.css'), 'utf8')
    expect(css).toMatch(/--success-on-light: #266b2c/)
  })

  it('系统栏主题色跟顶栏走，不跟主色走：跟主色走会和页面顶栏断成两截', () => {
    const theme = readFileSync(resolve(root, 'src/utils/theme.js'), 'utf8')
    expect(theme).toMatch(/light:\s*'#ffffff'/)
    expect(theme).toMatch(/dark:\s*'#1b1a16'/)
    // index.html 的首屏脚本有一份同样的字面量，改一处必须同步另一处
    const html = readFileSync(resolve(root, 'index.html'), 'utf8')
    expect(html).toMatch(/name="theme-color" content="#ffffff"/)
    expect(html).toMatch(/'#1b1a16'/)
  })

  it('动效只用令牌：同一个悬停曾在五个页面写成 .14s / .15s / .16s 三种时长、两条曲线', () => {
    // 只查 <style> 与 .css：脚本里 ECharts 的 `animation: false` 不是 CSS 声明
    const sources = readdirSync(resolve(root, 'src'), { recursive: true })
      .filter((name) => /\.(vue|css)$/.test(name))
      .map((name) => {
        const text = readFileSync(resolve(root, 'src', name), 'utf8')
        const styles = name.endsWith('.css') ? text : [...text.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)].map((m) => m[1]).join('\n')
        return { name, styles }
      })
    const offenders = []
    for (const { name, styles } of sources) {
      // 曲线只在令牌定义处出现一次
      const curves = styles.replace(/--ease-[a-z-]+:\s*cubic-bezier\([^)]*\)/g, '')
      if (/cubic-bezier\(/.test(curves)) offenders.push(`${name}: 手写 cubic-bezier`)
      // 简写里的时长必须走 --dur-*；none 放行
      for (const [, prop, value] of styles.matchAll(/(?:^|[\s;{])(transition|animation):\s*([^;}]+)/g)) {
        if (!/^none\b/.test(value.trim()) && !value.includes('var(--dur-')) offenders.push(`${name}: ${prop}: ${value.trim()}`)
      }
    }
    expect(offenders).toEqual([])
    expect(css).toMatch(/--dur-fast:\s*120ms;\s*--dur-base:\s*200ms;\s*--dur-slow:\s*320ms/)
  })

  it('换页入场不带 fill：播完后主区不能留 transform，否则页面里的 sticky 与浮层定位会跟着变', () => {
    expect(rule('.route-enter')).toMatch(/animation:\s*app-route-in var\(--dur-base\) var\(--ease-out\)\s*;?\s*$/)
    // 简洁模式只淡入，不位移
    expect(css).toMatch(/html\.simple-mode \.route-enter \{ animation-name: app-fade; \}/)
  })
})
