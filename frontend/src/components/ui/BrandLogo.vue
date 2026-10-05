<template><span class="brand-lockup"><svg viewBox="0 0 40 40" fill="none" aria-hidden="true"><path d="M3 17 20 5 37 17v19H3V17Z" stroke="currentColor" stroke-width="2.6"/><path d="m14 35 0-16 13-8" stroke="currentColor" stroke-width="2.6"/></svg><span v-if="!compact">{{ name }}</span></span></template>
<script setup>
defineProps({ name: { type: String, default: '院落经营台' }, compact: Boolean })
</script>
<style scoped>
.brand-lockup { display: inline-flex; align-items: center; gap: var(--sp-15); color: var(--text-title); font-weight: 650; font-size: var(--fs-md); }
svg { width: 36px; height: 36px; color: var(--primary); flex-shrink: 0; }
</style>

