import { describe, expect, it } from 'vitest'
import { scanSource } from '../../scripts/check-tokens.mjs'

describe('check-tokens', () => {
  it('拦截模板静态 style 中的颜色、字号和间距字面量', () => {
    const problems = scanSource(
      `<template>\n  <div style="font-size:12px;color:#fff;padding:10px" />\n</template>`,
      'src/Inline.vue',
    )

    expect(problems).toHaveLength(3)
    expect(problems.join('\n')).toContain('src/Inline.vue:2')
    expect(problems.join('\n')).toContain('颜色写死')
    expect(problems.join('\n')).toContain('字号写死 12px')
    expect(problems.join('\n')).toContain('间距写死 padding: 10px')
  })

  it('拦截 :style 对象里的静态值，并识别负间距', () => {
    const problems = scanSource(
      `<template>\n  <div :style="{ fontSize: '12px', color: '#fff', padding: '-10px 4px' }" />\n</template>`,
      'src/Dynamic.vue',
    )

    expect(problems).toHaveLength(4)
    expect(problems.filter((problem) => problem.includes('Dynamic.vue:2'))).toHaveLength(4)
    expect(problems.join('\n')).toContain('间距写死 padding: -10px')
    expect(problems.join('\n')).toContain('间距写死 padding: 4px')
  })

  it('允许令牌、calc 和 token-ok 豁免', () => {
    const problems = scanSource(
      `<template>\n  <div style="font-size:var(--fs-sm);color:var(--text-title);padding:var(--sp-2)" />\n  <div :style="{ fontSize: 'calc(var(--fs-sm) + 1px)', color: 'var(--primary)', padding: 'var(--sp-2)' }" />\n  <div style="margin:-38px" /> <!-- token-ok: 收据页叠压布局 -->\n</template>`,
      'src/Allowed.vue',
    )

    expect(problems).toEqual([])
  })

  // 回归：这两类写法曾经实测绕过检查器（写探针文件跑一遍发现脚本仍报"通过"）。
  // `border` 简写与 `background-image` 里的字面量颜色会让"写死即失败"变成空话。
  it('拦截 border 简写与 background-image 渐变中的字面量颜色', () => {
    const problems = scanSource(
      `.card {\n  border: 1px solid #ff0000;\n  background-image: linear-gradient(#00ff00, #0000ff);\n}\n`,
      'src/Probe.css',
    )

    expect(problems).toHaveLength(2)
    expect(problems.join('\n')).toContain('border: 1px solid #ff0000')
    expect(problems.join('\n')).toContain('background-image: linear-gradient')
  })

  it('border 走变量不算违规，border-radius 也不该被当成 border', () => {
    const problems = scanSource(
      `.card {\n  border: 1px solid var(--line);\n  border-radius: 8px;\n  background-image: linear-gradient(var(--grad-a), var(--grad-b));\n}\n`,
      'src/Ok.css',
    )

    expect(problems).toEqual([])
  })
})
