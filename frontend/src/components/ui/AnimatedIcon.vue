<template>
  <span ref="root" class="animated-icon"><UIcon :name="name" mode="svg" /></span>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'

/**
 * 描边动画图标：路径被「画」出来，而不是直接显示。
 *
 * 实现要点：把每条路径的长度用 SVG 的 pathLength 属性归一化成 1，
 * 于是所有图标共用同一组 stroke-dasharray / stroke-dashoffset 值，
 * 不用逐条算 getTotalLength()，也不用为不同图标各写一套参数。
 *
 * 为什么强制 mode="svg"：默认的 CSS mask 模式只画一个背景，没有真实路径可描。
 * 这里只有需要动效的图标才切到 SVG 模式，不动全局配置。
 */
const props = defineProps({
  name: { type: String, required: true },
})

const root = ref(null)
let observer = null

const SHAPES = 'path, circle, rect, line, polyline, polygon, ellipse'

const normalize = () => {
  const nodes = root.value?.querySelectorAll(SHAPES)
  if (!nodes) return
  nodes.forEach(node => {
    if (!node.hasAttribute('pathLength')) node.setAttribute('pathLength', '1')
  })
}

onMounted(() => {
  normalize()
  if (!root.value) return
  // 图标数据可能晚于组件挂载到达，SVG 出现后再补一次归一化
  observer = new MutationObserver(normalize)
  observer.observe(root.value, { childList: true, subtree: true })
})

onBeforeUnmount(() => {
  observer?.disconnect()
  observer = null
})
</script>

<style scoped>
.animated-icon { display: inline-flex; align-items: center; justify-content: center; width: 1em; height: 1em; }
.animated-icon :deep(svg) { width: 100%; height: 100%; }
/* dasharray 与 dashoffset 都用归一化后的 1，配合 pathLength="1" */
.animated-icon :deep(path), .animated-icon :deep(circle), .animated-icon :deep(rect),
.animated-icon :deep(line), .animated-icon :deep(polyline), .animated-icon :deep(polygon),
.animated-icon :deep(ellipse) {
  stroke-dasharray: 1;
  stroke-dashoffset: 1;
  animation: animated-icon-draw var(--dur-enter) var(--ease-out-strong) forwards;
}
@keyframes animated-icon-draw { to { stroke-dashoffset: 0; } }
</style>
