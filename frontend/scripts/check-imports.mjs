#!/usr/bin/env node
/**
 * 检查 Vue SFC 中“使用了但未导入”的标识符。
 * 背景：模板里引用未导入的工具常量/函数（如 ROOM_STATUS）只会在运行时报错，
 * vite build 不会拦截，此脚本作为构建前置检查兜底。
 */
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(fileURLToPath(import.meta.url))
const srcRoot = join(root, '..', 'src')

// utils/format.js 等模块导出的常用标识符 + 组合式 API
const KNOWN = [
  'money', 'moneyShort', 'todayStr', 'periodStr', 'formatDate', 'daysBetween', 'addDays', 'addMonths',
  'ROOM_STATUS', 'LEASE_STATUS', 'BILL_STATUS', 'BILL_TYPE', 'MANUAL_BILL_TYPE', 'PAY_METHOD', 'PAY_CYCLE',
  'REPAIR_CATEGORY', 'REPAIR_STATUS', 'REPAIR_BEARER',
  'billTypeLabelOf', 'echarts', 'fileUrl',
  'computed', 'watch', 'watchEffect', 'onMounted', 'onBeforeUnmount', 'onUnmounted',
  'reactive', 'ref', 'shallowRef', 'nextTick', 'toRef', 'toRefs',
]

function walk(dir) {
  const files = []
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) files.push(...walk(full))
    else if (full.endsWith('.vue') || full.endsWith('.js')) files.push(full)
  }
  return files
}

let failed = false
for (const file of walk(srcRoot)) {
  const src = readFileSync(file, 'utf8')
  if (!src.includes('<script setup>')) continue
  const script = src.split('<script setup>')[1].split('</script>')[0]

  // 已导入标识符
  const imported = new Set()
  for (const line of script.split('\n')) {
    const m = line.trim().match(/^import\s+(?:([\w$]+)\s*,?\s*)?(?:\{([^}]*)\})?\s*from/)
    if (m) {
      if (m[1]) imported.add(m[1].trim())
      if (m[2]) m[2].split(',').forEach((n) => {
        const name = n.trim().split(/\s+as\s+/)[0].trim()
        if (name) imported.add(name)
      })
    } else if (line.trim().startsWith('import ')) {
      const d = line.trim().split(/\s+/)[1]
      if (d) imported.add(d)
    }
  }

  // 在 script+template 中使用、但既未导入也未本地定义的已知标识符
  const localDefined = new Set([...script.matchAll(/(?:const|let|var|function)\s+([\w$]+)/g)].map((m) => m[1]))
  // 全文检查（模板 + script），但必须先剥掉注释：
  // 组件的说明性 JSDoc 里常会提到 BILL_STATUS 这类名字（例如写成「map 指向 BILL_STATUS 等表」），
  // 那是文档不是引用，不该被当成「漏导入」。
  const body = src
    .replace(/<!--[\s\S]*?-->/g, ' ')
    .replace(/\/\*[\s\S]*?\*\//g, ' ')
    .replace(/(^|[^:'"`])\/\/[^\n]*/g, '$1')
  const missing = KNOWN.filter((k) => {
    if (imported.has(k) || localDefined.has(k)) return false
    // 三种使用形态都要覆盖：
    //   1) 函数调用            money(x)
    //   2) 取属性 / 独立成词    ROOM_STATUS.label
    //   3) 绑定表达式里的引号值  :map="ROOM_STATUS"  ← 组件化后最常见的写法，
    //      只靠前两条会漏掉它，漏导入时运行期才炸（状态标签直接空白）
    return new RegExp(`[^\\w$.]${k}\\s*\\(`).test(body)
      || new RegExp(`[^\\w$']${k}[.\\s]`).test(body)
      || new RegExp(`["']${k}["']`).test(body)
  })
  if (missing.length) {
    failed = true
    console.error(`✗ ${file.replace(root, '')} 使用但未导入: ${missing.join(', ')}`)
  }
}

if (failed) {
  console.error('\n存在未导入标识符，请修复后再构建。')
  process.exit(1)
}
console.log('✓ 导入检查通过：无“使用但未导入”的标识符')
