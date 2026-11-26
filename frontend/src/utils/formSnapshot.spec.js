import { describe, expect, it } from 'vitest'
import { reactive } from 'vue'
import { useFormSnapshot } from './formSnapshot'

describe('useFormSnapshot', () => {
  it('拍快照前不算改过；改了算，改回去不算', () => {
    const form = reactive({ name: '', phone: '' })
    const { take, clear, dirty } = useFormSnapshot(form)
    form.name = '张三'
    expect(dirty.value).toBe(false)
    take()
    expect(dirty.value).toBe(false)
    form.phone = '138'
    expect(dirty.value).toBe(true)
    form.phone = ''
    expect(dirty.value).toBe(false)
    form.phone = '138'
    clear()
    expect(dirty.value).toBe(false)
  })
})
