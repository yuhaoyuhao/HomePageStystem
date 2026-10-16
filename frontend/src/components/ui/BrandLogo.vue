<template>
  <span class="brand-lockup">
    <span class="brand-emblem"><CourtyardMark /></span>
    <span class="brand-name" :class="{ 'sr-only': compact }">{{ name }}</span>
  </span>
</template>
<script setup>
import CourtyardMark from './CourtyardMark.vue'
defineProps({ name: { type: String, default: '院落经营台' }, compact: Boolean })
</script>
<style scoped>
.brand-lockup { display: inline-flex; min-width: 0; align-items: center; gap: var(--sp-15); color: var(--text-title); font-weight: 650; font-size: var(--fs-md); }
/* 品牌块是首屏唯一「实心发光」的元件：侧栏全是浅色纸面，没有一个实心块，
   品牌不靠它就只是导航上方的一行文字。琥珀渐变 + glow 是整屏的视觉落款。 */
.brand-emblem { display: grid; place-items: center; width: var(--control-height); height: var(--control-height); flex-shrink: 0; border: 0; border-radius: var(--radius-sm); background: linear-gradient(150deg, var(--primary-mid), var(--primary)); box-shadow: 0 4px 10px var(--glow); }
.brand-emblem :deep(.courtyard-mark) { width: var(--fs-icon); height: var(--fs-icon); }
/* 压在琥珀块上的院落图标改单色深色：原来的多层填色是为浅底设计的，
   放到实心琥珀上，墙的近白色会把整块打散。 */
.brand-emblem :deep(.courtyard-mark) { color: var(--on-primary); }
.brand-emblem :deep(.courtyard-roof), .brand-emblem :deep(.courtyard-opening), .brand-emblem :deep(.courtyard-door) { fill: var(--on-primary); }
.brand-emblem :deep(.courtyard-wall) { fill: var(--on-primary); opacity: .38; }
.brand-emblem :deep(.courtyard-detail) { stroke: var(--on-primary); }
.brand-name { min-width: 0; overflow-wrap: anywhere; }
</style>
