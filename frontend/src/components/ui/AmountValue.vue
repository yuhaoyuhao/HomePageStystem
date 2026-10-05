<template><span class="amount-value num" :class="['tone-' + tone, { strong }]">{{ formatted }}</span></template>
<script setup>
import { computed } from 'vue'
import { money } from '../../utils/format'
const props = defineProps({
  value: { type: [Number, String], default: null },
  tone: { type: String, default: 'default' },
  strong: Boolean,
})
const formatted = computed(() => money(props.value))
</script>
