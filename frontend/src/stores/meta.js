import { defineStore } from 'pinia'
import { listCourtyards, listEnums, getConfig } from '../api'
import { applyEnums, syncBusinessClock } from '../utils/format'
import { notify } from '../services/feedback'

// 三份元数据合并成一句提示；同文案的错误提示会去重，切页重试失败也不会再叠一条
export const META_LOAD_FAILED = '基础数据加载失败，院落列表与参数可能不完整，请检查网络后刷新'

/**
 * 全站共享的静态数据：枚举、院落、业务参数。
 *
 * 改造前这三样没有归属：
 *  · 枚举的中文标签前端自己维护一份，后端加一个值前端静默显示原始 code；
 *  · 院落被 6 个页面各自 onMounted 拉一次（全系统最静态的数据，一个房东 2-3 条），
 *    账单页→合同页→抄表页三次切换 = 三次相同请求；
 *  · 改了业务参数别处不更新，代码里的提示原文就是「已保存，刷新页面生效」。
 */
export const useMetaStore = defineStore('meta', {
  state: () => ({
    enums: {},
    courtyards: [],
    config: {},
    ready: false,
    // 每种元数据独立记录就绪状态。某一项失败时，下次 ensure 只重试失败项，
    // 已经成功的结果继续供页面使用。
    resourceReady: { enums: false, courtyards: false, config: false },
    _inflight: null,
    _generation: 0,
  }),

  getters: {
    companyName: (s) => s.config.company_name?.value || '平房租房管理系统',
    manualBillKinds: (s) => s.enums.manual_bill_kinds || [],
    /** 「合同生效中」的状态集合（后端 LIVE_LEASE_STATUSES）：签约页据此禁选老租客 */
    liveLeaseStatuses: (s) => s.enums.live_lease_statuses || [],
    courtyardName: (s) => (id) => s.courtyards.find((c) => c.id === id)?.name || '',
    enumsReady: (s) => s.resourceReady.enums,
    courtyardsReady: (s) => s.resourceReady.courtyards,
    configReady: (s) => s.resourceReady.config,

    /**
     * 入库上限（ADR-0008：上限的唯一所有者是后端，前端只 import 不重抄）。
     * 来自 GET /config 的 `_limits`：金额/面积/读数取自 domain/limits.py，
     * 导入文件大小取自环境变量 IMPORT_MAX_MB。拿不到时回落到后端的默认值，
     * 保证 meta 未加载完时数字输入框（UInputNumber）也不会把 :max 变成 undefined。
     */
    limits: (s) => ({
      importMaxMb: s.config._limits?.import_max_mb ?? 2,
      moneyMax: s.config._limits?.money_max ?? 99999999.99,
      areaMax: s.config._limits?.area_max ?? 9999.99,
      readingMax: s.config._limits?.reading_max ?? 9999999999.99,
      // 入住人数（水费按人计）：domain/limits.py 的 ADULTS_* / CHILDREN_*
      // 回落值在 utils/headcount.js（headcountLimits），这里只透传
      adultsMin: s.config._limits?.adults_min,
      adultsMax: s.config._limits?.adults_max,
      childrenMin: s.config._limits?.children_min,
      childrenMax: s.config._limits?.children_max,
    }),
  },

  actions: {
    _syncReady() {
      this.ready = Object.values(this.resourceReady).every(Boolean)
    },

    /** 幂等：并发调用共用同一次请求，切页不重复拉。 */
    async ensure(force = false) {
      if (this._inflight && !force) return this._inflight

      const names = ['enums', 'courtyards', 'config']
      const loaders = { enums: listEnums, courtyards: listCourtyards, config: getConfig }
      const requested = force ? names : names.filter((name) => !this.resourceReady[name])
      if (!requested.length) return undefined

      const generation = this._generation + 1
      this._generation = generation
      // force 是显式刷新：三份都重新取，但保留旧值直到各自成功返回。
      for (const name of requested) this.resourceReady[name] = false
      this._syncReady()

      // 后台元数据静默加载：失败不各弹一条常驻红字（D-03），由 ready / resourceReady 交给页面表达
      const promise = Promise.allSettled(
        requested.map((name) => Promise.resolve().then(() => loaders[name]({ silent: true })))
      ).then((results) => {
        // reset 或新的 force 已经开始时，旧响应不能回写任何资源。
        if (this._generation !== generation) return
        results.forEach((result, index) => {
          const name = requested[index]
          if (result.status !== 'fulfilled') return
          if (name === 'enums') {
            this.enums = result.value
            applyEnums(result.value) // 后端新增枚举值时前端跟着走，不再显示原始 code
          } else if (name === 'courtyards') {
            this.courtyards = result.value
          } else {
            this.config = result.value
            syncBusinessClock(result.value?._now)
          }
          this.resourceReady[name] = true
        })
        this._syncReady()
        if (results.some((result) => result.status !== 'fulfilled')) notify.error(META_LOAD_FAILED)
      })
      this._inflight = promise
      promise.then(
        () => {
          if (this._generation === generation && this._inflight === promise) this._inflight = null
        },
        () => {
          if (this._generation === generation && this._inflight === promise) this._inflight = null
        },
      )
      return promise
    },

    /** 清空元数据并使所有尚未完成的响应失效，登录切换后可安全重新初始化。 */
    reset() {
      this._generation += 1
      this._inflight = null
      this.enums = {}
      this.courtyards = []
      this.config = {}
      this.resourceReady = { enums: false, courtyards: false, config: false }
      this.ready = false
    },

    /** 院落增删改后调用，让其余页面立刻看到新数据。 */
    async refreshCourtyards() {
      const generation = this._generation
      const courtyards = await listCourtyards()
      if (this._generation !== generation) return
      this.courtyards = courtyards
      this.resourceReady.courtyards = true
      this._syncReady()
    },

    /** 业务参数保存后调用，避免「刷新页面生效」。 */
    setConfig(config) {
      this.config = config
      syncBusinessClock(config?._now)
      this.resourceReady.config = true
      this._syncReady()
    },
  },
})
