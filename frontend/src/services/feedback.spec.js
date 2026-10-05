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
})
