<template>
  <div v-if="error" class="load-state" role="alert">
    <UIcon name="i-lucide-circle-alert" /><p>{{ errorDescription }}</p>
    <UButton color="neutral" variant="outline" icon="i-lucide-rotate-cw" @click="$emit('retry')">重新加载</UButton>
  </div>
  <div v-else-if="loading" class="loading-skeleton" :class="`is-${shape}`" role="status" aria-label="正在加载">
    <template v-if="shape === 'lines'"><USkeleton v-for="i in 4" :key="i" class="skeleton-line" aria-hidden="true" /></template>
    <template v-else>
      <div v-if="shape === 'stats'" class="skeleton-strip" aria-hidden="true">
        <div v-for="i in 4" :key="i"><USkeleton class="skeleton-value" /><USkeleton class="skeleton-label" /></div>
      </div>
      <div class="skeleton-rows" aria-hidden="true">
        <div v-for="i in 5" :key="i" class="skeleton-row"><USkeleton v-for="j in 4" :key="j" class="skeleton-cell" /></div>
      </div>
    </template>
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
  // 骨架的形状跟着内容走：lines 通用四行；stats 数据条 + 行（工作台、详情、报表）；table 只有行（列表）
  shape: { type: String, default: 'lines', validator: (v) => ['lines', 'stats', 'table'].includes(v) },
})
defineEmits(['retry'])
</script>
