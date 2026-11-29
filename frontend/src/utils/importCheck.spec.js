import { describe, expect, it } from 'vitest'
import { scanSource } from '../../scripts/check-imports.mjs'

describe('check-imports 模板绑定检查', () => {
  it('保留传统 Options API 从 mixin 注入模板字段的能力', () => {
    const src = '<script>export default {mixins: [{data: () => ({fromMixin: 1})}]}</script><template>{{ fromMixin }}</template>'
    expect(scanSource(src, 'src/Options.vue')).toEqual([])
  })

  it('检查没有 script 的纯模板 SFC', () => {
    const problems = scanSource(
      '<template><span>{{ missing }}</span></template>',
      'src/Pure.vue',
    )

    expect(problems).toEqual(['src/Pure.vue 模板使用但未定义: missing'])
  })

  it('只允许 Vue / Router 的公开上下文属性', () => {
    const problems = scanSource(
      '<template><span>{{ $route.path }} {{ $slots.footer }} {{ $rouet }}</span></template>',
      'src/Context.vue',
    )

    expect(problems).toEqual(['src/Context.vue 模板使用但未定义: $rouet'])
  })

  it('交给编译器处理命名别名和 v-slot 作用域', () => {
    const source = [
      '<template>',
      '  <X #default="{ item }">',
      '    <button @click="save($event)">{{ item }} {{ format }}</button>',
      '  </X>',
      '</template>',
      '<script setup>',
      "import { formatDate as format } from '../utils/format'",
      'const save = () => {}',
      '</script>',
    ].join('\n')
    const problems = scanSource(source, 'src/Scoped.vue')

    expect(problems).toEqual([])
  })

  it('事件处理器外的 $event 没有绑定', () => {
    expect(scanSource('<template><button :disabled="!$event" /></template>', 'src/Event.vue'))
      .toEqual(['src/Event.vue 模板使用但未定义: $event'])
  })
})
