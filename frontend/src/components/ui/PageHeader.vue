<template>
  <header class="page-header">
    <div><h1>{{ title }}</h1><p v-if="description">{{ description }}</p><slot name="description" /></div>
    <div v-if="$slots.actions" class="actions"><slot name="actions" /></div>
  </header>
</template>
<script setup>
defineProps({ title: { type: String, required: true }, description: { type: String, default: '' } })
</script>

