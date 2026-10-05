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
 *   3. 间距：margin/padding/gap/inset 不允许裸 px，必须走 `--sp-*` 刻度。
 *      间距游离值不会让功能坏掉，但会让「同类元素的呼吸感」全站不一致——
 *      卡片内边距 12/14/16/20 各处不同这种事，正是靠这类红线挡住的。
 *
 * 覆盖范围：`src/**` 的 .vue 与 .css。
 * 图表（ECharts 画在 canvas 上，认不了 var()）走 `utils/echarts.js` 的 chartTokens()，
 * 整文件放行；页面私有的固定调色板（收据页）用 `--rc-*` 声明，同样合法。
 */
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse as parseSfc } from '@vue/compiler-sfc'

const scriptFile = fileURLToPath(import.meta.url)
const scriptDir = dirname(scriptFile)
const root = resolve(scriptDir, '..')
const srcRoot = join(root, 'src')

/** 整文件放行：颜色必须集中在这里，不允许散落到页面 */
const FILE_WHITELIST = new Set(['utils/echarts.js', 'utils/format.js'])
/** 放行的品牌渐变：logo / 头像等标识性元素共用同一条渐变 */
const COLOR_OK = /var\(--|brand-gradient|currentColor|transparent|inherit|url\(/

const HEX = /#[0-9a-fA-F]{3,8}\b/
const RGB = /\brgba?\(|\bhsla?\(/
/** `color: #fff` / `background: rgb(...)` —— 属性名后直接跟字面量。
 *  `border` 与 `background-image` 在列：只查 `border-*-color` 漏掉了
 *  `border: 1px solid #e2e8f0` 这种简写，漏掉 `background-image` 则渐变里的
 *  颜色完全不受约束——两者都实测能绕过本检查器（各写过一个探针文件验证过）。 */
const COLOR_DECL =
  /(?:^|[;{\s])(color|background|background-color|background-image|border|border(?:-[a-z]+)?-color|fill|stroke|box-shadow|text-shadow|outline-color|caret-color|accent-color)\s*:\s*([^;{}]+)/g
const FONT_SIZE = /font-size\s*:\s*([^;{}]+)/g

/* 间距规则：只查「让元素彼此离开多远」的属性。
   不含 width/height/border-radius/字号——尺寸与圆角是另一套刻度，不归这里管。 */
const SPACE_DECL =
  /(?:^|[;{\s])(margin|margin-top|margin-right|margin-bottom|margin-left|padding|padding-top|padding-right|padding-bottom|padding-left|gap|row-gap|column-gap|top|right|bottom|left)\s*:\s*([^;{}]+)/g
/** shorthand 里的四值/两值写法：padding: 8px 0 / margin: 4px 12px —— 逐个分量拆开判 */
const SPACE_SHORTHAND_VALUES = (value) => value.split(/\s+/)

/** 该声明是否在定义自定义属性（`--x: #fff`）——定义处放行，消费处拦 */
const isCustomPropDecl = (prop) => prop.trim().startsWith('--')

const isTokenOk = (line) => /\/\*\s*token-ok:\s*(.+?)\s*\*\//.test(line) || /<!--\s*token-ok:\s*(.+?)\s*-->/.test(line)

/** 模板中的 camelCase style key 归一为 CSS 属性名。 */
const toCssProp = (prop) => prop.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`)

/** Babel AST 的静态字面量；动态表达式交给运行时，不在检查器里猜值。 */
const literalValue = (node) => {
  if (!node) return undefined
  if (node.type === 'StringLiteral' || node.type === 'NumericLiteral' || node.type === 'BooleanLiteral') return String(node.value)
  if (node.type === 'TemplateLiteral' && node.expressions.length === 0) return node.quasis[0]?.value?.cooked
  return undefined
}

function walk(dir) {
  const files = []
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) files.push(...walk(full))
    else if (/\.(vue|css)$/.test(full)) files.push(full)
  }
  return files
}

/** 取 <style> 块；模板里的 style 属性由 templateStyleRegions 通过 AST 另取。 */
export function styleRegions(src, file) {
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

/** 从 Vue 模板 AST 取出静态 style 和可静态求值的 :style 对象属性。 */
export function templateStyleRegions(src, file) {
  if (!file.endsWith('.vue')) return []
  let descriptor
  try {
    descriptor = parseSfc(src, { filename: file }).descriptor
  } catch {
    // Vue 编译器会在构建阶段给出更完整的语法错误；令牌检查不重复吞掉构建诊断。
    return []
  }
  const template = descriptor.template
  if (!template?.ast) return []

  const regions = []
  const visit = (node) => {
    if (!node || typeof node !== 'object') return
    if (node.type === 1) {
      for (const prop of node.props || []) {
        if (prop.type === 6 && prop.name === 'style' && prop.value) {
          regions.push({
            text: prop.value.content,
            lineOffset: prop.value.loc.start.line - 1,
          })
        }
        if (
          prop.type === 7 &&
          prop.name === 'bind' &&
          prop.arg?.type === 4 &&
          prop.arg.isStatic &&
          prop.arg.content === 'style'
        ) {
          const expression = prop.exp
          const object = expression?.ast
          if (object?.type === 'ObjectExpression') {
            for (const property of object.properties || []) {
              if (property.type !== 'ObjectProperty' || property.computed) continue
              const key = property.key?.name ?? property.key?.value
              const value = literalValue(property.value)
              if (typeof key !== 'string' || value === undefined) continue
              // Babel 的表达式行号从表达式开头算，转回 SFC 文件绝对行号。
              const lineNo = expression.loc.start.line + (property.loc?.start?.line || 1) - 1
              regions.push({
                text: `${toCssProp(key)}: ${value}`,
                lineOffset: lineNo - 1,
              })
            }
          } else {
            const value = literalValue(object)
            if (value !== undefined) {
              regions.push({ text: value, lineOffset: expression.loc.start.line - 1 })
            }
          }
        }
      }
    }
    for (const child of node.children || []) visit(child)
  }
  visit(template.ast)
  return regions
}

const scanLine = (code, line, rel, lineNo, problems) => {
  // 逐行豁免：必须写明 token-ok 理由；CSS 注释和模板注释都支持。
  if (isTokenOk(line)) return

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

  for (const m of code.matchAll(SPACE_DECL)) {
    const [, prop, rawValue] = m
    if (isCustomPropDecl(prop)) continue
    // shorthand（margin/padding/gap）可能有多个分量，逐个判；长写法（margin-top）只有一个
    const isShorthand = /^(margin|padding|gap|row-gap|column-gap)$/.test(prop)
    for (const part of isShorthand ? SPACE_SHORTHAND_VALUES(rawValue) : [rawValue]) {
      const value = part.trim()
      if (!value) continue
      if (value === '0' || value === 'auto' || value === 'inherit' || value === 'unset' || value === 'initial') continue
      if (value.includes('var(') || value.includes('calc(')) continue
      if (/^-?(?:\d+|\d*\.\d+)px$/.test(value)) {
        problems.push(
          `${rel}:${lineNo} 间距写死 ${prop}: ${value} → 改用 var(--sp-0|05|1|15|2|25|3|4|5|6)\n` +
          `    刻度定义在 styles/index.css：--sp-1=8(紧凑) --sp-2=16(卡片内) --sp-3=24(区块间) --sp-4=32(大留白)。\n` +
          `    间距刻度随四档字号一起缩放（见 html.font-*），写死 px 等于放弃这层适配。`
        )
      }
    }
  }
}

export function scanSource(src, file = 'src/unknown.vue') {
  const rel = file
  const sourceLines = src.split('\n')
  const regions = styleRegions(src, file)
  if (file.endsWith('.vue')) regions.push(...templateStyleRegions(src, file))
  const found = []
  for (const { text, lineOffset } of regions) {
    const stripped = text.replace(/\/\*[\s\S]*?\*\//g, (comment) => comment.replace(/[^\n]/g, ' '))
    const localLines = text.split('\n')
    stripped.split('\n').forEach((code, index) => {
      const lineNo = lineOffset + index + 1
      const line = sourceLines[lineNo - 1] ?? localLines[index] ?? ''
      scanLine(code, line, rel, lineNo, found)
    })
  }
  return found
}

export function scanFiles() {
  const problems = []
  for (const file of walk(srcRoot)) {
    const rel = relative(root, file)
    if (FILE_WHITELIST.has(rel)) continue
    problems.push(...scanSource(readFileSync(file, 'utf8'), rel))
  }
  return problems
}

export function runCli() {
  const problems = scanFiles()
  if (problems.length) {
    console.error(`✗ 设计令牌检查未通过：${problems.length} 处绕开 CSS 变量\n`)
    for (const problem of problems) console.error(`  ${problem}\n`)
    console.error('确实需要写死色值时，两种合法做法：')
    console.error('  1) 在 styles/index.css 的 :root / html.dark 里定义令牌，这里再 var() 引用')
    console.error('  2) 页面私有固定调色板（仅收据页这类「刻意不跟随主题」的场景）用 --rc-* 声明')
    console.error('图标字号等非文字场景，可在那一行写 /* token-ok: 理由 */ 逐行豁免')
    console.error('间距若确实不在刻度上（如 1px 发丝线、-38px 叠压），同样用 /* token-ok: 理由 */ 豁免并写明原因')
    return 1
  }
  console.log('✓ 令牌检查通过：无写死的颜色消费、无裸 px 字号、无写死的间距')
  return 0
}

if (process.argv[1] && resolve(process.argv[1]) === scriptFile) {
  process.exitCode = runCli()
}
