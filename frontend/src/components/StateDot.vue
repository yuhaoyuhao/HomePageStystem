<template>
  <span class="state-dot" :style="dotStyle" aria-hidden="true" />
</template>

<script setup>
/**
 * 状态圆点 —— 语义收口件。
 *
 * 只画点，不承载语义：DESIGN.md §7 禁止「只用颜色区分状态」，
 * 所以它必须始终紧邻一段文字使用（列表项、卡片标题、KPI 标签前）。
 * 纯装饰所以对读屏隐藏，语义由旁边的文字提供。
 *
 * 用法：<StateDot :color="SEMANTIC.warning" /> 或 <StateDot :color="s.color" />
 */
import { computed } from 'vue'

const props = defineProps({
  /** CSS 变量引用（var(--warning)）或具体色值；别写裸十六进制 */
  color: { type: String, default: 'var(--primary)' },
  /** 直径，默认 8px（--sp-1） */
  size: { type: String, default: '' },
})

const dotStyle = computed(() => ({
  background: props.color,
  ...(props.size ? { width: props.size, height: props.size } : {}),
}))
</script>

<style scoped>
.state-dot {
  display: inline-block;
  width: var(--sp-1);
  height: var(--sp-1);
  border-radius: 50%;
  margin-right: 6px;
  /* 与文字并排时不因 flex 收缩而变成椭圆 */
  flex-shrink: 0;
  vertical-align: middle;
}
</style>
