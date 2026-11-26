<template>
  <!-- 院落平面布局编辑器：先选「画笔」（某间房 / 天井 / 空地），再点格子涂上去。
       一间房可以涂多格（整排的倒座房），但要连成矩形——后端 domain/floor_plan 会校验 -->
  <div class="layout-editor">
    <div class="layout-editor-tools">
      <UFormField label="行数"><USelect v-model="rows" :items="sizeItems" value-key="value" class="layout-size" aria-label="行数" /></UFormField>
      <UFormField label="列数"><USelect v-model="cols" :items="sizeItems" value-key="value" class="layout-size" aria-label="列数" /></UFormField>
      <UButton color="neutral" variant="outline" icon="i-lucide-refresh-ccw" @click="ring">按房号排一圈</UButton>
      <UButton color="neutral" variant="ghost" icon="i-lucide-eraser" @click="clearAll">清空</UButton>
    </div>

    <p class="layout-editor-note">选一支画笔，再点下面的格子。一间房占多格时要连成长方形；天井只有一块。把已经摆好的房间点到别处，它会直接搬过去；再点一次同一格就擦掉。</p>
    <div class="layout-brushes" role="group" aria-label="画笔">
      <button type="button" class="layout-brush is-yard" :aria-pressed="brush === 'yard'" @click="brush = 'yard'">天井</button>
      <button type="button" class="layout-brush is-empty" :aria-pressed="brush === null" @click="brush = null">空地</button>
      <button
        v-for="room in rooms"
        :key="room.id"
        type="button"
        class="layout-brush"
        :class="{ 'is-placed': placedIds.has(room.id) }"
        :aria-pressed="brush === room.id"
        @click="brush = room.id"
      >{{ room.room_no }}</button>
    </div>

    <div class="layout-grid" :style="{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }" data-test="layout-grid">
      <template v-for="(row, r) in grid" :key="r">
        <button
          v-for="(cell, c) in row"
          :key="r + '-' + c"
          type="button"
          class="layout-cell"
          :class="{ 'is-yard': cell === 'yard', 'is-room': typeof cell === 'number' }"
          :aria-label="`第 ${r + 1} 行第 ${c + 1} 格：${cellLabel(cell) || '空地'}`"
          @click="paint(r, c)"
        >{{ cellLabel(cell) }}</button>
      </template>
    </div>

    <p v-if="unplaced.length" class="layout-editor-note">还没摆的房间：{{ unplaced.map((room) => room.room_no).join('、') }}（不摆也行，看板会把它们列在平面图下面）</p>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

const props = defineProps({
  // 院落现有布局（courtyard.layout），null = 还没摆
  layout: { type: Array, default: null },
  // 这个院落的房间，按房号排好
  rooms: { type: Array, required: true },
})

const MAX = 12
const sizeItems = Array.from({ length: MAX }, (_, i) => ({ label: String(i + 1), value: i + 1 }))
const roomIds = computed(() => new Set(props.rooms.map((room) => room.id)))
const nameOf = computed(() => new Map(props.rooms.map((room) => [room.id, room.room_no])))

const blank = (r, c) => Array.from({ length: r }, () => Array.from({ length: c }, () => null))

// 已删除或换了院落的房间在布局里当空地，和看板同一个处理
const initial = () => {
  if (!Array.isArray(props.layout) || !props.layout.length) return blank(3, 4)
  return props.layout.map((row) => row.map((cell) => (cell === 'yard' || roomIds.value.has(cell) ? cell : null)))
}

const grid = ref(initial())
const rows = ref(grid.value.length)
const cols = ref(grid.value[0].length)
const brush = ref(props.rooms[0]?.id ?? 'yard')

watch([rows, cols], ([r, c]) => {
  grid.value = Array.from({ length: r }, (_, i) => Array.from({ length: c }, (_, j) => grid.value[i]?.[j] ?? null))
})

const placedIds = computed(() => new Set(grid.value.flat().filter((cell) => typeof cell === 'number')))
const unplaced = computed(() => props.rooms.filter((room) => !placedIds.value.has(room.id)))
const cellLabel = (cell) => (cell === 'yard' ? '天井' : typeof cell === 'number' ? nameOf.value.get(cell) : '')

const isRect = (spots) => {
  const rs = spots.map(([i]) => i), cs = spots.map(([, j]) => j)
  return (Math.max(...rs) - Math.min(...rs) + 1) * (Math.max(...cs) - Math.min(...cs) + 1) === spots.length
}

