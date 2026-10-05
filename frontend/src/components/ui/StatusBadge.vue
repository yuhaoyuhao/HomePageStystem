<template>
  <span class="status-badge" :class="['status-' + tone, { 'status-strong': strong }]">
    <span class="status-marker" aria-hidden="true" />{{ text }}
  </span>
</template>
<script setup>
import { computed } from 'vue'
const props = defineProps({
  map: { type: Object, required: true }, status: { type: [String, Number], default: '' },
  label: { type: String, default: '' }, strong: Boolean,
})
const entry = computed(() => props.map?.[props.status])
const text = computed(() => props.label || (typeof entry.value === 'string' ? entry.value : entry.value?.label) || props.status || '未知')
const tone = computed(() => ({ danger: 'error', primary: 'info' }[entry.value?.type] || entry.value?.type || 'neutral'))
</script>

