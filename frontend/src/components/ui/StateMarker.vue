<template><span class="state-marker" :style="{ backgroundColor: color }" aria-hidden="true" /></template>
<script setup>
defineProps({ color: { type: String, default: 'var(--primary)' } })
</script>

