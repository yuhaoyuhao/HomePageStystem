import { readFileSync, readdirSync, statSync } from 'node:fs'
import { resolve, join, relative } from 'node:path'
import { parse } from '@vue/compiler-sfc'
import { styleRegions, templateStyleRegions } from './check-tokens.mjs'

const root = resolve('src')
function walk(directory) {
  return readdirSync(directory).flatMap(name => {
    const path = join(directory, name)
    return statSync(path).isDirectory() ? walk(path) : [path]
  })
}
const files = walk(root).filter(path => /\.(vue|css|js)$/.test(path) && !path.endsWith('.spec.js'))
const contents = files.map(path => ({ path, source: readFileSync(path, 'utf8') }))
const declarations = new Set()
for (const { source } of contents) {
  const text = source.replace(/\/\*[\s\S]*?\*\//g, '')
  for (const match of text.matchAll(/(--[\w-]+)\s*['"]?\s*:/g)) declarations.add(match[1])
}
const errors = []
for (const { path, source } of contents) {
  const name = relative(root, path)
  const executable = source.replace(/\/\*[\s\S]*?\*\//g, '')
  if (/\bh\(\s*['"]U[A-Z][\w]*['"]/.test(executable)) errors.push(name + ': render函数不能把Nuxt UI组件名作为字符串标签')
  if (/(?:from\s*|import\s*)['"](?:@element-plus\/|element-plus)/.test(source)) errors.push(name + ': 旧组件库导入')
  if (path.endsWith('.vue')) {
    const { descriptor, errors: syntaxErrors } = parse(source, { filename: path })
    errors.push(...syntaxErrors.map(error => name + ': ' + String(error)))
    if (/<el-[\w-]+/.test(descriptor.template?.content || '')) errors.push(name + ': 旧el-*模板')
    for (const tag of (descriptor.template?.content || '').matchAll(/<UInputNumber\b[^>]*>/g)) {
      const step = tag[0].match(/:step="([\d.]+)"/)?.[1]
      if (step && Number(step) !== 1 && !tag[0].includes(':step-snapping="false"')) {
        errors.push(name + ': 金额与读数输入必须关闭step-snapping，避免失焦时更改手输值')
      }
    }
  }
  const regions = [...styleRegions(source, path), ...templateStyleRegions(source, path)]
  for (const { text } of regions) {
    const code = text.replace(/\/\*[\s\S]*?\*\//g, '')
    for (const match of code.matchAll(/var\((--[\w-]+)(\s*[,)]|$)/g)) {
      const token = match[1]
      if (match[2].includes(',') || declarations.has(token) || /^(--ui-|--color-|--tw-)/.test(token)) continue
      errors.push(name + ': 未定义设计令牌 ' + token)
    }
  }
}
const dependencies = JSON.parse(readFileSync('package.json', 'utf8')).dependencies || {}
if ('element-plus' in dependencies || '@element-plus/icons-vue' in dependencies) errors.push('package.json: 旧组件依赖')
if (errors.length) {
  console.error([...new Set(errors)].join('\n'))
  process.exit(1)
}
console.log('✓ 新UI检查通过：无旧组件导入、无el-*模板、无未定义设计令牌')
