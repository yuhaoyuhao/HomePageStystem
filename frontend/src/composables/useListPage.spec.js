import { describe, expect, it, vi } from 'vitest'
import { useListPage } from './useListPage'

const deferred = () => {
  const result = {}
  result.promise = new Promise((resolve, reject) => {
    result.resolve = resolve
    result.reject = reject
  })
  return result
}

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
    expect(fetcher).toHaveBeenCalledWith({ page: 1, page_size: 20 }, { silent: true })

    page.query.keyword = '张三'
    await page.load()
    expect(fetcher).toHaveBeenLastCalledWith({ page: 1, page_size: 20, keyword: '张三' }, { silent: true })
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
    expect(fetcher).toHaveBeenLastCalledWith({ page: 1, page_size: 20, status: 'paid' }, { silent: true })
  })

  it('翻页保持当前页', async () => {
    const fetcher = vi.fn(async () => ({ items: [], total: 100 }))
    const page = useListPage(fetcher, { immediate: false })
    page.query.page = 4
    await page.load()
    expect(fetcher).toHaveBeenCalledWith({ page: 4, page_size: 20 }, { silent: true })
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

  it('只提交最新请求，旧响应晚到也不能覆盖 loading/error', async () => {
    const requests = []
    const fetcher = vi.fn(() => {
      const current = deferred()
      requests.push(current)
      return current.promise
    })
    const page = useListPage(fetcher, { immediate: false })

    const first = page.load()
    const second = page.load()
    expect(page.loading.value).toBe(true)

    requests[1].resolve({ items: ['new'], total: 1 })
    await second
    expect(page.items.value).toEqual(['new'])
    expect(page.loading.value).toBe(false)
    expect(page.error.value).toBeNull()
    expect(page.appliedQuery.value).toEqual({ page: 1, page_size: 20 })

    requests[0].reject(new Error('old request failed'))
    await first
    expect(page.items.value).toEqual(['new'])
    expect(page.loading.value).toBe(false)
    expect(page.error.value).toBeNull()
  })

  it('只在获胜请求成功后记录 appliedQuery，失败保留上一份成功快照', async () => {
    const requests = []
    const fetcher = vi.fn(() => {
      const current = deferred()
      requests.push(current)
      return current.promise
    })
    const page = useListPage(fetcher, { immediate: false })

    page.query.keyword = '第一次'
    const first = page.load()
    page.query.keyword = '第二次'
    const second = page.load()
    requests[1].resolve({ items: ['second'], total: 1 })
    await second
    expect(page.appliedQuery.value).toEqual({ page: 1, page_size: 20, keyword: '第二次' })

    requests[0].resolve({ items: ['stale'], total: 1 })
    await first
    expect(page.appliedQuery.value).toEqual({ page: 1, page_size: 20, keyword: '第二次' })

    page.query.keyword = '失败查询'
    const failed = page.load()
    requests[2].reject(new Error('network'))
    await failed
    expect(page.error.value).toBeInstanceOf(Error)
    expect(page.appliedQuery.value).toEqual({ page: 1, page_size: 20, keyword: '第二次' })
  })

  it('loading 在请求结束后一定归位', async () => {
    const page = useListPage(async () => {
      throw new Error('x')
    }, { immediate: false })
    await page.load()
    expect(page.loading.value).toBe(false)
  })

  it('当前页被删空时退到最后一页再查一次，不停在空页', async () => {
    // 共 41 条、每页 20 条，原本停在第 3 页；删掉第 3 页唯一一条后只剩 40 条
    const fetcher = vi.fn(async ({ page }) => (page === 3 ? { items: [], total: 40 } : { items: [`p${page}`], total: 40 }))
    const list = useListPage(fetcher, { immediate: false })
    list.query.page = 3
    await list.load()
    expect(fetcher).toHaveBeenCalledTimes(2)
    expect(fetcher).toHaveBeenLastCalledWith({ page: 2, page_size: 20 }, { silent: true })
    expect(list.query.page).toBe(2)
    expect(list.items.value).toEqual(['p2'])
    expect(list.loading.value).toBe(false)
  })

  it('总数为 0 或已在第一页时不会反复回退', async () => {
    const empty = vi.fn(async () => ({ items: [], total: 0 }))
    const list = useListPage(empty, { immediate: false })
    list.query.page = 4
    await list.load()
    expect(empty).toHaveBeenCalledTimes(1)
    expect(list.items.value).toEqual([])

    const firstPage = vi.fn(async () => ({ items: [], total: 5 }))
    const first = useListPage(firstPage, { immediate: false })
    await first.load()
    expect(firstPage).toHaveBeenCalledTimes(1)
  })

  it('page_size 可配置', async () => {
    const fetcher = vi.fn(async () => [])
    const page = useListPage(fetcher, { immediate: false, pageSize: 50 })
    await page.load()
    expect(fetcher).toHaveBeenCalledWith({ page: 1, page_size: 50 }, { silent: true })
  })
})

describe('useListPage 地址栏同步', () => {
  it('查成功后把筛选和页码写进地址栏，默认值不写，别的参数保留', async () => {
    vi.resetModules()
    const replace = vi.fn(() => Promise.resolve())
    const route = { query: { tenant_id: '3' } }
    vi.doMock('vue-router', () => ({ useRouter: () => ({ replace }), useRoute: () => route }))
    const { useListPage: fresh } = await import('./useListPage')
    const { defineComponent, h } = await import('vue')
    const { mount, flushPromises } = await import('@vue/test-utils')
    const fetcher = vi.fn(() => Promise.resolve({ items: [], total: 0 }))
    let api
    mount(defineComponent({ setup() { api = fresh(fetcher, { syncRoute: true, keyword: '', status: '' }); return () => h('div') } }))
    await flushPromises()
    expect(replace).not.toHaveBeenCalled()
    api.query.keyword = '张三'
    api.query.page = 2
    await api.load()
    expect(replace).toHaveBeenLastCalledWith({ query: { tenant_id: '3', keyword: '张三', page: '2' } })
    // 页面监听靠它分辨「这是列表自己写的」：查「张三」的结果写进地址栏时，人可能已经又敲了字
    expect(api.isOwnRouteWrite({ tenant_id: '3', keyword: '张三', page: '2' })).toBe(true)
    expect(api.isOwnRouteWrite({ keyword: '李四' })).toBe(false)
    vi.doUnmock('vue-router')
  })

  it('结果回来时人已经去了别的页面：不再改地址栏，免得把那次跳转顶掉', async () => {
    vi.resetModules()
    const replace = vi.fn(() => Promise.resolve())
    const route = { path: '/bills', query: {} }
    vi.doMock('vue-router', () => ({ useRouter: () => ({ replace }), useRoute: () => route }))
    const { useListPage: fresh } = await import('./useListPage')
    const { defineComponent, h } = await import('vue')
    const { mount, flushPromises } = await import('@vue/test-utils')
    let resolveFetch
    const fetcher = vi.fn(() => new Promise((resolve) => { resolveFetch = resolve }))
    let api
    mount(defineComponent({ setup() { api = fresh(fetcher, { syncRoute: true, keyword: '', immediate: false }); return () => h('div') } }))
    api.query.keyword = '张'
    const pending = api.load()
    route.path = '/leases'
    route.query = { status: 'active' }
    resolveFetch({ items: [], total: 0 })
    await pending
    await flushPromises()
    expect(replace).not.toHaveBeenCalled()
    vi.doUnmock('vue-router')
  })
})
