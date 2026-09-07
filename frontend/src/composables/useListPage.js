import { onMounted, reactive, ref } from 'vue'

/**
 * 分页列表的统一形态。
 *
 * 改造前这套 items/total/loading/query/load/分页绑定 在 5 个页面各写一遍，
 * el-pagination 的绑定有 4 处逐字符相同；加载与失败态更是有 6 种互不相同的表达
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
    loading.value = true
    error.value = null
    try {
      const data = normalize(await fetcher(params()))
      items.value = data.items
      total.value = data.total
      summary.value = data.summary
      loaded.value = true
    } catch (e) {
      error.value = e
    } finally {
      loading.value = false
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

  if (immediate) onMounted(load)

  return { items, total, summary, loading, loaded, error, query, load, reload, setQuery }
}
