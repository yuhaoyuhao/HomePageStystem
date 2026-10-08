import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const api = vi.hoisted(() => ({
  listEnums: vi.fn(),
  listCourtyards: vi.fn(),
  getConfig: vi.fn(),
}))

const feedback = vi.hoisted(() => ({ notify: { error: vi.fn() } }))

vi.mock('../api', () => api)
vi.mock('../utils/format', () => ({ applyEnums: vi.fn(), syncBusinessClock: vi.fn() }))
vi.mock('../services/feedback', () => feedback)

const { useMetaStore, META_LOAD_FAILED } = await import('./meta')

const deferred = () => {
  const result = {}
  result.promise = new Promise((resolve, reject) => {
    result.resolve = resolve
    result.reject = reject
  })
  return result
}

describe('useMetaStore', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    api.listEnums.mockResolvedValue({ bill_status: {} })
    api.listCourtyards.mockResolvedValue([{ id: 1, name: '一号院' }])
    api.getConfig.mockResolvedValue({ company_name: { value: '平房' } })
  })

  it('部分资源失败时保留成功结果，并在下次 ensure 只重试失败资源', async () => {
    api.listCourtyards.mockResolvedValueOnce([{ id: 1, name: '已成功' }])
    api.getConfig.mockRejectedValueOnce(new Error('config down'))
    const store = useMetaStore()

    await store.ensure()
    // D-03：后台请求静默，失败合并成一句提示，而不是每个请求各弹一条
    for (const loader of [api.listEnums, api.listCourtyards, api.getConfig]) {
      expect(loader).toHaveBeenCalledWith({ silent: true })
    }
    expect(feedback.notify.error).toHaveBeenCalledTimes(1)
    expect(feedback.notify.error).toHaveBeenCalledWith(META_LOAD_FAILED)
    expect(store.courtyards).toEqual([{ id: 1, name: '已成功' }])
    expect(store.courtyardsReady).toBe(true)
    expect(store.configReady).toBe(false)
    expect(store.ready).toBe(false)

    await store.ensure()
    expect(api.listEnums).toHaveBeenCalledTimes(1)
    expect(api.listCourtyards).toHaveBeenCalledTimes(1)
    expect(api.getConfig).toHaveBeenCalledTimes(2)
    expect(store.configReady).toBe(true)
    expect(store.ready).toBe(true)
  })

  it('force 会启动新一代请求，旧响应不能覆盖它', async () => {
    const firstEnums = deferred()
    const firstCourtyards = deferred()
    const firstConfig = deferred()
    api.listEnums.mockReturnValueOnce(firstEnums.promise).mockResolvedValue({ version: 2 })
    api.listCourtyards.mockReturnValueOnce(firstCourtyards.promise).mockResolvedValue([{ id: 2 }])
    api.getConfig.mockReturnValueOnce(firstConfig.promise).mockResolvedValue({ version: 2 })
    const store = useMetaStore()

    const first = store.ensure()
    await Promise.resolve()
    const second = store.ensure(true)
    await second
    expect(store.enums).toEqual({ version: 2 })
    expect(store.courtyards).toEqual([{ id: 2 }])
    expect(store.config).toEqual({ version: 2 })

    firstEnums.resolve({ version: 1 })
    firstCourtyards.resolve([{ id: 1 }])
    firstConfig.resolve({ version: 1 })
    await first
    expect(store.enums).toEqual({ version: 2 })
    expect(store.courtyards).toEqual([{ id: 2 }])
    expect(store.config).toEqual({ version: 2 })
  })

  it('reset 会使未完成请求失效，响应回来后仍保持空缓存', async () => {
    const pending = deferred()
    api.listEnums.mockReturnValueOnce(pending.promise)
    const store = useMetaStore()
    const loading = store.ensure()
    await Promise.resolve()
    store.reset()
    pending.resolve({ version: 'old' })
    await loading
    expect(store.enums).toEqual({})
    expect(store.resourceReady.enums).toBe(false)
    expect(store.ready).toBe(false)
  })
})
