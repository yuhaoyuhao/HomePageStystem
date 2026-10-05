import { describe, expect, it } from 'vitest'
import { childrenOrZero, headcountError, headcountText } from './headcount'

describe('入住人数（大人 / 小孩）', () => {
  it('大人 1-20、小孩 0-20 的整数合法，小孩留空按 0', () => {
    expect(headcountError(1, 0)).toBeNull()
    expect(headcountError(20, 20)).toBeNull()
    expect(headcountError(2, null)).toBeNull()
    expect(childrenOrZero(null)).toBe(0)
    expect(childrenOrZero(3)).toBe(3)
  })

  it('越界或非整数给中文提示', () => {
    expect(headcountError(0, 0)).toBe('大人数需为 1-20 的整数')
    expect(headcountError(null, 0)).toBe('大人数需为 1-20 的整数')
    expect(headcountError(1.5, 0)).toBe('大人数需为 1-20 的整数')
    expect(headcountError(2, 21)).toBe('小孩数需为 0-20 的整数')
    expect(headcountError(2, -1, '本月水费')).toBe('本月水费小孩数需为 0-20 的整数')
  })

  it('展示文字：小孩为 0 时不写小孩', () => {
    expect(headcountText(2, 0)).toBe('大人 2')
    expect(headcountText(2, 1)).toBe('大人 2 · 小孩 1')
    expect(headcountText(null, 1)).toBe('—')
  })
})
