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
 *   3. 间距：margin/padding/gap/inset（含 -inline / -block 逻辑属性）不允许裸 px/rem/em，必须走 `--sp-*` 刻度。
 *      间距游离值不会让功能坏掉，但会让「同类元素的呼吸感」全站不一致——
 *      卡片内边距 12/14/16/20 各处不同这种事，正是靠这类红线挡住的。
 *   4. 圆角：必须走 `--radius*`；只放行 0、百分比（圆形）、999px（胶囊）。
 *   5. 层级：z-index ≥ 10 必须走 `--z-*`（弹层 / 提示的全局层级）；组件内部 0–9 的局部叠放放行。
 *   6. 模板 class 里的 Tailwind 任意值（`text-[13px]`、`p-[10px]`、`bg-[#fff]`）一律拦截。
 *   值后面带 `!important` 不影响判定（以前带上它就能绕过）。
 *
 * 覆盖范围：`src/**` 的 .vue 与 .css。
 * 图表（ECharts 画在 canvas 上，认不了 var()）的颜色集中在 `utils/echarts.js` 的 chartTokens()，
 * 那是 .js，本脚本不扫；页面私有的固定调色板（收据页）用 `--rc-*` 声明，同样合法。
 */
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse as parseSfc } from '@vue/compiler-sfc'

const scriptFile = fileURLToPath(import.meta.url)
const scriptDir = dirname(scriptFile)
const root = resolve(scriptDir, '..')
const srcRoot = join(root, 'src')

