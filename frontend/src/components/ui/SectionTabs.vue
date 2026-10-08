<template>
  <!-- 页面内分区切换（合同详情、房间详情、系统设置）。以前三页各写一份 DOM 与样式（D-17）；
       列表的状态筛选是另一种东西，用 FilterTabs -->
  <nav class="section-tabs" role="group" :aria-label="label">
    <button v-for="item in items" :key="item.value" type="button" :aria-pressed="modelValue === item.value"
      :class="{ active: modelValue === item.value }" @click="$emit('update:modelValue', item.value)">
      <UIcon v-if="item.icon" :name="item.icon" />{{ item.label }}
    </button>
  </nav>
</template>
<script setup>
defineProps({ modelValue: { default: '' }, items: { type: Array, required: true }, label: { type: String, required: true } })
defineEmits(['update:modelValue'])
</script>
