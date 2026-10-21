<template>
  <div class="data-table-frame" :style="{ '--table-sticky-offset': typeof stickyOffset === 'number' ? `${stickyOffset}px` : stickyOffset }">
  <p v-if="overflowing" :id="hintId" class="table-scroll-hint"><UIcon name="i-lucide-move-horizontal" />左右滚动可查看全部列</p>
  <div v-if="stickyHeader" ref="stickyAnchor" class="table-sticky-header" :class="{ active: stickyActive }" aria-hidden="true" inert>
    <div ref="stickyViewport" class="table-sticky-viewport" />
  </div>
  <div class="data-table-body">
  <UTable ref="tableRef" :data="rows" :columns="tableColumns" :loading="loading" :empty="emptyLabel" class="data-table"
    :tabindex="overflowing ? 0 : undefined" :aria-label="overflowing ? '表格，可左右滚动查看全部列' : undefined" :aria-describedby="overflowing ? hintId : undefined"
    :on-select="selectable ? selectRow : undefined" :ui="{ root: 'data-table-scroll', base: 'business-table', th: 'business-th', td: 'business-td', tfoot: 'business-tfoot' }">
    <template v-for="column in leafColumns" :key="column.id" #[column.slot]="{ row }">
      <slot :name="column.id" :row="row.original" :index="row.index">{{ read(row.original, column.id) ?? '—' }}</slot>
    </template>
    <template v-if="$slots.empty" #empty><slot name="empty" /></template>
  </UTable>
  <!-- 横向滚动的边缘渐隐：滚到头/尾时自动淡出，替代「这里还有内容」的暗示。
       z-index 低于固定列（.table-pinned-* 是 2），所以渐隐盖不住钉住的列。 -->
  <span class="table-fade table-fade-left" :style="{ opacity: fadeLeft }" aria-hidden="true" />
  <span class="table-fade table-fade-right" :style="{ opacity: fadeRight }" aria-hidden="true" />
  </div>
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
// 横向滚动的边缘渐隐强度：贴边时最深，滚过去就淡出
const fadeLeft = ref(0), fadeRight = ref(0)
const FADE_DISTANCE = 40
let observer, fadeFrame = 0
function updateFades() {
  const element = tableRef.value?.$el
  const max = element ? element.scrollWidth - element.clientWidth : 0
  if (!element || max <= 0) { fadeLeft.value = 0; fadeRight.value = 0; return }
  const left = element.scrollLeft
  fadeLeft.value = Math.min(1, Math.max(0, left / FADE_DISTANCE))
  fadeRight.value = Math.min(1, Math.max(0, (max - left) / FADE_DISTANCE))
}
function scheduleFades() {
  if (fadeFrame) return
  fadeFrame = requestAnimationFrame(() => { fadeFrame = 0; updateFades() })
}
function measureOverflow() {
  const element = tableRef.value?.$el
  overflowing.value = !!element && element.scrollWidth > element.clientWidth + 1
  updateFades()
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
  const scroller = tableRef.value?.$el
  if (scroller) scroller.addEventListener('scroll', scheduleFades, { passive: true })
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
onBeforeUnmount(() => {
  observer?.disconnect()
  window.removeEventListener('scroll', syncStickyHeader, true)
  tableRef.value?.$el?.removeEventListener('scroll', scheduleFades)
  if (fadeFrame) cancelAnimationFrame(fadeFrame)
})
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
  emit('select', row.original)
}
</script>
<style scoped>
.data-table-frame, .data-table { min-width: 0; }
.data-table-frame { container-type: inline-size; }
.table-sticky-header { position: sticky; top: var(--table-sticky-offset, 0px); z-index: 3; height: 0; visibility: hidden; pointer-events: none; }
.table-sticky-header.active { visibility: visible; }
.table-sticky-viewport { overflow: hidden; background: var(--table-header); box-shadow: 0 1px 0 var(--line); }
.table-scroll-hint { display: flex; align-items: center; gap: var(--sp-1); margin-bottom: var(--sp-1); font-size: var(--fs-xs); color: var(--text-muted); }
:deep(.table-pinned-start), :deep(.table-pinned-end) { background: var(--card); }
:deep(th.table-pinned-start), :deep(th.table-pinned-end) { background: var(--table-header); }
:deep(.business-table tbody tr:hover .table-pinned-start), :deep(.business-table tbody tr:hover .table-pinned-end) { background: var(--fill); }
:deep(.table-pinned-end) { position: sticky; inset-inline-end: 0; z-index: 2; box-shadow: -1px 0 0 var(--line); }
@container (min-width: 42rem) {
  :deep(.table-pinned-start) { position: sticky; inset-inline-start: 0; z-index: 1; box-shadow: 1px 0 0 var(--line); }
}
:deep(.business-tfoot .business-th) { background: var(--fill); font-weight: 650; }
</style>
