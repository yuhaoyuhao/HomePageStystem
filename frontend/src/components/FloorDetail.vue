<template>
  <!-- 房态看板检视器的主体：若干「标签 — 值」行 + 一组操作按钮。
       宽屏放在平面图右侧，窄屏放进抽屉，两处用同一份（房态看板 RoomBoard） -->
  <div class="floor-detail">
    <dl v-if="rows.length" class="floor-detail-rows">
      <div v-for="row in rows" :key="row[0]" class="floor-detail-row"><dt>{{ row[0] }}</dt><dd :class="row[2]">{{ row[1] }}</dd></div>
    </dl>
    <div v-if="actions.length" class="floor-detail-actions">
      <UButton
        v-for="(action, i) in actions"
        :key="action.label"
        :color="i === 0 ? 'primary' : 'neutral'"
        :variant="i === 0 ? 'solid' : 'outline'"
        :disabled="action.disabled"
        block
        @click="$emit('go', action)"
      >{{ action.label }}</UButton>
    </div>
  </div>
</template>

<script setup>
defineProps({
  // [标签, 值, 值的 class（可选，如 'is-red'）]
  rows: { type: Array, default: () => [] },
  // { label, to?, disabled? }：第一个是主操作
  actions: { type: Array, default: () => [] },
})
defineEmits(['go'])
</script>

<style scoped>
.floor-detail-rows { margin: var(--sp-0); }
.floor-detail-row { display: flex; align-items: baseline; justify-content: space-between; gap: var(--sp-15); padding: var(--sp-1) var(--sp-0); border-bottom: 1px solid var(--line-soft); font-size: var(--fs-xs); }
.floor-detail-row:last-child { border-bottom: 0; }
.floor-detail-row dt { color: var(--text-muted); white-space: nowrap; }
.floor-detail-row dd { margin: var(--sp-0); font-weight: 550; color: var(--text-title); text-align: right; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.floor-detail-row dd.is-red { color: var(--danger); }
.floor-detail-actions { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--sp-1); margin-top: var(--sp-15); }
</style>
