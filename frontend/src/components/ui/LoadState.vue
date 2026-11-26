<template>
  <div v-if="error" class="load-state" role="alert">
    <!-- 不存在、没权限时，页面那句「请检查网络后重试」是错的：直接说真正的原因 -->
    <UIcon name="i-lucide-circle-alert" /><p>{{ hopeless ? (reason || statusMessage) : errorDescription }}</p>
    <p v-if="reason && !hopeless && reason !== errorDescription" class="load-state-reason" data-test="load-reason">{{ reason }}</p>
    <!-- 不存在、没权限：重试一百次也一样，不摆「重新加载」，给一条回去的路 -->
    <UButton v-if="!hopeless" color="neutral" variant="outline" icon="i-lucide-rotate-cw" @click="$emit('retry')">重新加载</UButton>
    <slot v-else name="error-action"><UButton color="neutral" variant="outline" icon="i-lucide-arrow-left" @click="goBack">返回上一页</UButton></slot>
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
import { computed } from 'vue'
const props = defineProps({
  error: { default: null }, loading: Boolean, empty: Boolean,
  errorDescription: { type: String, default: '数据加载失败，请重试' },
  emptyDescription: { type: String, default: '暂无记录' },
  // 骨架的形状跟着内容走：lines 通用四行；stats 数据条 + 行（工作台、详情、报表）；table 只有行（列表）
  shape: { type: String, default: 'lines', validator: (v) => ['lines', 'stats', 'table'].includes(v) },
})
defineEmits(['retry'])
// 请求层给的中文原因（request.js 的 userMessage）；和页面自己的说明一样就不重复写
const reason = computed(() => {
  const text = props.error?.userMessage
  return text && !/^(请求失败|网络异常)/.test(text) ? text : ''
})
const statusMessage = computed(() => ({ 403: '没有查看权限', 404: '记录不存在' })[props.error?.status])
const hopeless = computed(() => Boolean(statusMessage.value))
const goBack = () => { if (window.history.length > 1) window.history.back(); else window.location.assign('/') }
</script>
