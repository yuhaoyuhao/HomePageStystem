<template>
  <span class="brand-lockup">
    <span class="brand-emblem"><CourtyardMark /></span>
    <span class="brand-name" :class="{ 'sr-only': compact }">{{ name }}</span>
  </span>
</template>
<script setup>
import CourtyardMark from './CourtyardMark.vue'
defineProps({ name: { type: String, default: '院落经营台' }, compact: Boolean })
</script>
<style scoped>
.brand-lockup { display: inline-flex; min-width: 0; align-items: center; gap: var(--sp-15); color: var(--text-title); font-weight: 650; font-size: var(--fs-md); }
.brand-emblem { display: grid; place-items: center; width: 40px; height: 40px; flex-shrink: 0; border: 1px solid var(--primary-soft); border-radius: var(--radius-control); background: var(--primary-light); box-shadow: inset 0 1px 0 var(--card), var(--shadow-card); }
.brand-emblem :deep(.courtyard-mark) { width: 32px; height: 32px; }
.brand-name { min-width: 0; overflow-wrap: anywhere; }
</style>
