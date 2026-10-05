<template><span class="room-code num">{{ code || '—' }}</span></template>
<script setup>
defineProps({ code: { type: [String, Number], default: '' } })
</script>

