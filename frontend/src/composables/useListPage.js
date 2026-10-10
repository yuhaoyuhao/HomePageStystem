import { getCurrentInstance, onBeforeUnmount, onMounted, reactive, ref } from 'vue'

/**
 * 分页列表的统一形态。
 *
 * 改造前这套 items/total/loading/query/load/分页绑定 在 5 个页面各写一遍，
 * 分页组件的绑定有 4 处逐字符相同；加载与失败态更是有 6 种互不相同的表达
 * （只有 loaded / loaded+loadFailed / 只有 loadFailed / ready+loadError / loading+error / 全无），
 * 想给全站列表加一个失败重试要改 5 处。
 *
 * 返回 shape 也在这里归一：后端有的接口返回 { items, total }，有的直接返回数组，
 * 以前每个页面必须自己知道对面长什么样。
 */
const normalize = (data) => {
  if (Array.isArray(data)) return { items: data, total: data.length, summary: {} }
  if (!data || typeof data !== 'object') return { items: [], total: 0, summary: {} }
  return {
    items: data.items ?? [],
    total: data.total ?? (data.items ? data.items.length : 0),
    summary: data.summary ?? {},
  }
}

/**
 * @param {(params: object) => Promise<any>} fetcher 接收查询参数，返回列表数据
 * @param {object} options page_size / immediate / 其余作为查询条件初值
 */
export function useListPage(fetcher, options = {}) {
  const { pageSize = 20, immediate = true, ...initial } = options

  const items = ref([])
  const total = ref(0)
  const summary = ref({})
  const loading = ref(false)
  // loaded 用于首次加载的骨架屏；error 用于失败态重试。两者分开，页面不用再自创第三种状态名
  const loaded = ref(false)
  const error = ref(null)
  // 最近一次成功请求实际使用的查询参数。列表输入可以在请求前继续变化，
  // 调用方需要用这份快照执行导出或描述汇总，不能拿尚未应用的新输入冒充当前结果。
  const appliedQuery = ref(null)
  let requestId = 0
  let disposed = false

  const query = reactive({ page: 1, page_size: pageSize, ...initial })

  /** 空串与 null 不发给后端，省得每个页面自己写 `|| undefined` */
  const params = () => {
    const out = {}
    for (const [k, v] of Object.entries(query)) {
      if (v !== '' && v !== null && v !== undefined) out[k] = v
    }
    return out
  }

  const load = async () => {
    if (disposed) return
    const currentRequest = ++requestId
    const requestParams = params()
    loading.value = true
    error.value = null
    try {
      const data = normalize(await fetcher({ ...requestParams }))
      if (disposed || currentRequest !== requestId) return
      // 删除/收款后最后一页被清空：退到实际存在的最后一页再查，不停在空页上
      const lastPage = Math.max(1, Math.ceil(data.total / (Number(query.page_size) || pageSize)))
      if (!data.items.length && data.total > 0 && query.page > lastPage) {
        query.page = lastPage
        return await load()
      }
      items.value = data.items
      total.value = data.total
      summary.value = data.summary
      loaded.value = true
      appliedQuery.value = { ...requestParams }
    } catch (e) {
      if (disposed || currentRequest !== requestId) return
      error.value = e
    } finally {
      if (!disposed && currentRequest === requestId) loading.value = false
    }
  }

  /** 改了筛选条件后回到第一页再查 */
  const reload = () => {
    query.page = 1
    return load()
  }

  const setQuery = (patch) => {
    Object.assign(query, patch)
    return reload()
  }

  // immediate:false 允许页面或测试在 setup 外显式调用 load；只有真正处在组件
  // setup 中时才注册生命周期钩子，避免外部调用收到 Vue 的生命周期警告。
  const instance = getCurrentInstance()
  if (instance) {
    if (immediate) onMounted(load)
    onBeforeUnmount(() => {
      disposed = true
      requestId += 1
    })
  }

  return { items, total, summary, loading, loaded, error, appliedQuery, query, load, reload, setQuery }
}
