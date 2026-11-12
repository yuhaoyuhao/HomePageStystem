/**
 * 对比度体检：把 index.css 的令牌读出来，算出所有「文字色 on 背景色」组合，
 * 找出低于 WCAG AA 的组合。半透明色（--*-soft / --line / --border）先与底色合成。
 *
 * 已挂进 npm run build，CI 也会跑到（见 package.json 的 check:contrast）。
 * 用法：node scripts/check-contrast.mjs [--verbose]
 */
import { readFileSync } from 'node:fs'

const css = readFileSync(new URL('../src/styles/index.css', import.meta.url), 'utf8')

function block(selector) {
  const i = css.indexOf(selector)
  if (i < 0) throw new Error(`找不到 ${selector}`)
  const start = css.indexOf('{', i)
  let depth = 0
  for (let j = start; j < css.length; j++) {
    if (css[j] === '{') depth++
    else if (css[j] === '}' && --depth === 0) return css.slice(start + 1, j)
  }
  throw new Error(`${selector} 未闭合`)
}

/** 取一个主题块里的自定义属性，支持 var() 引用同块内其它令牌 */
function tokens(selector) {
  const body = block(selector)
  const raw = {}
  for (const m of body.matchAll(/(--[a-z0-9-]+)\s*:\s*([^;]+);/gi)) raw[m[1]] = m[2].trim()
  const resolve = (v, depth = 0) => {
    if (depth > 6) return v
    return v.replace(/var\((--[a-z0-9-]+)\)/gi, (_, name) => (raw[name] ? resolve(raw[name], depth + 1) : 'transparent'))
  }
  const out = {}
  for (const [k, v] of Object.entries(raw)) out[k] = resolve(v)
  return out
}

function parse(color) {
  let c = color.trim()
  const rgba = c.match(/^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)(?:[\s,/]+([\d.%]+))?\s*\)$/i)
  if (rgba) return { r: +rgba[1], g: +rgba[2], b: +rgba[3], a: rgba[4] == null ? 1 : rgba[4].endsWith('%') ? parseFloat(rgba[4]) / 100 : +rgba[4] }
  const hex = c.match(/^#([0-9a-f]{3,8})$/i)
  if (hex) {
    let h = hex[1]
    if (h.length === 3) h = [...h].map(x => x + x).join('')
    const r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16)
    const a = h.length === 8 ? parseInt(h.slice(6, 8), 16) / 255 : 1
    return { r, g, b, a }
  }
  const rgb = c.match(/^rgb\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)\s*\)$/i)
  if (rgb) return { r: +rgb[1], g: +rgb[2], b: +rgb[3], a: 1 }
  return null
}

/** 半透明前景与底色合成 */
function over(fg, bg) {
  return { r: fg.r * fg.a + bg.r * (1 - fg.a), g: fg.g * fg.a + bg.g * (1 - fg.a), b: fg.b * fg.a + bg.b * (1 - fg.a), a: 1 }
}

function lum({ r, g, b }) {
  const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4) }
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
}

function ratio(fgRaw, bgRaw, pageBgRaw) {
  const bg = parse(bgRaw)
  if (!bg) return null
  let fg = parse(fgRaw)
  if (!fg) return null
  // 半透明背景要叠在「该主题的实际页面底」上，不是叠在白色上。
  // 叠白色是浅色主题下的近似；暗色主题下会把深色底当成白底，算出「浅字压暗底 = 1.0:1」这种物理上不可能的结果。
  const page = parse(pageBgRaw) || parse('#ffffff')
  const base = bg.a < 1 ? over(bg, page) : bg
  if (fg.a < 1) fg = over(fg, base)
  const l1 = lum(fg), l2 = lum(base)
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)
}

const BACKGROUNDS = [
  ['--bg', '页面'], ['--card', '卡片'], ['--fill', '内嵌'], ['--fill-hover', '内嵌悬停'],
  ['--table-header', '表头'], ['--success-soft', '已收底'], ['--warning-soft', '临期底'],
  ['--danger-soft', '异常底'], ['--info-soft', '预订底'], ['--primary-light', '主色底'],
]

