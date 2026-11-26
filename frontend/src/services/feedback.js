import { reactive } from 'vue'

export const feedbackState = reactive({ requests: [] })
let toastSink
let sessionVersion
const pendingToasts = []
let sequence = 0

export function connectToasts(sink, getSessionVersion) {
  toastSink = sink
  sessionVersion = getSessionVersion
  pendingToasts.splice(0).forEach(sink)
  return () => {
    if (toastSink === sink) {
      toastSink = undefined
      sessionVersion = undefined
    }
  }
}

function publish(color, message, options = {}) {
  const title = String(message)
  // 错误提示常驻不消失：同一句话用同一个 id，Nuxt UI 会合并成一条，网络抖动时不叠出一列（D-03）
  const id = color === 'error' ? `error:${title}` : String(++sequence)
  const entry = { id, color, title, duration: color === 'error' ? 0 : 5000 }
  // 成功提示带一个画出来的勾（index.css 的 .toast-check）：操作成了，要有一个看得见的回应
  if (color === 'success') Object.assign(entry, { icon: 'i-lucide-check', ui: { icon: 'toast-check' } })
  // 能收回的操作不先问「确定吗」，做完在提示上给「撤销」：按下去有回应，再按能收回。
  // 多留几秒，给人看清楚再决定；点过一次就不再响应，连点不会撤两遍
  if (typeof options.undo === 'function') {
    const version = sessionVersion?.()
    let used = false
    entry.duration = 8000
    entry.actions = [{
      label: options.undoLabel || '撤销', color: 'neutral', variant: 'outline',
      onClick: () => {
        if (used || sessionVersion?.() !== version) return
        used = true
        return options.undo()
      },
    }]
  }
  if (toastSink) toastSink(entry)
  else {
    pendingToasts.push(entry)
    if (pendingToasts.length > 5) pendingToasts.shift()
  }
}
/** options.undo：给提示加一个「撤销」按钮（options.undoLabel 可改文字） */
export const notify = {
  success: (message, options) => publish('success', message, options),
  error: (message) => publish('error', message),
  warning: (message, options) => publish('warning', message, options),
  info: (message, options) => publish('info', message, options),
}

function ask(kind, message, options) {
  return new Promise((resolve) => feedbackState.requests.push({
    id: ++sequence, kind, message, options, resolve,
  }))
}
export const confirmAction = (message, options = {}) => ask('confirm', message, options)
export const promptAction = (message, options = {}) => ask('prompt', message, options)

export function settleRequest(id, answer) {
  const request = feedbackState.requests[0]
  if (!request || request.id !== id) return
  feedbackState.requests.shift()
  request.resolve(answer)
}
