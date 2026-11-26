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
 * 换位置的落位（FLIP）：先记下容器里每个子元素现在「看得见」的位置（含正在拖的位移），
 * 执行 mutate（改数据、清掉拖动时写的位移），等 Vue 重排后，把每个元素先放回旧位置，再滑到新位置。
 * 用在清单的拖动松手、上移 / 下移按钮：读的人看得见「这一行从哪去了哪」，而不是整列一下子换了顺序。
 * 简洁模式、减少动态效果：直接换，不滑。
 */
export async function flipMove(container, mutate) {
  const quiet = document.documentElement.classList.contains('simple-mode')
    || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  const items = [...(container?.children || [])].filter((el) => el.getBoundingClientRect)
  if (quiet || !items.length) {
    items.forEach((el) => { if (el.style) el.style.transform = '' })
    mutate()
    return
  }
  const before = new Map(items.map((el) => [el, el.getBoundingClientRect().top]))
  mutate()
  await nextTick()
  const moved = []
  for (const el of container.children) {
    if (!before.has(el) || !el.style) continue
    el.style.transition = 'none'
    el.style.transform = ''
    moved.push(el)
  }
  // 先全部量完再写回，免得边量边写反复触发排版
  const offsets = moved.map((el) => before.get(el) - el.getBoundingClientRect().top)
  moved.forEach((el, i) => { if (offsets[i]) el.style.transform = `translateY(${offsets[i]}px)` })
  void container.offsetWidth
  moved.forEach((el, i) => {
    el.style.transition = ''
    if (!offsets[i]) return
    el.style.transition = 'transform var(--dur-slow) var(--ease-out)'
    el.style.transform = ''
    const done = (event) => {
      if (event && event.target !== el) return
      el.style.transition = ''
      el.removeEventListener('transitionend', done)
    }
    el.addEventListener('transitionend', done)
  })
}

/**
 * 整页换外观（主题、字号档位、简洁模式）：新旧两张画面交叉淡化，而不是一帧里全换掉。
 *
 * 换主题时几百个元素各自带着颜色过渡，会一块一块地先后变色（「卡片先白、表格后白」），
 * 所以换的那一刻先关掉全部 transition，等新画面落定两帧后再放开；
 * 浏览器支持 View Transitions 时，再用一次整页淡化把「瞬间换掉」变成「渐变过去」。
 * 淡化不位移，简洁模式里照样用；减少动态效果、不支持的浏览器：只关过渡、直接换。
 */
export function changeAppearance(update) {
  const mute = document.createElement('style')
  mute.textContent = '*,*::before,*::after{transition:none!important}'
  const apply = () => {
    document.head.append(mute)
    update()
    document.body.getBoundingClientRect()
    const release = () => mute.remove()
    if (window.requestAnimationFrame) window.requestAnimationFrame(() => window.requestAnimationFrame(release))
    else setTimeout(release, 0)
  }
  if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches || !document.startViewTransition) return apply()
  document.documentElement.classList.add('appearance-change')
  const transition = document.startViewTransition(apply)
  transition.ready.catch(() => {})
  transition.finished.catch(() => {}).finally(() => document.documentElement.classList.remove('appearance-change'))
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
