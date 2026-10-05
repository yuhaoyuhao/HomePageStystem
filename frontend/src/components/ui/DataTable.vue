<template>
  <div class="data-table-frame">
  <p v-if="overflowing" :id="hintId" class="table-scroll-hint"><UIcon name="i-lucide-move-horizontal" />左右滚动可查看全部列</p>
  <UTable ref="tableRef" :data="rows" :columns="tableColumns" :loading="loading" :empty="emptyLabel" class="data-table"
    :tabindex="overflowing ? 0 : undefined" :aria-label="overflowing ? '表格，可左右滚动查看全部列' : undefined" :aria-describedby="overflowing ? hintId : undefined"
    :on-select="selectable ? selectRow : undefined" :ui="{ root: 'data-table-scroll', base: 'business-table', th: 'business-th', td: 'business-td', tfoot: 'business-tfoot' }">
    <template v-for="column in tableColumns" :key="column.id" #[column.slot]="{ row }">
      <slot :name="column.id" :row="row.original" :index="row.index">{{ read(row.original, column.id) ?? '—' }}</slot>
    </template>
    <template v-if="$slots.empty" #empty><slot name="empty" /></template>
  </UTable>
  </div>
</template>
<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
const props = defineProps({
  rows: { type: Array, default: () => [] }, columns: { type: Array, required: true },
  loading: Boolean, selectable: Boolean, emptyLabel: { type: String, default: '暂无记录' },
  footerRow: { type: Object, default: null },
})
const emit = defineEmits(['select'])
const tableRef = ref(null), overflowing = ref(false), hintId = 'table-scroll-' + useId()
let observer
function measureOverflow() {
  const element = tableRef.value?.$el
  overflowing.value = !!element && element.scrollWidth > element.clientWidth + 1
}
onMounted(() => {
  measureOverflow()
  if (typeof ResizeObserver === 'undefined') return
  observer = new ResizeObserver(measureOverflow)
  const element = tableRef.value?.$el
  if (element) { observer.observe(element); const table = element.querySelector('table'); if (table) observer.observe(table) }
})
watch(() => [props.rows, props.columns, props.loading, props.footerRow], async () => { await nextTick(); measureOverflow() })
onBeforeUnmount(() => observer?.disconnect())
function read(row, key) { return key.split('.').reduce((value, part) => value?.[part], row) }
const tableColumns = computed(() => props.columns.map(column => ({
  id: column.key, slot: column.key + '-cell', accessorFn: row => read(row, column.key), header: column.label,
  enableSorting: false,
  ...(props.footerRow === null ? {} : { footer: props.footerRow[column.key] ?? '' }),
  meta: { class: { th: column.align === 'right' ? 'align-right' : '', td: column.align === 'right' ? 'align-right num' : '' },
    style: { th: column.width ? { minWidth: column.width } : {}, td: column.width ? { minWidth: column.width } : {} } },
})))
function selectRow(event, row) {
  if (event.target.closest('button,a,input,select,textarea')) return
  emit('select', row.original)
}
</script>
<style scoped>
.data-table-frame, .data-table { min-width: 0; }
.table-scroll-hint { display: flex; align-items: center; gap: var(--sp-1); margin-bottom: var(--sp-1); font-size: var(--fs-xs); color: var(--text-muted); }
:deep(.business-tfoot .business-th) { background: var(--fill); font-weight: 650; }
</style>
