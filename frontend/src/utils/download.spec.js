import { afterEach, describe, expect, it, vi } from 'vitest'
import { REVOKE_DELAY_MS, saveBlob } from './download'

describe('saveBlob', () => {
  afterEach(() => vi.useRealTimers())

  it('点击之后延后释放 blob 链接（同步释放时 Safari 拿不到文件，C-22）', () => {
    vi.useFakeTimers()
    const create = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x')
    const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function () {
      expect(this.download).toBe('a.xlsx')
      expect(document.body.contains(this)).toBe(true)
    })
    try {
      saveBlob(new Blob(['x']), 'a.xlsx')
      expect(click).toHaveBeenCalledTimes(1)
      expect(revoke).not.toHaveBeenCalled()
      vi.advanceTimersByTime(REVOKE_DELAY_MS)
      expect(revoke).toHaveBeenCalledWith('blob:x')
    } finally {
      create.mockRestore(); revoke.mockRestore(); click.mockRestore()
    }
  })
})
