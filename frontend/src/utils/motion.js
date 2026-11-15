import { nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'

// 动效里需要量位置的两处。样式（时长、曲线、简洁模式的降级）都在 styles/index.css，
// 这里只负责把「在哪」量出来交给 CSS。

/**
 * 列表补位：离场的那一行脱流之前，把它钉在原来的位置。
 *
 * TransitionGroup 让离场行 `position: absolute`，剩下的行才能补上来。
 * 但 grid / flex 容器里，绝对定位元素的默认位置是容器起点，不是它原来那一行——
 * 不钉住的话，被收掉的那一行会先跳到列表顶上再淡出。
 * 用法：`<TransitionGroup name="list" class="list-host" @before-leave="pinLeaving">`
 */
export function pinLeaving(el) {
  el.style.top = `${el.offsetTop}px`
  el.style.left = `${el.offsetLeft}px`
  el.style.width = `${el.offsetWidth}px`
}

/**
 * 行到抽屉：点行开抽屉时，行里标了 `data-shared` 的元素（房号、金额）移到抽屉里
 * 标了同名 `data-shared-target` 的位置，读的人看得出「抽屉里说的就是刚才那一行」。
 *
 * 靠浏览器的 View Transitions：先给行里的元素起名、拍下旧画面，update 里把抽屉打开，
 * 再把名字交给抽屉里的元素；两边同名，浏览器负责把它从旧位置移到新位置。
 * 只管打开这一程——关闭时抽屉有自己的退场动画，名字会重，不值得为它再绕一圈。
 *
 * 以下情况直接执行 update，不做过渡：没有来源行（手机卡片、行内按钮）、浏览器不支持、
 * 简洁模式、减少动态效果。过渡被跳过（页面在后台、连点）时 update 照常执行，抽屉一定会开。
 */
export function sharedElementTransition(source, update) {
  const seen = new Set()
  const marks = [...(source?.querySelectorAll('[data-shared]') || [])]
    .filter((el) => !seen.has(el.dataset.shared) && seen.add(el.dataset.shared))
  const quiet = document.documentElement.classList.contains('simple-mode')
    || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  if (!marks.length || !document.startViewTransition || quiet) return update()
  marks.forEach((el) => { el.style.viewTransitionName = `shared-${el.dataset.shared}` })
  let targets = []
  const transition = document.startViewTransition(async () => {
    marks.forEach((el) => { el.style.viewTransitionName = '' })
    update()
    await nextTick()
    const taken = new Set()
    targets = [...document.querySelectorAll('[data-shared-target]')]
      .filter((el) => seen.has(el.dataset.sharedTarget) && !taken.has(el.dataset.sharedTarget) && taken.add(el.dataset.sharedTarget))
    targets.forEach((el) => { el.style.viewTransitionName = `shared-${el.dataset.sharedTarget}` })
  })
  const clear = () => [...marks, ...targets].forEach((el) => { el.style.viewTransitionName = '' })
  // 被跳过时这两个 promise 会拒绝，不处理就是一条未捕获的报错
  transition.ready.catch(() => {})
  transition.finished.catch(() => {}).finally(clear)
}

/**
 * 标签的选中底块：量出选中按钮的位置，写成 CSS 变量，底块（容器的 ::before）靠 transition 滑过去。
 *
 * 返回 host（挂到容器上的 ref）与 thumb（绑到容器的 class / style）。
 * 量不到（没有选中项、容器还没布局、测试环境没有布局）时不开底块，选中项沿用自己的底色。
 * source：选中值与选项变了要重量——计数加载出来后按钮会变宽。
 */
export function useSlidingThumb(source) {
  const host = ref(null)
  const thumb = reactive({ on: false, style: {} })
  let observer
  function place() {
    const active = host.value?.querySelector('button.active')
    if (!active || !active.offsetWidth) { thumb.on = false; return }
    thumb.style = {
      '--thumb-x': `${active.offsetLeft}px`, '--thumb-y': `${active.offsetTop}px`,
      '--thumb-w': `${active.offsetWidth}px`, '--thumb-h': `${active.offsetHeight}px`,
    }
    thumb.on = true
  }
  onMounted(() => {
    place()
    // 容器宽度、字号档位变了都要重量
    if (typeof ResizeObserver !== 'undefined') { observer = new ResizeObserver(place); observer.observe(host.value) }
  })
  watch(source, () => nextTick(place), { deep: true })
  onBeforeUnmount(() => observer?.disconnect())
  return { host, thumb }
}