/** 放行的品牌渐变：logo / 头像等标识性元素共用同一条渐变 */
const COLOR_OK = /var\(--|brand-gradient|currentColor|transparent|inherit|url\(/

const HEX = /#[0-9a-fA-F]{3,8}\b/
const RGB = /\brgba?\(|\bhsla?\(|\boklch\(|\boklab\(|\bhwb\(/
/** 常见具名颜色：`color: red` 和 `#f00` 一样是写死 */
const NAMED_COLOR = /(?:^|[\s,(])(red|green|blue|white|black|gray|grey|yellow|orange|purple|pink|brown|silver|navy|teal|maroon|olive|lime|aqua|fuchsia|cyan|magenta)(?=$|[\s,)])/i
/** 带单位的长度字面量（px / rem / em），可带负号 */
const LENGTH = /^-?(?:\d+|\d*\.\d+)(?:px|rem|em)$/
const stripImportant = (value) => value.replace(/\s*!important\s*$/i, '').trim()
/** `color: #fff` / `background: rgb(...)` —— 属性名后直接跟字面量。
 *  `border` 与 `background-image` 在列：只查 `border-*-color` 漏掉了
 *  `border: 1px solid #e2e8f0` 这种简写，漏掉 `background-image` 则渐变里的
 *  颜色完全不受约束——两者都实测能绕过本检查器（各写过一个探针文件验证过）。 */
const COLOR_DECL =
  /(?:^|[;{\s])(color|background|background-color|background-image|border|border-(?:top|right|bottom|left|block|inline)(?:-(?:start|end))?|border(?:-[a-z]+)*-color|outline|fill|stroke|box-shadow|text-shadow|outline-color|caret-color|accent-color|text-decoration-color)\s*:\s*([^;{}]+)/g
const FONT_SIZE = /font-size\s*:\s*([^;{}]+)/g

/* 间距规则：只查「让元素彼此离开多远」的属性。
   不含 width/height/字号——尺寸是另一套刻度，不归这里管。 */
const SPACE_DECL =
  /(?:^|[;{\s])((?:margin|padding)(?:-(?:top|right|bottom|left|inline|block)(?:-(?:start|end))?)?|gap|row-gap|column-gap|top|right|bottom|left|inset(?:-(?:inline|block)(?:-(?:start|end))?)?)\s*:\s*([^;{}]+)/g
/** 多分量写法：margin/padding/gap 简写、-inline / -block 两值、inset 四值 */
const SPACE_MULTI = /^(margin|padding|gap|row-gap|column-gap|inset|(?:margin|padding|inset)-(?:inline|block))$/
const RADIUS_DECL = /(?:^|[;{\s])(border(?:-[a-z]+)*-radius)\s*:\s*([^;{}]+)/g
const Z_INDEX = /(?:^|[;{\s])z-index\s*:\s*([^;{}]+)/g
/** 模板 class 里的 Tailwind 任意值：text-[13px] / p-[10px] / bg-[#fff] / rounded-[6px] */
const ARBITRARY_CLASS = /(?:^|\s)((?:[a-z-]+:)*-?[a-z][a-z-]*-\[[^\]\s]+\])/g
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

/** 模板静态 class 里的 Tailwind 任意值（它们直接生成写死的 CSS，绕开所有令牌）。 */
export function templateClassProblems(src, file) {
  if (!file.endsWith('.vue')) return []
  let descriptor
  try {
    descriptor = parseSfc(src, { filename: file }).descriptor
  } catch {
    return []
  }
  const sourceLines = src.split('\n')
  const problems = []
  const visit = (node) => {
    if (!node || typeof node !== 'object') return
    if (node.type === 1) {
      for (const prop of node.props || []) {
        if (prop.type !== 6 || prop.name !== 'class' || !prop.value) continue
        const lineNo = prop.value.loc.start.line
        if (isTokenOk(sourceLines[lineNo - 1] || '')) continue
        for (const m of prop.value.content.matchAll(ARBITRARY_CLASS)) {
          problems.push(`${file}:${lineNo} Tailwind 任意值 ${m[1]} → 改用令牌（scoped 样式里写 var(--*)）\n    任意值直接生成写死的 CSS，四档字号与主题切换在这里失效`)
        }
      }
    }
    for (const child of node.children || []) visit(child)
  }
  visit(descriptor.template?.ast)
  return problems
}

const scanLine = (code, line, rel, lineNo, problems) => {
  // 逐行豁免：必须写明 token-ok 理由；CSS 注释和模板注释都支持。
  if (isTokenOk(line)) return

  for (const m of code.matchAll(COLOR_DECL)) {
    const [, prop, rawValue] = m
    if (isCustomPropDecl(prop)) continue // 定义处：合法
    const value = stripImportant(rawValue)
    // 语义检查（不是字面量检查）：--primary 在卡片上只有 3.48:1，正文尺寸下不合格。
    // 它是填充色；当 color 用它就是在给文字上色，当 outline 用它就是焦点环看不清，一律走 --primary-ink。
    // 纯图标若确需品牌亮色，写 /* token-ok: 图标非文字，3.48:1 过 WCAG 非文字 3:1 */ 豁免。
    // color 的值就是 var(--primary)；outline 的值是「2px solid var(--primary)」，要用包含判断。
    const isOutline = /^outline(-color)?$/i.test(prop.trim())
    const badUse = isOutline ? /var\(--primary\)/.test(value) : /^var\(--primary\)$/.test(value)
    if ((/^color$/i.test(prop.trim()) || isOutline) && badUse) {
      problems.push(`${rel}:${lineNo} 把填充色 --primary 当文字/轮廓色 → color|outline: var(--primary)\n    --primary 只做填充/描边，卡片上仅 3.48:1（正文要 4.5:1）；文字与焦点环改用 var(--primary-ink)`)
      continue
    }
    if (COLOR_OK.test(value)) continue // 走变量：合法
    if (HEX.test(value) || RGB.test(value) || NAMED_COLOR.test(value)) {
      problems.push(`${rel}:${lineNo} 颜色写死在消费处 → ${prop}: ${value}\n    改用 var(--token)；确需新色就先在 styles/index.css 里定义令牌`)
    }
  }

  for (const m of code.matchAll(FONT_SIZE)) {
    const value = stripImportant(m[1])
    if (value.includes('var(') || value.includes('calc(') || value === 'inherit' || value === 'unset') continue
    if (LENGTH.test(value)) {
      problems.push(`${rel}:${lineNo} 字号写死 ${value} → 改用 var(--fs-2xs|xs|sm|md|title|kpi)\n    裸 px/rem 会让四档适老字号在这一块失效（DESIGN.md §3）`)
    }
  }

  for (const m of code.matchAll(RADIUS_DECL)) {
    const value = stripImportant(m[2])
    if (value.includes('var(') || value.includes('calc(') || /^(0|inherit|unset|initial)$/.test(value)) continue
    // 圆形与胶囊是形状不是刻度：50% / 999px
    if (value.split(/\s+/).every((part) => /%$/.test(part) || part === '999px' || part === '0')) continue
    problems.push(`${rel}:${lineNo} 圆角写死 ${m[1]}: ${value} → 改用 var(--radius|radius-control|radius-sm|radius-xs)\n    改圆角令牌时写死的这处不会跟着变`)
  }

  for (const m of code.matchAll(Z_INDEX)) {
    const value = stripImportant(m[1])
    if (/^-?\d+$/.test(value) && Number(value) >= 10) {
      problems.push(`${rel}:${lineNo} 层级写死 z-index: ${value} → 改用 var(--z-overlay|z-popper|z-toast)\n    全局层级只在 styles/index.css 定义，组件内部叠放用 0–9`)
    }
  }

  for (const m of code.matchAll(SPACE_DECL)) {
    const [, prop, rawValue] = m
    if (isCustomPropDecl(prop)) continue
    // 多分量写法（margin/padding/gap/inset 简写、-inline/-block）逐个判；长写法（margin-top）只有一个
    for (const part of SPACE_MULTI.test(prop) ? SPACE_SHORTHAND_VALUES(stripImportant(rawValue)) : [stripImportant(rawValue)]) {
      const value = part.trim()
      if (!value) continue
      if (value === '0' || value === 'auto' || value === 'inherit' || value === 'unset' || value === 'initial') continue
      if (value.includes('var(') || value.includes('calc(')) continue
      if (LENGTH.test(value)) {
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
  found.push(...templateClassProblems(src, file))
  return found
}

export function scanFiles() {
  const problems = []
  for (const file of walk(srcRoot)) {
    problems.push(...scanSource(readFileSync(file, 'utf8'), relative(root, file)))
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
  console.log('✓ 令牌检查通过：无写死的颜色消费、字号、间距、圆角、全局层级，模板无 Tailwind 任意值')
  return 0
}

if (process.argv[1] && resolve(process.argv[1]) === scriptFile) {
  process.exitCode = runCli()
}
