#!/usr/bin/env node
/**
 * Build the production frontend module graph from the syntax the bundler sees.
 *
 * Scope excludes tests and dot files. Relative JavaScript/Vue imports become graph
 * edges. Other relative assets, such as CSS, are reported separately. Package
 * imports stay outside this graph. A literal dynamic import is an edge too.
 */
import { readFileSync, readdirSync } from 'node:fs'
import { dirname, extname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import parser from 'vue-eslint-parser'

const scriptDir = dirname(fileURLToPath(import.meta.url))
const rootFlag = process.argv.indexOf('--root')
const rootValue = rootFlag === -1 ? null : process.argv[rootFlag + 1]
if (rootFlag !== -1 && (!rootValue || rootValue.startsWith('--'))) {
  console.error('用法：node scripts/module-graph.mjs [--markdown] [--root <src-dir>]')
  process.exit(2)
}
const sourceRoot = resolve(rootValue || resolve(scriptDir, '..', 'src'))
const markdown = process.argv.includes('--markdown')
const { AST: { traverseNodes }, parseForESLint } = parser
const staticImportNodes = new Set(['ImportDeclaration', 'ExportNamedDeclaration', 'ExportAllDeclaration'])

const isProductionModule = (file) => {
  const rel = relative(sourceRoot, file)
  return (file.endsWith('.js') || file.endsWith('.vue'))
    && !file.endsWith('.spec.js')
    && !rel.split('/').some((part) => part === 'test' || part.startsWith('.'))
}

const files = readdirSync(sourceRoot, { recursive: true, withFileTypes: true })
  .filter((entry) => entry.isFile())
  .map((entry) => resolve(entry.parentPath, entry.name))
  .filter(isProductionModule)
  .sort()

function literalImports(source, file) {
  const parsed = parseForESLint(source, {
    ecmaVersion: 'latest',
    filePath: file,
    sourceType: 'module',
  })
  const imports = []
  const visitor = {
    enterNode(node) {
      const source = node.source
      const isLiteral = source?.type === 'Literal' && typeof source.value === 'string'
      if (staticImportNodes.has(node.type) && isLiteral) {
        imports.push({ specifier: node.source.value, kind: 'static' })
      }
      if (node.type === 'ImportExpression' && isLiteral) {
        imports.push({ specifier: node.source.value, kind: 'dynamic' })
      }
    },
    leaveNode() {},
  }
  traverseNodes(parsed.ast, visitor)
  if (parsed.ast.templateBody) traverseNodes(parsed.ast.templateBody, visitor)
  return imports
}

function resolveModule(fromFile, specifier, modules) {
  const base = resolve(
    specifier.startsWith('@/') ? sourceRoot : dirname(fromFile),
    specifier.startsWith('@/') ? specifier.slice(2) : specifier,
  )
  const candidates = extname(base)
    ? [base]
    : [base, base + '.js', base + '.vue', join(base, 'index.js')]
  return candidates.find((candidate) => modules.has(resolve(candidate))) || null
}

function findCycle(graph) {
  const state = new Map()
  const stack = []
  const visit = (node) => {
    state.set(node, 1)
    stack.push(node)
    for (const dependency of [...graph.get(node)].sort()) {
      if (state.get(dependency) === 1) {
        return stack.slice(stack.indexOf(dependency)).concat(dependency)
      }
      if (!state.has(dependency)) {
        const cycle = visit(dependency)
        if (cycle) return cycle
      }
    }
    stack.pop()
    state.set(node, 2)
    return null
  }
  for (const node of graph.keys()) {
    if (!state.has(node)) {
      const cycle = visit(node)
      if (cycle) return cycle
    }
  }
  return null
}

const modules = new Map(files.map((file) => [resolve(file), relative(sourceRoot, file)]))
const graph = new Map(files.map((file) => [relative(sourceRoot, file), new Set()]))
const assets = []
const unresolved = []
const parseErrors = []
let staticImports = 0
let dynamicImports = 0

for (const file of files) {
  const moduleName = modules.get(file)
  let imports
  try {
    imports = literalImports(readFileSync(file, 'utf8'), file)
  } catch (error) {
    parseErrors.push(moduleName + ': ' + error.message)
    continue
  }
  for (const { specifier, kind } of imports) {
    if (kind === 'dynamic') dynamicImports += 1
    else staticImports += 1
    const local = specifier.startsWith('.') || specifier.startsWith('@/')
    if (!local) continue
    const target = resolveModule(file, specifier, modules)
    if (target) {
      graph.get(moduleName).add(modules.get(target))
    } else if (extname(specifier) && !['.js', '.vue'].includes(extname(specifier))) {
      assets.push(moduleName + ' -> ' + specifier)
    } else {
      unresolved.push(moduleName + ' -> ' + specifier)
    }
  }
}

const cycle = findCycle(graph)
const edgeCount = [...graph.values()].reduce((total, dependencies) => total + dependencies.size, 0)
const formatDependencies = (dependencies) => [...dependencies].sort().join(', ') || '—'

if (markdown) {
  console.log('# Frontend module graph')
  console.log('')
  console.log('Modules: ' + files.length + '. Internal edges: ' + edgeCount + '. Static imports: ' + staticImports + '. Literal dynamic imports: ' + dynamicImports + '.')
  console.log('')
  console.log('| Module | Internal dependencies |')
  console.log('|---|---|')
  for (const [moduleName, dependencies] of [...graph.entries()].sort()) {
    console.log('| ' + moduleName + ' | ' + formatDependencies(dependencies) + ' |')
  }
} else {
  console.log('modules=' + files.length + ' internal_edges=' + edgeCount + ' static_imports=' + staticImports + ' dynamic_imports=' + dynamicImports + ' assets=' + assets.length)
}

if (parseErrors.length || unresolved.length || cycle) {
  if (parseErrors.length) {
    console.error('Parse errors:')
    parseErrors.forEach((error) => console.error('  ' + error))
  }
  if (unresolved.length) {
    console.error('Unresolved local module imports:')
    unresolved.sort().forEach((error) => console.error('  ' + error))
  }
  if (cycle) console.error('Import cycle: ' + cycle.join(' -> '))
  process.exitCode = 1
} else if (!markdown) {
  console.log('module graph check passed')
}
