#!/usr/bin/env node
/**
 * 设计令牌守卫：构建前拦截「绕开 CSS 变量直接写死样式」。
 *
 * 背景：`utils/format.js` 的注释里写着「DESIGN.md 禁止在页面里硬编码十六进制」，
 * 但那只是一句口头约定，没有任何机制拦得住——写死了不报错、评审也未必看得出，
 * 等发现时暗色模式已经坏了一片、四档字号已经在那块区域失效。
 * 这个脚本把那句约定变成会失败的红线。
 *
 * 两条规则：
 *   1. 颜色：只允许出现在**自定义属性的声明处**（`--brand: #4F46E5`），
 *      一旦出现在**消费处**（`color: #4F46E5`）即失败。
 *      这样「在哪里定色」和「用色」被强制分开，换品牌色时只需改令牌。
 *   2. 字号：`font-size` 不允许裸 px，必须走 `--fs-*` 四档（适老字号，见 DESIGN.md §3）。
 *
 * 覆盖范围：`src/**` 的 .vue 与 .css。
 * 图表（ECharts 画在 canvas 上，认不了 var()）走 `utils/echarts.js` 的 chartTokens()，
 * 整文件放行；页面私有的固定调色板（收据页）用 `--rc-*` 声明，同样合法。
 */
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(fileURLToPath(import.meta.url))
const srcRoot = join(root, '..', 'src')

/** 整文件放行：颜色必须集中在这里，不允许散落到页面 */
const FILE_WHITELIST = new Set(['utils/echarts.js', 'utils/format.js'])
/** 放行的品牌渐变：logo / 头像等标识性元素共用同一条渐变 */
const COLOR_OK = /var\(--|brand-gradient|currentColor|transparent|inherit|url\(/

const HEX = /#[0-9a-fA-F]{3,8}\b/
const RGB = /\brgba?\(|\bhsla?\(/
/** `color: #fff` / `background: rgb(...)` —— 属性名后直接跟字面量 */
const COLOR_DECL = /(?:^|[;{\s])(color|background|background-color|border(?:-[a-z]+)?-color|fill|stroke|box-shadow|text-shadow|outline-color|caret-color|accent-color)\s*:\s*([^;{}]+)/g
const FONT_SIZE = /font-size\s*:\s*([^;{}]+)/g

/** 该声明是否在定义自定义属性（`--x: #fff`）——定义处放行，消费处拦 */
const isCustomPropDecl = (prop) => prop.trim().startsWith('--')

function walk(dir) {
  const files = []
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) files.push(...walk(full))
    else if (/\.(vue|css)$/.test(full)) files.push(full)
  }
  return files
}

/** 取 <style> 块；.vue 的 <script>/<template> 里不该出现样式字面量，但模板内联 style 也要看 */
function styleRegions(src, file) {
  if (file.endsWith('.css')) return [{ text: src, lineOffset: 0 }]
  const regions = []
  const re = /<style[^>]*>([\s\S]*?)<\/style>/g
  let m
  while ((m = re.exec(src))) {
    // 换算成文件真实行号，报错才有用
    const lineOffset = src.slice(0, m.index).split('\n').length - 1
    regions.push({ text: m[1], lineOffset })
  }
  return regions
}

const problems = []
for (const file of walk(srcRoot)) {
  const rel = relative(root, file)
  if (FILE_WHITELIST.has(rel)) continue
  const src = readFileSync(file, 'utf8')

  for (const { text, lineOffset } of styleRegions(src, file)) {
    text.split('\n').forEach((line, i) => {
      const lineNo = lineOffset + i + 1
      // 逐行豁免：必须是 `token-ok: 理由`，强制写清为什么可以破例（图标字号等非文字场景）
      if (/\/\*\s*token-ok:\s*(.+?)\s*\*\//.test(line)) return
      // 行内注释里的说明文字不算
      const code = line.replace(/\/\*.*?\*\//g, '')

      for (const m of code.matchAll(COLOR_DECL)) {
        const [, prop, value] = m
        if (isCustomPropDecl(prop)) continue // 定义处：合法
        if (COLOR_OK.test(value)) continue // 走变量：合法
        if (HEX.test(value) || RGB.test(value)) {
          problems.push(`${rel}:${lineNo} 颜色写死在消费处 → ${prop}: ${value.trim()}\n    改用 var(--token)；确需新色就先在 styles/index.css 里定义令牌`)
        }
      }

      for (const m of code.matchAll(FONT_SIZE)) {
        const value = m[1].trim()
        if (value.includes('var(') || value.includes('calc(') || value === 'inherit' || value === 'unset') continue
        if (/^[\d.]+px$/.test(value)) {
          problems.push(`${rel}:${lineNo} 字号写死 ${value} → 改用 var(--fs-2xs|xs|sm|md|title|kpi)\n    裸 px 会让四档适老字号在这一块失效（DESIGN.md §3）`)
        }
      }
    })
  }
}

if (problems.length) {
  console.error(`✗ 设计令牌检查未通过：${problems.length} 处绕开 CSS 变量\n`)
  for (const p of problems) console.error(`  ${p}\n`)
  console.error('确实需要写死色值时，两种合法做法：')
  console.error('  1) 在 styles/index.css 的 :root / html.dark 里定义令牌，这里再 var() 引用')
  console.error('  2) 页面私有固定调色板（仅收据页这类「刻意不跟随主题」的场景）用 --rc-* 声明')
  console.error('图标字号等非文字场景，可在那一行写 /* token-ok: 理由 */ 逐行豁免')
  process.exit(1)
}
console.log('✓ 令牌检查通过：无写死的颜色消费、无裸 px 字号')
