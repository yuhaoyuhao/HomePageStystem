import { describe, it, expect } from 'vitest'
import { highlightText, escapeHtml } from './highlight'

describe('escapeHtml HTML 转义', () => {
  it('转义全部五个危险字符', () => {
    expect(escapeHtml(`&<>"'`)).toBe('&amp;&lt;&gt;&quot;&#39;')
  })

  it('中文与数字不受影响', () => {
    expect(escapeHtml('账单管理 2026-09')).toBe('账单管理 2026-09')
  })

  it('<script> 被转义，无法形成可执行标签', () => {
    expect(escapeHtml('<script>alert(1)</script>')).not.toContain('<script>')
  })
})

describe('highlightText 命中高亮', () => {
  it('无查询词时只转义不高亮', () => {
    expect(highlightText('账单管理', '')).toBe('账单管理')
    expect(highlightText('账单管理', null)).toBe('账单管理')
  })

  it('命中则包 <mark>', () => {
    expect(highlightText('账单管理', '账单')).toBe('<mark>账单</mark>管理')
  })

  it('不命中则不产生 <mark>', () => {
    expect(highlightText('账单管理', '抄表')).toBe('账单管理')
  })

  it('大小写不敏感', () => {
    expect(highlightText('BillList', 'bill')).toBe('<mark>Bill</mark>List')
  })

  // ↓↓↓ 关键回归区：下面每一条都能真正抓住第一轮那个 bug ↓↓↓

  it('⚠️ 含 & 的文本：实体不被 <mark> 拦腰截断', () => {
    // 坏实现（先在原文定位再切转义串）会输出：Tom &a<mark>mp; J</mark>erry
    expect(highlightText('Tom & Jerry', 'jerry')).toBe('Tom &amp; <mark>Jerry</mark>')
  })

  it('⚠️ 查询词本身含 & 时同样正确', () => {
    // 坏实现会输出：A<mark>&</mark>amp;B
    expect(highlightText('A&B 房', '&')).toBe('A<mark>&amp;</mark>B 房')
  })

  it('⚠️ 输出里不会出现被截断的实体', () => {
    const out = highlightText('R&D 报销 D', 'D')
    // 合法实体必须完整出现，不能只出现一半
    expect(out).toContain('&amp;')
    expect(out).not.toMatch(/&(?!amp;|lt;|gt;|quot;|#39;)/)
  })

  it('⚠️ 输出里不出现裸的可执行标签', () => {
    const out = highlightText('<script>alert(1)</script>', 'script')
    expect(out).not.toContain('<script>')
    expect(out).toContain('&lt;')
  })

  it('⚠️ 引号实体同样不被截断', () => {
    expect(highlightText(`收据 "R-01"`, 'r-01')).toBe('收据 &quot;<mark>R-01</mark>&quot;')
    expect(highlightText("O'Brien", 'brien')).toBe('O&#39;<mark>Brien</mark>')
  })

  it('多次出现时只高亮第一处（行为确定，不随实现抖动）', () => {
    // 返回值是「已转义的 HTML 片段」，所以未命中的 & 也会变成 &amp; —— 这是对的
    expect(highlightText('账单 & 账单', '账单')).toBe('<mark>账单</mark> &amp; 账单')
  })

  it('空查询词与空白查询词都不产生空 <mark>', () => {
    expect(highlightText('账单', '')).not.toContain('<mark>')
    expect(highlightText('账单', '   ')).not.toContain('<mark>')
  })
})