import { describe, expect, it } from 'vitest'
import { connectToasts, notify } from './feedback'

describe('反馈提示的可阅读时长', () => {
  it('错误提示等待手动关闭，普通成功提示自动结束', () => {
    const entries = []
    const disconnect = connectToasts(entry => entries.push(entry))
    try {
      notify.error('保存失败，请检查网络后重试')
      notify.success('保存成功')
      expect(entries.map(entry => [entry.title, entry.duration])).toEqual([
        ['保存失败，请检查网络后重试', 0], ['保存成功', 5000],
      ])
    } finally { disconnect() }
  })

  it('同一句错误提示用同一个 id（Nuxt UI 合并），成功提示各自独立（D-03）', () => {
    const entries = []
    const disconnect = connectToasts(entry => entries.push(entry))
    try {
      notify.error('请求失败（404）')
      notify.error('请求失败（404）')
      notify.error('另一句')
      notify.success('好')
      notify.success('好')
      const [a, b, c, d, e] = entries.map(entry => entry.id)
      expect(a).toBe(b)
      expect(c).not.toBe(a)
      expect(d).not.toBe(e)
    } finally { disconnect() }
  })
})

describe('提示上的「撤销」', () => {
  it('能撤回的操作给一个撤销按钮，多停留几秒，只响应一次', () => {
    const entries = []
    const disconnect = connectToasts(entry => entries.push(entry))
    try {
      let undone = 0
      notify.success('已解除 张三 的黑名单', { undo: () => { undone += 1 } })
      const [entry] = entries
      expect(entry.duration).toBe(8000)
      expect(entry.actions.map(action => action.label)).toEqual(['撤销'])
      entry.actions[0].onClick()
      entry.actions[0].onClick()
      expect(undone).toBe(1)
      notify.success('已保存')
      expect(entries[1].actions).toBeUndefined()
    } finally { disconnect() }
  })
})
