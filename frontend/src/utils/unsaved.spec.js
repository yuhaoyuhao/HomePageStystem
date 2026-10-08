import { describe, expect, it } from 'vitest'
import { hasUnsavedChanges, registerUnsaved } from './unsaved'

describe('unsaved 登记', () => {
  it('任一页面报告有未保存修改即为真；注销后不再计入；判断函数抛错按没有处理', () => {
    let dirty = false
    const off = registerUnsaved(() => dirty)
    const offBroken = registerUnsaved(() => { throw new Error('x') })
    expect(hasUnsavedChanges()).toBe(false)
    dirty = true
    expect(hasUnsavedChanges()).toBe(true)
    off()
    offBroken()
    expect(hasUnsavedChanges()).toBe(false)
  })
})
