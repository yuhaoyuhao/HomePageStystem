<template>
  <div class="list-pagination">
    <span class="text-muted num" role="status" aria-live="polite">共 {{ total }} 条</span>
    <div class="actions">
      <select :value="pageSize" class="native-select" aria-label="每页条数" @change="resize($event.target.value)">
        <option v-for="size in sizes" :key="size" :value="size">每页 {{ size }} 条</option>
      </select>
      <UPagination :page="page" :items-per-page="pageSize" :total="total" :sibling-count="1"
        class="min-w-0 max-w-full" :ui="{ list: 'flex-wrap', first: 'hidden sm:inline-flex', last: 'hidden sm:inline-flex' }" @update:page="changePage">
        <template #first><UButton color="neutral" variant="outline" icon="i-lucide-chevrons-left" aria-label="首页" /></template>
        <template #prev><UButton color="neutral" variant="outline" icon="i-lucide-chevron-left" aria-label="上一页" /></template>
        <template #next><UButton color="neutral" variant="outline" icon="i-lucide-chevron-right" aria-label="下一页" /></template>
        <template #last><UButton color="neutral" variant="outline" icon="i-lucide-chevrons-right" aria-label="末页" /></template>
        <template #item="{ item, page: currentPage }"><UButton :color="item.value === currentPage ? 'primary' : 'neutral'" :variant="item.value === currentPage ? 'solid' : 'outline'" :label="String(item.value)" :aria-label="'第' + item.value + '页'" /></template>
      </UPagination>
    </div>
  </div>
</template>
<script setup>
const props = defineProps({ page: { type: Number, default: 1 }, pageSize: { type: Number, default: 20 }, total: { type: Number, default: 0 }, sizes: { type: Array, default: () => [20, 50, 100] } })
const emit = defineEmits(['update:page', 'update:pageSize', 'change'])
function changePage(page) { emit('update:page', page); emit('change') }
function resize(value) { emit('update:pageSize', Number(value)); emit('update:page', 1); emit('change') }
</script>

<style scoped>
.list-pagination { width: 100%; min-width: 0; flex-wrap: wrap; }
.actions { min-width: 0; max-width: 100%; flex-wrap: wrap; }
</style>
