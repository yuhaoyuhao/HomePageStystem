<template>
  <div class="data-table-frame" :style="{ '--table-sticky-offset': typeof stickyOffset === 'number' ? `${stickyOffset}px` : stickyOffset }">
  <p v-if="overflowing" :id="hintId" class="table-scroll-hint arrive"><UIcon name="i-lucide-move-horizontal" />左右滚动可查看全部列</p>
  <div v-if="stickyHeader" ref="stickyAnchor" class="table-sticky-header" :class="{ active: stickyActive }" aria-hidden="true" inert>
    <div ref="stickyViewport" class="table-sticky-viewport" />
  </div>
  <UTable ref="tableRef" :data="rows" :columns="tableColumns" :loading="loading" :empty="emptyLabel" class="data-table" :class="{ 'is-refreshing': loading && rows.length }"
    :tabindex="overflowing ? 0 : undefined" :aria-label="overflowing ? '表格，可左右滚动查看全部列' : undefined" :aria-describedby="overflowing ? hintId : undefined"
    :on-select="selectable ? selectRow : undefined" :ui="{ root: 'data-table-scroll', base: 'business-table', th: 'business-th', td: 'business-td', tfoot: 'business-tfoot' }">
    <template v-for="column in leafColumns" :key="column.id" #[column.slot]="{ row }">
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
  columnGroups: { type: Array, default: () => [] },
  loading: Boolean, selectable: Boolean, emptyLabel: { type: String, default: '暂无记录' },
  stickyHeader: { type: Boolean, default: true },
  stickyOffset: { type: [Number, String], default: 0 },
  footerRow: { type: Object, default: null },
})
const emit = defineEmits(['select'])
const tableRef = ref(null), overflowing = ref(false), hintId = 'table-scroll-' + useId()
const stickyViewport = ref(null), stickyAnchor = ref(null), stickyActive = ref(false)
let observer
function measureOverflow() {
  const element = tableRef.value?.$el
  overflowing.value = !!element && element.scrollWidth > element.clientWidth + 1
  rebuildStickyHeader(element)
}
function rebuildStickyHeader(element) {
  if (!props.stickyHeader || !stickyViewport.value) return
  const table = element?.querySelector('table')
  const head = table?.tHead
  if (!head) { stickyActive.value = false; stickyViewport.value.replaceChildren(); return }
  const clone = document.createElement('table')
  clone.className = table.className
  clone.style.width = `${table.getBoundingClientRect().width}px`
  clone.style.tableLayout = 'fixed'
  const columns = document.createElement('colgroup')
  const leafRow = [...head.querySelectorAll('tr')].filter(row => row.querySelector('th')).at(-1)
  for (const cell of leafRow?.querySelectorAll('th') || []) {
    const column = document.createElement('col')
    column.style.width = `${cell.getBoundingClientRect().width}px`
    columns.append(column)
  }
  clone.append(columns, head.cloneNode(true))
  clone.querySelectorAll('[id]').forEach(node => node.removeAttribute('id'))
  stickyViewport.value.replaceChildren(clone)
  syncStickyHeader()
}
function syncStickyHeader() {
  if (!props.stickyHeader || !stickyViewport.value) return
  const element = tableRef.value?.$el
  const table = element?.querySelector('table')
  if (!table?.tHead) { stickyActive.value = false; return }
  const head = table.tHead.getBoundingClientRect()
  const bottom = table.getBoundingClientRect().bottom
  const offset = typeof props.stickyOffset === 'number' ? props.stickyOffset : parseFloat(getComputedStyle(stickyAnchor.value).top) || 0
  stickyActive.value = head.top < offset && bottom > offset
  stickyViewport.value.scrollLeft = element.scrollLeft
  stickyViewport.value.style.transform = `translateY(${Math.min(0, bottom - offset - head.height)}px)`
}
onMounted(() => {
  measureOverflow()
  if (props.stickyHeader) window.addEventListener('scroll', syncStickyHeader, { capture: true, passive: true })
  if (typeof ResizeObserver === 'undefined') return
  observer = new ResizeObserver(measureOverflow)
  const element = tableRef.value?.$el
  if (element) { observer.observe(element); const table = element.querySelector('table'); if (table) observer.observe(table) }
})
watch(() => [props.rows, props.columns, props.loading, props.footerRow, props.stickyOffset], async () => { await nextTick(); measureOverflow() })
watch(() => props.stickyHeader, async (enabled) => {
  stickyActive.value = false
  window.removeEventListener('scroll', syncStickyHeader, true)
  if (enabled) window.addEventListener('scroll', syncStickyHeader, { capture: true, passive: true })
  await nextTick()
  measureOverflow()
})
onBeforeUnmount(() => { observer?.disconnect(); window.removeEventListener('scroll', syncStickyHeader, true) })
function read(row, key) { return key.split('.').reduce((value, part) => value?.[part], row) }
const leafColumns = computed(() => props.columns.map(column => {
  const classes = [column.class, column.sticky && `table-pinned-${column.sticky}`, column.align === 'right' && 'align-right'].filter(Boolean).join(' ')
  return {
    id: column.key, slot: column.key + '-cell', accessorFn: row => read(row, column.key), header: column.label,
    enableSorting: false,
    ...(props.footerRow === null ? {} : { footer: props.footerRow[column.key] ?? '' }),
    meta: { class: { th: classes, td: [classes, column.align === 'right' && 'num'].filter(Boolean).join(' ') },
      style: { th: column.width ? { minWidth: column.width } : {}, td: column.width ? { minWidth: column.width } : {} } },
  }
}))
const tableColumns = computed(() => {
  const groups = new Map(props.columnGroups.flatMap(group => group.columns.map(key => [key, group])))
  const columns = []
  for (const column of leafColumns.value) {
    const group = groups.get(column.id)
    if (!group) { columns.push(column); continue }
    if (columns.at(-1)?.id !== group.key) columns.push({ id: group.key, header: group.label, columns: [], meta: { class: { th: group.class } } })
    columns.at(-1).columns.push(column)
  }
  return columns
})
function selectRow(event, row) {
  if (event.target.closest('button,a,input,select,textarea')) return
  // 第二个参数是被点的那一行：行到抽屉的过渡要从它身上取房号和金额的位置
  emit('select', row.original, event.target.closest('tr'))
}
</script>
<style scoped>
.data-table-frame, .data-table { min-width: 0; }
.data-table-frame { container-type: inline-size; }
.table-sticky-header { position: sticky; top: var(--table-sticky-offset, 0px); z-index: 3; height: 0; visibility: hidden; pointer-events: none; }
.table-sticky-header.active { visibility: visible; }
.table-sticky-viewport { overflow: hidden; background: var(--table-header); box-shadow: 0 1px 0 var(--line); }
/* 翻页、筛选时旧行留在原位淡一层（表头那条加载进度条之外，行本身也说「这是上一份」）；晚一拍才淡，快的请求看不出 */
:deep(.business-table tbody) { transition: opacity var(--dur-base) var(--ease-out); }
.data-table.is-refreshing :deep(.business-table tbody) { opacity: var(--stale-opacity); transition-delay: var(--dur-fast); }
.table-scroll-hint { display: flex; align-items: center; gap: var(--sp-1); margin-bottom: var(--sp-1); font-size: var(--fs-xs); color: var(--text-muted); }
/* 钉住的格子自己有底色，要和所在行的悬停底色同步过渡，否则整行渐变、它硬切 */
:deep(.table-pinned-start), :deep(.table-pinned-end) { background: var(--card); transition: background-color var(--dur-fast) var(--ease-out); }
:deep(th.table-pinned-start), :deep(th.table-pinned-end) { background: var(--table-header); }
:deep(.business-table tbody tr:hover .table-pinned-start), :deep(.business-table tbody tr:hover .table-pinned-end) { background: var(--fill); }
:deep(.table-pinned-end) { position: sticky; inset-inline-end: 0; z-index: 2; box-shadow: -1px 0 0 var(--line); }
@container (min-width: 42rem) {
  :deep(.table-pinned-start) { position: sticky; inset-inline-start: 0; z-index: 1; box-shadow: 1px 0 0 var(--line); }
}
:deep(.business-tfoot .business-th) { background: var(--fill); font-weight: 650; }
</style>
