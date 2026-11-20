<template>
  <span class="meter-status" :title="errorText">
    <span v-for="item in statuses" :key="item.label" class="status-item">
      <StateMarker :color="item.color" /><span>{{ item.label }}</span>
    </span>
  </span>
</template>

<script setup>
// 抄表页一行（一户）的状态：有错误 / 请核对用量 / 未保存 / 预填待确认 / 已锁定，都没有时给一个结论。
// 优先级与页面顶部的四格计数（roomTally）一致。
import { computed } from 'vue'
import StateMarker from '../ui/StateMarker.vue'
import { meterUsage } from '../../utils/meterMoney'
import { isReadingChanged } from '../../utils/meterReading'
import { isBlankValue, waterState } from '../../utils/meterWater'

const props = defineProps({
  row: { type: Object, required: true },
  // 用量核对提示（页面按后端给的阈值算好）；有内容就标「请核对用量」
  checkHint: { type: String, default: '' },
})

const errorText = computed(() => [props.row.water, props.row.electric].find((cell) => cell.error)?.error || undefined)

const statuses = computed(() => {
  const { water, electric } = props.row
  const cells = [water, electric]
  const waterSt = waterState(water)
  const changed = isReadingChanged(electric)
  const firstReading = electric.previous_reading === null || electric.previous_reading === undefined
  const belowLast = changed && !firstReading && !isBlankValue(electric.edit) && meterUsage(electric.edit, electric.previous_reading) === null
  const waterUnset = waterSt === 'empty'
  const list = []
  if (cells.some((cell) => cell.error) || belowLast) list.push({ label: belowLast ? '低于上次读数' : '有错误', color: 'var(--danger)' })
  if (props.checkHint) list.push({ label: '请核对用量', color: 'var(--warning)' })
  if (changed || waterSt === 'dirty') list.push({ label: '未保存', color: 'var(--warning)' })
  if (waterSt === 'prefill') list.push({ label: '预填待确认', color: 'var(--info)' })
  if (cells.some((cell) => cell.locked)) list.push({ label: '已锁定', color: 'var(--neutral)' })
  if (!list.length) list.push({ label: waterUnset ? '本月不录水费' : firstReading ? '首次抄表' : '已录入', color: waterUnset ? 'var(--neutral)' : 'var(--success)' })
  return list
})
</script>
