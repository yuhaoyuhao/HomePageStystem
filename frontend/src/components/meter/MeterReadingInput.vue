<template>
  <div class="meter-input-wrap" :class="{ 'is-dirty': dirty }">
    <!-- 下限只给 0：电表不会倒转，但下限设成上次读数的话，NumberField 失焦时会把手误的 120
         悄悄夹成上次读数 1250，按 0 用量入库（C-01）。低于上次读数在状态列标红，保存时后端拒绝这一格 -->
    <UInputNumber
      :model-value="cell.edit"
      :min="0"
      :max="max"
      :step="0.01"
      :step-snapping="false"
      :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }"
      :disabled="disabled"
      placeholder="读数"
      class="meter-input"
      :class="{ 'is-dirty': dirty }"
      :data-meter-input="true"
      :aria-label="label"
      @update:model-value="emit('change', $event)"
      @keyup.enter="emit('enter', $event)"
    />
    <span v-if="cell.error" class="meter-error">{{ cell.error }}</span>
  </div>
</template>

<script setup>
// 抄表页的电表读数格。改值与 Enter 跳格交回页面处理；样式在 MeterSheet.vue 里给。
import { computed } from 'vue'
import UInputNumber from '@nuxt/ui/components/InputNumber.vue'
import { isReadingChanged } from '../../utils/meterReading'

const props = defineProps({
  cell: { type: Object, required: true },
  // 读屏用的输入框名：房号（含分段区间）+ 本次读数
  label: { type: String, required: true },
  disabled: { type: Boolean, default: false },
  max: { type: Number, default: undefined },
})
const emit = defineEmits(['change', 'enter'])

const dirty = computed(() => isReadingChanged(props.cell))
</script>
