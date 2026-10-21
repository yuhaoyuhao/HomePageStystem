import { nextTick, onBeforeUnmount, onMounted, ref, unref, watch } from 'vue'

/**
 * 滑动高亮：测量当前选中项的位置，驱动一个绝对定位的指示层滑过去。
 *
 * 组件/ui/SectionTabs 与 FilterTabs 共用一份（ADR-0008：一个规则只有一个所有者）。
 *
 * 为什么不用动画库：指示层只要 transform 和宽高两个属性的过渡，CSS 就够；
 * 而且 styles/index.css 里全局的 prefers-reduced-motion 规则会自动把过渡关掉，
 * JS 侧不用再判一次。
 *
 * 为什么首次不滑：挂载后第一次测量直接放到位（此时还没有 transition），
 * 否则首屏会看到指示层从左上角滑过来。
 *
 * 测量不到（宽度为 0）时返回 measured=false，组件据此保留自己的选中样式，
 * 指示层退化成不可见——降级路径永远保留原样的选中态。
 *
 * @param {import('vue').Ref<HTMLElement|null>} rootRef 容器
 * @param {import('vue').Ref<any>|(() => any)} activeKey 当前选中项
 * @param {{align?: 'fill'|'bottom', thickness?: number}} options bottom 模式把指示层贴在目标底边
 */
export function useSlidingIndicator(rootRef, activeKey, options = {}) {
  const align = options.align || 'fill'
  const thickness = options.thickness || 2
  // activeKey 可能是 ref，也可能是取值函数：getter 必须返回「值」，
  // 直接 unref 一个函数会拿到函数引用本身，watch 永远不触发。
  const read = () => (typeof activeKey === 'function' ? activeKey() : unref(activeKey))
  const style = ref({})
  const measured = ref(false)
  const animated = ref(false)
  let observer = null
  const observed = new Set()

  const locate = () => {
    const root = rootRef.value
    if (!root) return null
    const target = root.querySelector('[data-indicator-target="true"]')
    if (!target) return null
    const left = target.offsetLeft
    const top = target.offsetTop
    const width = target.offsetWidth
    const height = target.offsetHeight
    if (!width || !height) return null
    if (align === 'bottom') {
      return { transform: `translate(${left}px, ${top + height - thickness}px)`, width: `${width}px`, height: `${thickness}px` }
    }
    return { transform: `translate(${left}px, ${top}px)`, width: `${width}px`, height: `${height}px` }
  }

  const place = () => {
    const next = locate()
    if (!next) {
      measured.value = false
      style.value = {}
      return
    }
    measured.value = true
    style.value = next
  }

  /** 选中按钮换了人（新按钮成为 target）时要跟着观察，尺寸变了才量得准 */
  const watchTarget = () => {
    if (!observer) return
    const target = rootRef.value?.querySelector('[data-indicator-target="true"]')
    if (!target || observed.has(target)) return
    observed.add(target)
    observer.observe(target)
  }

  onMounted(async () => {
    await nextTick()
    place()
    watchTarget()
    if (typeof ResizeObserver !== 'undefined' && rootRef.value) {
      observer = new ResizeObserver(() => {
        place()
        watchTarget()
      })
      observer.observe(rootRef.value)
      // 目标按钮自身也要观察：字体落地、计数徽标出现、换行都会改它的宽度，
      // 只盯容器会漏掉这些，指示层就会停在旧尺寸上（盖住半个标签）。
      watchTarget()
    }
    // 字体加载完字宽会变，位置要重算
    if (document.fonts?.ready) document.fonts.ready.then(() => place())
  })

  watch(read, async () => {
    // 先等 DOM 把选中标记挪到新按钮上
    await nextTick()
    // 再打开过渡（此刻位置还是旧的，所以这一次渲染不会产生位移）
    animated.value = true
    await nextTick()
    // 最后改位置 → 过渡
    place()
    watchTarget()
  })

  onBeforeUnmount(() => {
    observer?.disconnect()
    observer = null
    observed.clear()
  })

  return { style, measured, animated }
}
