<template>
  <div class="meter-row">
    <span class="meter-name">{{ title }}</span>
    <span class="text-muted num">上次 {{ cell.previous_reading ?? '—' }}</span>
    <MeterReadingInput :cell="cell" :label="label" :disabled="disabled" :max="max" @change="emit('change', $event)" @enter="emit('enter', $event)" />
    <span class="usage num">{{ usage === null ? '—' : `${usage} ${unit} ·` }}</span>
    <AmountValue :value="amount" tone="ok" />
  </div>
</template>

<script setup>
// 抄表页手机卡片里的一行电表：上次读数、本次读数输入、用量与金额预览。
import { computed } from 'vue'
import AmountValue from '../ui/AmountValue.vue'
import MeterReadingInput from './MeterReadingInput.vue'
import { meterAmount, meterUsage } from '../../utils/meterMoney'

const props = defineProps({
  title: { type: String, required: true },
  unit: { type: String, required: true },
  cell: { type: Object, required: true },
  label: { type: String, required: true },
  disabled: { type: Boolean, default: false },
  max: { type: Number, default: undefined },
})
const emit = defineEmits(['change', 'enter'])

const usage = computed(() => meterUsage(props.cell.edit, props.cell.previous_reading))
const amount = computed(() => meterAmount(props.cell.edit, props.cell.previous_reading, props.cell.unit_price))
</script>
