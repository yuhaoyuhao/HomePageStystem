import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import AmountValue from './AmountValue.vue'

describe('所有页面共享金额显示', () => {
  it.each([[0, '¥0.00'], [800, '¥800.00'], ['800.5', '¥800.50'], [11362.900000000001, '¥11,362.90'], [-30.1, '−¥30.10'], [-0, '¥0.00'], [null, '—']])('金额 %s 格式为 %s', (value, expected) => {
    expect(mount(AmountValue, { props: { value } }).text()).toBe(expected)
  })
})
