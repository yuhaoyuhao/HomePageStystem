import { defineStore } from 'pinia'
import { listCourtyards, listEnums, getConfig } from '../api'
import { applyEnums } from '../utils/format'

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
    _inflight: null,
  }),

  getters: {
    companyName: (s) => s.config.company_name?.value || '平房租房管理系统',
    manualBillKinds: (s) => s.enums.manual_bill_kinds || [],
    courtyardName: (s) => (id) => s.courtyards.find((c) => c.id === id)?.name || '',
  },

  actions: {
    /** 幂等：并发调用共用同一次请求，切页不重复拉。 */
    async ensure(force = false) {
      if (this.ready && !force) return
      if (this._inflight) return this._inflight
      this._inflight = Promise.allSettled([listEnums(), listCourtyards(), getConfig()])
        .then(([enums, courtyards, config]) => {
          if (enums.status === 'fulfilled') {
            this.enums = enums.value
            applyEnums(enums.value) // 后端新增枚举值时前端跟着走，不再显示原始 code
          }
          if (courtyards.status === 'fulfilled') this.courtyards = courtyards.value
          if (config.status === 'fulfilled') this.config = config.value
          this.ready = true
        })
        .finally(() => {
          this._inflight = null
        })
      return this._inflight
    },

    /** 院落增删改后调用，让其余页面立刻看到新数据。 */
    async refreshCourtyards() {
      this.courtyards = await listCourtyards()
    },

    /** 业务参数保存后调用，避免「刷新页面生效」。 */
    setConfig(config) {
      this.config = config
    },
  },
})
