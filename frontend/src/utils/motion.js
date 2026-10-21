/**
 * 动效参数的唯一来源（ADR-0008：每条规则只有一个所有者）。
 *
 * 页面与组件不各自写毫秒数，动画时长与缓动一律从这里取。
 * CSS 动效的时长在 styles/index.css 的 --dur-* 令牌里（那边是 CSS 侧的唯一来源）；
 * 同一个数值在这两处各存一份，改的时候必须一起改——注释里互相标了位置。
 *
 * 取向是「克制的动效」：动效只负责说明状态变了，不负责表演。
 * 同一个按钮一天点几十次，动效必须快到几乎察觉不到，又能让眼睛跟过去
 * （animate-ui 的原话是 a menu opened fifty times a day has to feel quick, not impressive）。
 */

/**
 * 时长（秒）。JS 动画用秒，CSS 用毫秒。
 * 出场比入场快：出场利落才不拖沓，入场稍慢才跟得上视线。
 * 与 styles/index.css 的 --dur-fast / --dur-enter / --dur-exit 一一对应。
 */
export const DURATION = {
  fast: 0.12,   // 状态微反馈：按下、图标切换
  enter: 0.2,   // 入场
  exit: 0.14,   // 出场（比入场快）
}

/** 强 ease-out：起步快、收尾稳。比 spring 更容易预测，适合数值与位移。 */
export const EASE_OUT = [0.22, 1, 0.36, 1]

/** CSS 用：cubic-bezier(0.22, 1, 0.36, 1) */
export const easeOutCss = () => `cubic-bezier(${EASE_OUT.join(', ')})`

/** easeOutCubic：数值过渡用。t ∈ [0,1] → 0..1，起步快、收尾稳。 */
export const easeOutCubic = (t) => 1 - (1 - t) ** 3

/**
 * 系统是否要求减少动效。
 *
 * 这是全站唯一的判断入口：页面要平滑滚动、要数字过渡，都要先问它。
 * 少了 matchMedia 的环境（SSR、jsdom）按「不减少」处理。
 */
export const prefersReducedMotion = () => {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
  try {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches
  } catch {
    return false
  }
}

/** 平滑滚动锚定：用户要求减少动效时直接跳过去，不做滚动动画。 */
export const scrollBehavior = () => (prefersReducedMotion() ? 'auto' : 'smooth')
