import { describe, expect, it } from 'vitest'
import { queryId, querySnapshot, queryText } from './routeQuery'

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

describe('querySnapshot', () => {
  it('按键排序且保留特殊字符与重复参数', () => {
    expect(querySnapshot({ keyword: 'a&b=c', tab: 'income' })).toBe(querySnapshot({ tab: 'income', keyword: 'a&b=c' }))
    expect(querySnapshot({ keyword: 'a&b=c', tab: ['income', 'vacancy'] })).toContain('a&b=c')
    expect(querySnapshot({ keyword: 'a&b=c', tab: ['income', 'vacancy'] })).not.toBe(querySnapshot({ keyword: 'a&b=c', tab: ['vacancy', 'income'] }))
  })
})
