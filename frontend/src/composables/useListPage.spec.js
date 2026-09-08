import { describe, expect, it, vi } from 'vitest'
import { useListPage } from './useListPage'

describe('useListPage', () => {
  it('把两种返回 shape 归一', async () => {
    // 后端有的接口返回 { items, total }，有的直接返回数组，
    // 改造前每个页面必须自己知道对面长什么样
    const paged = useListPage(async () => ({ items: [1, 2], total: 7, summary: { a: 1 } }), { immediate: false })
    await paged.load()
    expect(paged.items.value).toEqual([1, 2])
    expect(paged.total.value).toBe(7)
    expect(paged.summary.value).toEqual({ a: 1 })

    const bare = useListPage(async () => ['x', 'y', 'z'], { immediate: false })
    await bare.load()
    expect(bare.items.value).toEqual(['x', 'y', 'z'])
    expect(bare.total.value).toBe(3)
    expect(bare.summary.value).toEqual({})
  })

  it('空响应不会炸', async () => {
    const page = useListPage(async () => null, { immediate: false })
    await page.load()
    expect(page.items.value).toEqual([])
    expect(page.total.value).toBe(0)
  })

  it('不把空值发给后端', async () => {
    const fetcher = vi.fn(async () => [])
    const page = useListPage(fetcher, { immediate: false, keyword: '', status: null, courtyard_id: undefined })
    await page.load()
    expect(fetcher).toHaveBeenCalledWith({ page: 1, page_size: 20 })

    page.query.keyword = '张三'
    await page.load()
    expect(fetcher).toHaveBeenLastCalledWith({ page: 1, page_size: 20, keyword: '张三' })
  })

  it('改筛选条件后回到第一页', async () => {
    const fetcher = vi.fn(async () => ({ items: [], total: 0 }))
    const page = useListPage(fetcher, { immediate: false, status: '' })
    page.query.page = 5
    await page.reload()
    expect(page.query.page).toBe(1)

    page.query.page = 3
    await page.setQuery({ status: 'paid' })
    expect(page.query.page).toBe(1)
    expect(fetcher).toHaveBeenLastCalledWith({ page: 1, page_size: 20, status: 'paid' })
  })

  it('翻页保持当前页', async () => {
    const fetcher = vi.fn(async () => ({ items: [], total: 100 }))
    const page = useListPage(fetcher, { immediate: false })
    page.query.page = 4
    await page.load()
    expect(fetcher).toHaveBeenCalledWith({ page: 4, page_size: 20 })
  })

  it('失败时进错误态，重试后清掉', async () => {
    let fail = true
    const page = useListPage(async () => {
      if (fail) throw new Error('boom')
      return { items: [1], total: 1 }
    }, { immediate: false })

    await page.load()
    expect(page.error.value).toBeInstanceOf(Error)
    expect(page.loading.value).toBe(false)
    expect(page.loaded.value).toBe(false)

    fail = false
    await page.load()
    expect(page.error.value).toBeNull()
    expect(page.loaded.value).toBe(true)
    expect(page.items.value).toEqual([1])
  })

  it('loading 在请求结束后一定归位', async () => {
    const page = useListPage(async () => {
      throw new Error('x')
    }, { immediate: false })
    await page.load()
    expect(page.loading.value).toBe(false)
  })

  it('page_size 可配置', async () => {
    const fetcher = vi.fn(async () => [])
    const page = useListPage(fetcher, { immediate: false, pageSize: 50 })
    await page.load()
    expect(fetcher).toHaveBeenCalledWith({ page: 1, page_size: 50 })
  })
})