// 只检查代码里真实会出现的搭配。
// 徽标是「同色系配对」（status-success = success 字 + success-soft 底），不是任意交叉组合；
// 笛卡尔积会把「红字配绿底」这种根本不存在的组合算进来，然后诱导你去调错色。
// 每一行都对应 index.css 或组件里的一条真实规则。
const PAIRS = [
  ['--text-title', '--card', '卡片上的标题', 4.5],
  ['--text-title', '--bg', '页面上的标题', 4.5],
  ['--text-body', '--card', '卡片上的正文', 4.5],
  ['--text-body', '--bg', '页面上的正文', 4.5],
  ['--text-body', '--fill', '内嵌面上的正文', 4.5],
  ['--text-body', '--fill-hover', '内嵌悬停的正文', 4.5],
  ['--text-secondary', '--card', '卡片上的次要文字', 4.5],
  ['--text-secondary', '--fill', '内嵌面上的次要文字', 4.5],
  ['--text-muted', '--card', '卡片上的弱化文字', 4.5],
  ['--text-muted', '--bg', '页面上的弱化文字', 4.5],
  ['--text-muted', '--fill', '中性徽标：muted 字 + fill 底', 4.5],
  ['--text-muted', '--fill-hover', '内嵌悬停的弱化文字', 4.5],
  ['--text-muted', '--table-header', '表头里的弱化文字', 4.5],
  // --primary 只做填充与描边，不再当文字色（文字一律 --primary-ink）；
  // 填充色上的文字由文件末尾 on-primary on primary 那条把关。
  ['--primary-ink', '--primary-light', '已应用筛选：primary-ink 字 + primary-light 底', 4.5],
  ['--success', '--success-soft', '已收徽标：success 字 + success-soft 底', 4.5],
  ['--warning', '--warning-soft', '临期徽标：warning 字 + warning-soft 底', 4.5],
  ['--danger', '--danger-soft', '异常徽标：danger 字 + danger-soft 底', 4.5],
  ['--info', '--info-soft', '预订徽标：info 字 + info-soft 底', 4.5],
  ['--success', '--card', '金额已收色', 4.5],
  ['--danger', '--card', '金额异常色', 4.5],
  ['--warning', '--card', '临期文字', 4.5],
  ['--neutral', '--card', '中性文字', 4.5],
  ['--neutral', '--fill', '中性徽标：neutral 字 + fill 底', 4.5],
  // 这里刻意不检查 ['--card','--primary']：静态脚本只能看令牌组合，看不出代码里有没有真这么配。
  // 项目里两处「反白文字」已改用 --on-primary，组合不复存在，留着这条只会永远误报。
  // 压 --primary 的文字由 --on-primary on --primary 那条把关（浅色 5.04:1 / 暗色 5.46:1）。
  // 焦点环有 outline-offset，间隙露出的是元素所在表面，所以按最深的一档表面算，不能只看 card
  ['--primary-ink', '--fill-hover', '焦点环落在最深表面（--fill-hover）', 3],
  // 侧栏选中项：白底 + 一条边线，边线就是「我在哪个页面」的唯一图形指示。
  // 原来的 --border 在白底上只有 1.24:1，读不出来，所以改用 --text-muted（5.36:1）。
  // WCAG 1.4.11 要求这类非文字状态指示达到 3:1。
  ['--text-muted', '--card', '侧栏选中项边线（白底上的状态指示）', 3],
  // 侧栏行动卡：墨绿底 + 白字。行动卡是主色底，主色上的文字必须过正文对比度。
  ['--on-primary', '--primary', '行动卡白字 + 墨绿底', 4.5],
  // 合同纸：纸面底色与纸面文字是另一套色，不跟卡片走
  ['--paper-ink', '--paper-bg', '合同纸正文', 4.5],
  ['--paper-muted', '--paper-bg', '合同纸辅助文字', 4.5],
]

let bad = 0, checked = 0
const verbose = process.argv.includes('--verbose')
for (const [selector, label] of [[':root', '浅色'], ['html.dark', '暗色']]) {
  const t = tokens(selector)
  const rows = []
  for (const [fname, bname, desc, min] of PAIRS) {
    if (!t[fname] || !t[bname]) continue
    const v = ratio(t[fname], t[bname], t['--bg'])
    if (v == null) continue
    checked++
    if (v < min) { rows.push(`  ✗ ${desc}：${v.toFixed(2)}:1 < ${min}:1`); bad++ }
    else if (verbose) rows.push(`  ✓ ${desc}：${v.toFixed(2)}:1`)
  }
  console.log(`【${label}】`)
  console.log(rows.length ? rows.join('\n') : '  ✓ 全部达标')
}

// on-primary 是「填充上的文字」，单独算：琥珀底上的近黑字
const light = tokens(':root')
const dark = tokens('html.dark')
for (const [t, label] of [[light, '浅色'], [dark, '暗色']]) {
  const v = ratio(t['--on-primary'], t['--primary'], t['--bg'])
  checked++
  if (v == null || v < 4.5) { console.log(`【${label}】\n  ✗ on-primary on primary = ${v?.toFixed(2)}:1，低于 4.5:1`); bad++ }
  else console.log(`【${label}】\n  ✓ on-primary on primary = ${v.toFixed(2)}:1`)
}

console.log(`\n共检查 ${checked} 组，未达标 ${bad} 组`)
process.exit(bad ? 1 : 0)