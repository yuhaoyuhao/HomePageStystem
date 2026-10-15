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
    // 示例色用 --primary-ink 而不是 --primary：后者是填充色，当文字色会被新的语义规则拦下
    // （见下面「填充色不得当文字色」那条）。这里测的是「走变量合法」这件事本身。
    const problems = scanSource(
      `<template>\n  <div style="font-size:var(--fs-sm);color:var(--text-title);padding:var(--sp-2)" />\n  <div :style="{ fontSize: 'calc(var(--fs-sm) + 1px)', color: 'var(--primary-ink)', padding: 'var(--sp-2)' }" />\n  <div style="margin:-38px" /> <!-- token-ok: 收据页叠压布局 -->\n</template>`,
      'src/Allowed.vue',
    )

    expect(problems).toEqual([])
  })

  // 回归：规则要拦的不是「写死颜色」，而是「拿填充色当文字色」——
  // --primary 作正文只有 3.48:1，文字必须走 --primary-ink。这条不锁死，以后又会漂回去。
  it('拦截把填充色 --primary 当文字色，但不误伤同色做填充', () => {
    const bad = scanSource(
      `.a { color: var(--primary); }\n.b { background: var(--primary); }\n.c { border-color: var(--primary); }\n.d:focus-visible { outline: 2px solid var(--primary); }\n`,
      'src/Probe.css',
    )

    expect(bad).toHaveLength(2)  // color 与 outline 各一处；background/border-color 不误伤
    expect(bad[0]).toContain('把填充色 --primary 当文字/轮廓色')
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
      `.card {\n  border: 1px solid var(--line);\n  border-radius: var(--radius-control);\n  background-image: linear-gradient(var(--grad-a), var(--grad-b));\n}\n`,
      'src/Ok.css',
    )

    expect(problems).toEqual([])
  })

  // 回归（D-09）：评审用探针实测这些写法都能绕过旧检查器
  it('!important、rem/em、逻辑属性、border-top、outline、具名颜色、圆角、z-index 都要拦', () => {
    const probes = [
      'font-size: 13px !important;', 'font-size: 0.8rem;', 'top: 8px !important;', 'padding-inline: 12px;',
      'margin-block: 12px;', 'inset: 8px;', 'gap: 0.75rem;', 'border-top: 1px solid #e2e8f0;',
      'outline: 2px solid #f00;', 'color: red;', 'border-radius: 8px;', 'z-index: 999;',
    ]
    for (const probe of probes) {
      expect(scanSource(`.probe { ${probe} }\n`, 'src/Probe.css'), probe).toHaveLength(1)
    }
  })

  it('圆形 / 胶囊圆角与组件内部的低层级放行', () => {
    const problems = scanSource(
      `.a { border-radius: 50%; z-index: 2; }\n.b { border-radius: 999px; z-index: var(--z-toast); }\n.c { inset: 0; padding-inline: var(--sp-1); }\n`,
      'src/Ok.css',
    )
    expect(problems).toEqual([])
  })

  it('模板 class 里的 Tailwind 任意值要拦，普通工具类不拦', () => {
    const problems = scanSource(
      `<template>\n  <div class="flex text-[13px] p-[10px] bg-[#fff] md:mt-[3px] items-center" />\n</template>`,
      'src/Arbitrary.vue',
    )
    expect(problems).toHaveLength(4)
    expect(problems.join('\n')).toContain('text-[13px]')
    expect(problems.join('\n')).toContain('md:mt-[3px]')
  })
})
