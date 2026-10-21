<template>
  <div class="filter-tabs" role="group" :aria-label="label" ref="root" :class="{ 'has-indicator': measured }">
    <span class="filter-tabs-indicator" :class="{ animated }" :style="style" aria-hidden="true" />
    <button v-for="item in items" :key="item.value" type="button" :class="{ active: modelValue === item.value }"
      :aria-pressed="modelValue === item.value" :data-indicator-target="modelValue === item.value ? 'true' : null"
      @click="$emit('update:modelValue', item.value)">
      <span v-if="item.color" class="state-marker" :style="{ backgroundColor: item.color }" aria-hidden="true" />
      {{ item.label }}<span v-if="hasCount(item.count)" class="filter-count num">{{ item.count }}</span>
    </button>
  </div>
</template>
<script setup>
import { ref } from 'vue'
import { useSlidingIndicator } from '../../composables/useSlidingIndicator'
const props = defineProps({ modelValue: { default: '' }, items: { type: Array, required: true }, label: { type: String, default: '筛选状态' } })
defineEmits(['update:modelValue'])
// 计数还没加载（undefined / null / ''）不画徽标：以前 '' 也会画出一个 22px 的空灰块（D-14）；0 照常显示「0」
const hasCount = (count) => count !== undefined && count !== null && count !== ''
// 选中的胶囊底色在筛选项之间滑动；测不到位置时退回按钮自身的底色（has-indicator 缺席）
const root = ref(null)
const { style, measured, animated } = useSlidingIndicator(root, () => props.modelValue, { align: 'fill' })
</script>
