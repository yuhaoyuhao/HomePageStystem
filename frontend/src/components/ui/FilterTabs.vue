<template>
  <div class="filter-tabs" role="group" :aria-label="label">
    <button v-for="item in items" :key="item.value" type="button" :class="{ active: modelValue === item.value }"
      :aria-pressed="modelValue === item.value" @click="$emit('update:modelValue', item.value)">
      <span v-if="item.color" class="state-marker" :style="{ backgroundColor: item.color }" aria-hidden="true" />
      {{ item.label }}<span v-if="item.count !== undefined" class="filter-count num">{{ item.count }}</span>
    </button>
  </div>
</template>
<script setup>
defineProps({ modelValue: { default: '' }, items: { type: Array, required: true }, label: { type: String, default: '筛选状态' } })
defineEmits(['update:modelValue'])
</script>

