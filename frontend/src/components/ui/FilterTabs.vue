<template>
  <div ref="host" class="filter-tabs" :class="{ 'has-thumb': thumb.on }" :style="thumb.style" role="group" :aria-label="label">
    <button v-for="item in items" :key="item.value" type="button" :class="{ active: modelValue === item.value }"
      :aria-pressed="modelValue === item.value" @click="$emit('update:modelValue', item.value)">
      <span v-if="item.color" class="state-marker" :style="{ backgroundColor: item.color }" aria-hidden="true" />
      {{ item.label }}<span v-if="hasCount(item.count)" class="filter-count num arrive">{{ item.count }}</span>
    </button>
  </div>
</template>
<script setup>
import { useSlidingThumb } from '../../utils/motion'
const props = defineProps({ modelValue: { default: '' }, items: { type: Array, required: true }, label: { type: String, default: '筛选状态' } })
defineEmits(['update:modelValue'])
// 选中底块滑到新选中的那一格；计数加载出来后按钮变宽，也要重量
const { host, thumb } = useSlidingThumb(() => [props.modelValue, props.items])
// 计数还没加载（undefined / null / ''）不画徽标：以前 '' 也会画出一个 22px 的空灰块（D-14）；0 照常显示「0」
const hasCount = (count) => count !== undefined && count !== null && count !== ''
</script>

