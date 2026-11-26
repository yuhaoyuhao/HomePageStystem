import { reactive, watch } from 'vue'
import { flipMove } from '../utils/motion'

/**
 * 清单里按住拖柄上下拖动、改变一行的位置。
 *
 * 用指针事件而不是 HTML5 拖放：后者在手机触摸屏上不起作用，而抄表多半在手机上做。
 * 鼠标、手指、笔走同一套（拖柄元素要 touch-action: none，不然手指一动页面就跟着滚）。
 *
 * 跟手：按住的那一行 1:1 跟着指针走（直接写 transform，不带过渡），其余的行按落点让出位置
 * （它们自己的 transition 负责滑开）；松手由 utils/motion 的 flipMove 把这一行从指针处落到新位置。
 * 落位途中再按住任何一行，都从它当时看得见的位置接着拖。
 *
 * - listEl：装着各行的容器（ref），按它的子元素定位落点（drag.over）
 * - canDrag：现在能不能拖（有没保存的改动时不让拖）；不能拖时松手没有任何效果，onBlocked 说明原因
 * - onMove(from, to)：松手时调用，把第 from 行移到第 to 行的位置
 */
export function useDragReorder({ listEl, canDrag = () => true, onBlocked, onMove }) {
  const drag = reactive({ from: -1, over: -1 })
  let pointerId = null
  // 按下时量一次：各行在容器内容里的位置（不随拖动重量——别的行让位后它们的矩形已经被位移改过了）
  let rows = [], slots = [], listTop = 0, grab = 0, step = 0, lastY = 0, frame = 0, edgeFrame = 0

  const raf = typeof requestAnimationFrame === 'function' ? requestAnimationFrame : null
  const box = () => listEl.value
  const contentY = (clientY) => clientY - listTop + (box()?.scrollTop || 0)

  const reset = () => {
    pointerId = null
    drag.from = -1; drag.over = -1
    if (frame && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(frame)
    if (edgeFrame && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(edgeFrame)
    frame = 0; edgeFrame = 0
  }
  watch(listEl, reset)

  // 拖着的那一行的中心落在哪一行的范围里，就落在哪一行；拖过了最后一行就算最后一行
  const overAt = () => {
    const from = drag.from
    const center = contentY(lastY) - grab + slots[from].height / 2
    const at = slots.findIndex((slot) => center < slot.bottom)
    return at < 0 ? slots.length - 1 : at
  }

  const paint = () => {
    frame = 0
    const { from, over } = drag
    if (from < 0) return
    rows.forEach((row, i) => {
      if (!row.style) return
      if (i === from) { row.style.transform = `translateY(${contentY(lastY) - grab - slots[from].top}px)`; return }
      const shift = from < over && i > from && i <= over ? -step : from > over && i < from && i >= over ? step : 0
      row.style.transform = shift ? `translateY(${shift}px)` : ''
    })
  }
  const schedule = () => { if (!raf) paint(); else if (!frame) frame = raf(paint) }

  // 容器自己能滚（行多时）：拖到上下边缘附近就顺着滚；指针停在边上不动也接着滚，不然拖不到看不见的行
  const EDGE = 24, SPEED = 8
  const edgeStep = () => {
    const el = box()
    if (!el || drag.from < 0) return false
    const { top, bottom } = el.getBoundingClientRect()
    if (lastY < top + EDGE) el.scrollTop -= SPEED
    else if (lastY > bottom - EDGE) el.scrollTop += SPEED
    else return false
    drag.over = overAt()
    return true
  }
  const edgeLoop = () => {
    edgeFrame = 0
    if (edgeStep()) { paint(); edgeFrame = raf(edgeLoop) }
  }

  const start = (event, index) => {
    if (event.button || drag.from >= 0) return
    if (!canDrag()) { onBlocked?.(); return }
    event.preventDefault?.() // 免得拖的时候把文字选中
    const el = box()
    rows = [...(el?.children || [])]
    if (!rows[index]) return
    listTop = el.getBoundingClientRect?.().top || 0
    // 量的是「看得见」的位置：上一次落位还没播完时，从它当时所在的地方接着拖
    slots = rows.map((row) => {
      const rect = row.getBoundingClientRect()
      return { top: rect.top - listTop + (el.scrollTop || 0), bottom: rect.bottom - listTop + (el.scrollTop || 0), height: rect.bottom - rect.top }
    })
    // 别的行要让出的距离：这一行的高度加行间距
    const gap = slots.length > 1 ? Math.max(0, slots[1].top - slots[0].bottom) : 0
    step = slots[index].height + gap
    lastY = event.clientY
    grab = contentY(lastY) - slots[index].top
    rows.forEach((row) => { if (row.style) row.style.transition = '' })
    drag.from = index
    pointerId = event.pointerId
    drag.over = index
    event.currentTarget?.setPointerCapture?.(event.pointerId) // 指针移出拖柄也继续收到事件
  }

  const move = (event) => {
    if (drag.from < 0 || event.pointerId !== pointerId) return
    lastY = event.clientY
    // 先顺着滚一步（同步：手在动时每次移动都滚），再按滚过之后的位置算落点
    const scrolled = edgeStep()
    if (scrolled && raf && box() instanceof Element && !edgeFrame) edgeFrame = raf(edgeLoop)
    drag.over = overAt()
    schedule()
  }

  // 松手（或取消）：把位移交给 flipMove 落位。没换位置时就是滑回原处
  const settle = (from, over) => {
    const el = box()
    const clear = () => rows.forEach((row) => { if (row.style) row.style.transform = '' })
    const moving = from >= 0 && over >= 0 && over !== from
    if (!el || !(el instanceof Element)) { clear(); if (moving) onMove?.(from, over); return }
    flipMove(el, () => { clear(); if (moving) onMove?.(from, over) })
  }

  const end = (event) => {
    if (event && event.pointerId !== pointerId) return
    const { from, over } = drag
    reset()
    if (from >= 0) settle(from, over)
  }
  const cancel = (event) => {
    if (event && event.pointerId !== pointerId) return
    const { from } = drag
    reset()
    if (from >= 0) settle(from, from)
  }

  return { drag, start, move, end, cancel }
}
