import { onBeforeUnmount, ref, unref, watch } from 'vue'
import { DURATION, easeOutCubic, prefersReducedMotion } from '../utils/motion'
import { toAmount } from '../utils/format'

/**
 * 数值过渡：目标值变化时，从当前显示值平滑走到新值。
 *
 * 只负责「从多少走到多少」；怎么显示（金额 / 百分比 / 比率）是 utils/format.js 的事，
 * 组件不要在这里拼字符串——格式规则只有 format.js 一个所有者。
 * 取数口径也用它那份 toAmount（「无数据」不是 0），不要另写一份。
 *
 * - 首次不动画：挂载时直接是终值（首屏从 0 滚上来太吵）
 * - 无数据 → 有值也不动画：那是「内容出现」不是「数值变化」，
 *   从 0 滚上来会让读者把中间态当成真实余额（财务数字尤其不能这样）
 * - 可中断：新目标到来时从当前值接着走，不跳回起点
 * - 减少动效：直接跳终值
 *
 * @param {import('vue').Ref<number|string|null>|(() => number|string|null)} source 目标值（ref 或取值函数）
 * @param {{duration?: number}} options duration 单位秒
 */
export function useCountUp(source, options = {}) {
  const duration = options.duration ?? DURATION.enter
  const read = () => (typeof source === 'function' ? source() : unref(source))
  const current = ref(toAmount(read()))

  let frame = 0
  let from = current.value ?? 0
  let to = current.value ?? 0
  /** 动画起点时间：用 rAF 自己的时间戳，不要用 performance.now() */
  let startedAt = null

  const stop = () => {
    if (frame) {
      cancelAnimationFrame(frame)
      frame = 0
    }
    startedAt = null
  }

  const step = (timestamp) => {
    // rAF 的 timestamp 与 performance.now() 在部分环境（jsdom）基准不同，
    // 混用会让进度恒为 0、动画永远停在起点。统一用 rAF 的时间戳当唯一时钟。
    if (startedAt === null) startedAt = timestamp
    const progress = Math.min(1, Math.max(0, (timestamp - startedAt) / (duration * 1000)))
    current.value = from + (to - from) * easeOutCubic(progress)
    if (progress < 1) {
      frame = requestAnimationFrame(step)
    } else {
      frame = 0
      current.value = to
    }
  }

  const run = (target) => {
    const next = toAmount(target)
    if (next === null) {
      stop()
      current.value = null
      return
    }
    stop()
    if (current.value === null) {
      current.value = next
      return
    }
    const start = current.value
    if (next === start) {
      current.value = next
      return
    }
    if (prefersReducedMotion() || duration <= 0) {
      current.value = next
      return
    }
    from = start
    to = next
    frame = requestAnimationFrame(step)
  }

  watch(read, run)

  onBeforeUnmount(stop)

  return { current, stop }
}
