import { reactive } from 'vue'

export const feedbackState = reactive({ requests: [] })
let toastSink
const pendingToasts = []
let sequence = 0

export function connectToasts(sink) {
  toastSink = sink
  pendingToasts.splice(0).forEach(sink)
  return () => { if (toastSink === sink) toastSink = undefined }
}

function publish(color, message) {
  const entry = { id: String(++sequence), color, title: String(message), duration: color === 'error' ? 0 : 5000 }
  if (toastSink) toastSink(entry)
  else {
    pendingToasts.push(entry)
    if (pendingToasts.length > 5) pendingToasts.shift()
  }
}
export const notify = {
  success: (message) => publish('success', message),
  error: (message) => publish('error', message),
  warning: (message) => publish('warning', message),
  info: (message) => publish('info', message),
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
