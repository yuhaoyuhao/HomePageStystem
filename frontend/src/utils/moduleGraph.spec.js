import { spawnSync } from 'node:child_process'
import { dirname, resolve } from 'node:path'
import { execPath } from 'node:process'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const testDir = dirname(fileURLToPath(import.meta.url))
const graphScript = resolve(testDir, '../../scripts/module-graph.mjs')
const fixtureRoot = resolve(testDir, '../../scripts/module-graph-fixtures')

describe('module graph cycle guard', () => {
  it('finds template dynamic imports and re-export cycles', () => {
    const result = spawnSync(execPath, [graphScript, '--root', fixtureRoot], { encoding: 'utf8' })
    const output = `${result.stdout || ''}${result.stderr || ''}`

    expect(result.status).not.toBe(0)
    expect(output).toContain('modules=2 internal_edges=2 static_imports=1 dynamic_imports=1 assets=0')
    expect(output).toContain('Import cycle: cycle-a.js -> cycle-b.vue -> cycle-a.js')
  })
})
