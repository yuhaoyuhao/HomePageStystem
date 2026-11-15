<template>
  <!-- 页面内分区切换（合同详情、房间详情、系统设置）。以前三页各写一份 DOM 与样式（D-17）；
       列表的状态筛选是另一种东西，用 FilterTabs。
       variant="pill"：灰底胶囊，用在工具条里（房态看板的院落与视图切换），和按钮排在同一行 -->
  <nav ref="host" class="section-tabs" :class="{ 'is-pill': variant === 'pill', 'has-thumb': variant === 'pill' && thumb.on }" :style="thumb.style" role="group" :aria-label="label">
    <button v-for="item in items" :key="item.value" type="button" :aria-pressed="modelValue === item.value"
      :class="{ active: modelValue === item.value }" @click="$emit('update:modelValue', item.value)">
      <UIcon v-if="item.icon" :name="item.icon" />{{ item.label }}
    </button>
  </nav>
</template>
<script setup>
import { useSlidingThumb } from '../../utils/motion'
const props = defineProps({
  modelValue: { default: '' },
  items: { type: Array, required: true },
  label: { type: String, required: true },
  variant: { type: String, default: 'line', validator: (v) => ['line', 'pill'].includes(v) },
})
defineEmits(['update:modelValue'])
// 胶囊样式的选中底块会滑到新选中的那一格（DESIGN.md「动效」）；下划线样式不用
const { host, thumb } = useSlidingThumb(() => [props.modelValue, props.items, props.variant])
</script>
