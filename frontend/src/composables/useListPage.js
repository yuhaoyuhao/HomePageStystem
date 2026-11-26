import { getCurrentInstance, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { queryId } from '../utils/routeQuery'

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
 * @param {object} options page_size / immediate / syncRoute / 其余作为查询条件初值
 *
 * syncRoute：每次查成功后把筛选和页码写进地址栏（router.replace，不新增历史）。
 * 点进详情再返回、刷新页面、把链接发给别人，看到的都是同一批数据，而不是回到默认第 1 页。
 * routeFilters 把当前地址转成该页面的筛选条件，分页和地址回写由列表统一处理。
 */
export function useListPage(fetcher, options = {}) {
  const { pageSize = 20, immediate = true, syncRoute = false, routeFilters, ...initial } = options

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

  const instance = getCurrentInstance()
  const router = syncRoute && instance ? useRouter() : null
  const route = syncRoute && instance ? useRoute() : null
  const readRoute = () => {
    const page = queryId(route?.query.page)
    const size = queryId(route?.query.page_size)
    return {
      ...routeFilters?.(route?.query || {}),
      page: Number.isSafeInteger(page) ? page : 1,
      page_size: size && size <= 200 ? size : pageSize,
    }
  }
  const query = reactive({ page: 1, page_size: pageSize, ...initial, ...(route ? readRoute() : {}) })
  const ownedKeys = Object.keys(query)
  let requestedKeyword
  let keywordTimer
  // 这个列表所在的页面：结果回来时人已经点去别的页面了，就别再改地址栏（会把那次跳转顶掉）
  const ownPath = route?.path
  const ownedOf = (source) => JSON.stringify(ownedKeys.map((key) => (source?.[key] == null ? '' : String(source[key]))))
  let lastWritten = null
  /** 地址栏里这一组筛选是不是这个列表自己刚写进去的 */
  const isOwnRouteWrite = (routeQuery) => lastWritten !== null && ownedOf(routeQuery) === lastWritten

  const writeRoute = (applied) => {
    if (!router?.replace || !route || route.path !== ownPath) return
    const next = { ...route.query }
    for (const key of ownedKeys) {
      const value = applied[key]
      const isDefault = (key === 'page' && Number(value) === 1) || (key === 'page_size' && Number(value) === pageSize)
      if (value === undefined || isDefault) delete next[key]
      else next[key] = String(value)
    }
    const same = Object.keys(next).length === Object.keys(route.query).length
      && Object.entries(next).every(([key, value]) => String(route.query[key]) === value)
    if (!same) {
      lastWritten = ownedOf(next)
      router.replace({ query: next }).catch(() => {})
    }
  }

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
    clearTimeout(keywordTimer)
    const currentRequest = ++requestId
    const requestParams = params()
    requestedKeyword = requestParams.keyword
    loading.value = true
    error.value = null
    try {
      // 静默：失败由页面的 LoadState 说（带原因、给重试），不再同时弹一条红色提示
      const data = normalize(await fetcher({ ...requestParams }, { silent: true }))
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
      writeRoute(requestParams)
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
  if (instance) {
    if (route && routeFilters) {
      watch(() => query.keyword, (keyword) => {
        clearTimeout(keywordTimer)
        if ((keyword || '') !== (requestedKeyword || '')) keywordTimer = setTimeout(reload, 300)
      })
      watch(() => ownedOf(route.query), () => {
        if (route.path !== ownPath) return
        const own = isOwnRouteWrite(route.query)
        lastWritten = null
        if (own) return
        const restored = readRoute()
        if (ownedOf(restored) === ownedOf(query)) return
        Object.assign(query, restored)
        load()
      })
    }
    if (immediate) onMounted(load)
    onBeforeUnmount(() => {
      clearTimeout(keywordTimer)
      disposed = true
      requestId += 1
    })
  }

  return { items, total, summary, loading, loaded, error, appliedQuery, query, load, reload, setQuery, isOwnRouteWrite }
}