// 替人守住「一间房 / 天井要连成矩形」：涂到新格子后形状不再是矩形，就当成把它搬过去（清掉旧格子），
// 而不是留下散在两处的格子，等保存时才被后端拒绝、再一格格去找。
// 同一支画笔再点同一格是擦掉，点错了能直接收回。
function paint(r, c) {
  const value = brush.value
  if (value !== null && grid.value[r][c] === value) {
    grid.value[r][c] = null
    return
  }
  if (value !== null) {
    const spots = []
    grid.value.forEach((row, i) => row.forEach((cell, j) => { if (cell === value) spots.push([i, j]) }))
    if (spots.length && !isRect([...spots, [r, c]])) spots.forEach(([i, j]) => { grid.value[i][j] = null })
  }
  grid.value[r][c] = value
}

function clearAll() {
  grid.value = blank(rows.value, cols.value)
}

/** 最常见的平房院子：房间沿四边排一圈，中间是天井。顺时针从左上角开始，按房号顺序 */
function ring() {
  const ids = props.rooms.map((room) => room.id)
  const n = ids.length
  if (!n) return
  if (n < 4) {
    rows.value = 2
    cols.value = n
    grid.value = [ids.slice(), Array.from({ length: n }, () => 'yard')]
    return
  }
  let c = 3
  while (4 * c - 4 < n) c += 1
  let r = c
  if (r > 3 && 2 * c + 2 * (r - 1) - 4 >= n) r -= 1
  c = Math.min(c, MAX)
  r = Math.min(r, MAX)
  const g = blank(r, c)
  for (let i = 1; i < r - 1; i += 1) for (let j = 1; j < c - 1; j += 1) g[i][j] = 'yard'
  const path = []
  for (let j = 0; j < c; j += 1) path.push([0, j])
  for (let i = 1; i < r; i += 1) path.push([i, c - 1])
  for (let j = c - 2; j >= 0; j -= 1) path.push([r - 1, j])
  for (let i = r - 2; i >= 1; i -= 1) path.push([i, 0])
  path.slice(0, n).forEach(([i, j], k) => { g[i][j] = ids[k] })
  rows.value = r
  cols.value = c
  grid.value = g
}

/** 交给保存接口的值：一格都没摆就是「没有布局」 */
const value = () => (grid.value.flat().some((cell) => cell !== null) ? grid.value.map((row) => row.slice()) : null)
// 改过没有：弹窗据此决定点遮罩时要不要先问一句（涂了十几格一碰就没，最心疼）
const start = JSON.stringify(value())
const dirty = computed(() => JSON.stringify(value()) !== start)

defineExpose({ grid, rows, cols, brush, paint, ring, clearAll, value, unplaced, dirty })
</script>

<style scoped>
.layout-editor { display: flex; flex-direction: column; gap: var(--sp-15); }
.layout-editor-tools { display: flex; flex-wrap: wrap; align-items: flex-end; gap: var(--sp-15); }
.layout-size { width: 5.5rem; }
.layout-editor-note { font-size: var(--fs-xs); color: var(--text-muted); }
.layout-brushes { display: flex; flex-wrap: wrap; gap: var(--sp-05); }
.layout-brush { min-height: var(--control-height); padding: var(--sp-0) var(--sp-15); border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--card); color: var(--text-body); font-size: var(--fs-sm); font-variant-numeric: tabular-nums; cursor: pointer; }
.layout-brush.is-placed { color: var(--text-muted); }
.layout-brush.is-yard { background: var(--fill-hover); }
.layout-brush.is-empty { border-style: dashed; }
.layout-brush[aria-pressed='true'] { border-color: var(--text-title); outline: 1px solid var(--text-title); color: var(--text-title); font-weight: 600; }
.layout-grid { display: grid; gap: 2px; /* token-ok: 墙线宽度，与看板平面图一致 */ padding: 2px; /* token-ok: 外墙线 */ background: var(--text-title); border-radius: var(--radius-xs); }
.layout-cell { min-height: 52px; min-width: 0; padding: var(--sp-05); border: 0; background: var(--fill); color: var(--text-title); font-size: var(--fs-2xs); font-weight: 600; font-variant-numeric: tabular-nums; cursor: pointer; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.layout-cell:hover { background: var(--card); }
.layout-cell.is-room { background: var(--card); }
.layout-cell.is-yard { background: var(--fill-hover); color: var(--text-muted); font-weight: 400; }
</style>
