<template>
  <div v-if="error" class="load-state" role="alert">
    <UIcon name="i-lucide-circle-alert" /><p>{{ errorDescription }}</p>
    <UButton color="neutral" variant="outline" icon="i-lucide-rotate-cw" @click="$emit('retry')">重新加载</UButton>
  </div>
  <div v-else-if="loading" class="loading-skeleton" role="status" aria-label="正在加载">
    <USkeleton v-for="i in 4" :key="i" class="skeleton-line" aria-hidden="true" />
  </div>
  <div v-else-if="empty" class="load-state">
    <slot name="empty-illustration"><UIcon name="i-lucide-inbox" /></slot><p>{{ emptyDescription }}</p><slot />
  </div>
</template>
<script setup>
defineProps({
  error: { default: null }, loading: Boolean, empty: Boolean,
  errorDescription: { type: String, default: '数据加载失败，请重试' },
  emptyDescription: { type: String, default: '暂无记录' },
})
defineEmits(['retry'])
</script>
