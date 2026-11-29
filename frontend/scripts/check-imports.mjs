#!/usr/bin/env node
/**
 * 检查 Vue SFC 模板里未绑定的表达式标识符。
 *
 * Vue 编译器已经知道 script setup 的导入、局部变量、props、v-for 和 v-slot
 * 作用域。让它生成 render 函数，再检查仍然落到 _ctx 的名字，避免维护第二份
 * “哪些名字可能出现在模板里”的名单。脚本中的未导入标识符由 npm run lint 的
 * ESLint no-undef 检查，避免这个独立门禁重复运行完整 ESLint。
 */
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse as parseSfc, compileScript, compileTemplate } from 'vue/compiler-sfc'
import { AST, parse as parseJavaScript } from 'vue-eslint-parser'

const root = dirname(fileURLToPath(import.meta.url))
const srcRoot = join(root, '..', 'src')

// Vue public instance properties: https://vuejs.org/api/component-instance.html
// Vue Router and Pinia add their public properties in src/main.js.
const ALLOWED_CONTEXT_PROPERTIES = new Set([
  '$attrs', '$data', '$el', '$emit', '$forceUpdate', '$nextTick',
  '$options', '$parent', '$props', '$refs', '$root', '$router', '$route',
  '$slots', '$watch', '$pinia', '$host',
])

function walk(dir) {
  const files = []
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) files.push(...walk(full))
    else if (full.endsWith('.vue')) files.push(full)
  }
  return files
}

function contextReferences(node) {
  const names = new Set()
  AST.traverseNodes(node, {
    enterNode(current) {
      if (
        current.type === 'MemberExpression'
        && current.object?.type === 'Identifier'
        && current.object.name === '_ctx'
        && !current.computed
        && current.property?.type === 'Identifier'
      ) {
        names.add(current.property.name)
      }
    },
    leaveNode() {},
  })
  return names
}

export function scanSource(src, file = 'src/unknown.vue') {
  try {
    const { descriptor, errors: parseErrors } = parseSfc(src, { filename: file })
    if (parseErrors.length) return parseErrors.map((error) => file + ' 无法分析: ' + (error.message || error))
    // Options API 的 mixins 可以在运行时注入字段；这个门禁只检查 setup 或纯模板。
    if (descriptor.script && !descriptor.scriptSetup) return []
    const bindings = descriptor.scriptSetup
      ? compileScript(descriptor, { id: file }).bindings
      : {}
    const template = compileTemplate({
      source: descriptor.template?.content || '',
      filename: file,
      id: file,
      compilerOptions: { bindingMetadata: bindings },
    })
    if (template.errors.length) return template.errors.map((error) => file + ' 无法分析: ' + (error.message || error))

    // $route、$slots、$attrs 等由 Vue 或插件注入到 render context，
    // 它们本来就不会出现在 script setup bindings 中。
    const missing = [...contextReferences(
      parseJavaScript(template.code, { sourceType: 'module', ecmaVersion: 'latest' }),
    )].filter((name) => !ALLOWED_CONTEXT_PROPERTIES.has(name))
    if (missing.length) {
      return [file + ' 模板使用但未定义: ' + missing.join(', ')]
    }
    return []
  } catch (error) {
    // 语法与模板编译错误由 ESLint/Vite 给出完整诊断。这里保留门禁的失败状态，
    // 防止检查器在半成品 SFC 上静默通过。
    return [file + ' 无法分析: ' + (error.message || error)]
  }
}

function scanFiles() {
  const problems = []
  for (const file of walk(srcRoot)) {
    problems.push(...scanSource(readFileSync(file, 'utf8'), file.replace(root, '')))
  }
  return problems
}

function runCli() {
  const problems = scanFiles()
  if (problems.length) {
    console.error('✗ 模板绑定检查未通过：' + problems.length + ' 处问题')
    for (const problem of problems) console.error('  ' + problem)
    return 1
  }
  console.log('✓ 模板绑定检查通过：无未定义标识符')
  return 0
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exitCode = runCli()
}
