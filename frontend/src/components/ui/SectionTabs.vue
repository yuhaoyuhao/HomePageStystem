<template>
  <!-- 页面内分区切换（合同详情、房间详情、系统设置）。以前三页各写一份 DOM 与样式（D-17）；
       列表的状态筛选是另一种东西，用 FilterTabs -->
  <nav class="section-tabs" role="group" :aria-label="label" ref="root" :class="{ 'has-indicator': measured }">
    <span class="section-tabs-indicator" :class="{ animated }" :style="style" aria-hidden="true" />
    <button v-for="item in items" :key="item.value" type="button" :aria-pressed="modelValue === item.value"
      :class="{ active: modelValue === item.value }" :data-indicator-target="modelValue === item.value ? 'true' : null"
      @click="$emit('update:modelValue', item.value)">
      <UIcon v-if="item.icon" :name="item.icon" />{{ item.label }}
    </button>
  </nav>
</template>
<script setup>
import { ref } from 'vue'
import { useSlidingIndicator } from '../../composables/useSlidingIndicator'
const props = defineProps({ modelValue: { default: '' }, items: { type: Array, required: true }, label: { type: String, required: true } })
defineEmits(['update:modelValue'])
// 选中项的底部指示条在页签之间滑动；测不到位置时退回按钮自身的下边框（has-indicator 缺席）
const root = ref(null)
const { style, measured, animated } = useSlidingIndicator(root, () => props.modelValue, { align: 'bottom', thickness: 2 })
</script>
