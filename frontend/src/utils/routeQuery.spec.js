import { describe, expect, it } from 'vitest'
import { queryId, queryText } from './routeQuery'

describe('queryId', () => {
  it('只认正整数，其余一律 null', () => {
    expect(queryId('7')).toBe(7)
    expect(queryId(7)).toBe(7)
    expect(queryId(['9', '3'])).toBe(9)
    for (const bad of [undefined, null, '', '0', '-1', '1.5', 'abc', []]) expect(queryId(bad)).toBeNull()
  })
})

describe('queryText', () => {
  it('缺省给空串，数组取第一个', () => {
    expect(queryText(undefined)).toBe('')
    expect(queryText(null)).toBe('')
    expect(queryText(['张三', '李四'])).toBe('张三')
    expect(queryText('A101')).toBe('A101')
  })
})
