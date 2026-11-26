<template>
  <span class="meter-status" :title="titleText">
    <span v-for="item in statuses" :key="item.label" class="status-item">
      <StateMarker :color="item.color" /><span>{{ item.label }}</span>
    </span>
  </span>
</template>

<script setup>
// 抄表页一行（一户）的状态：有错误 / 请核对用量 / 未保存 / 水费已算好 / 已收齐不能改，都没有时给一个结论。
// 结论「电表未录 / 水费未录 / 已录完」取后端给的 row.missing（口径归 utility_billing.missing_entries，
// 与「本月要做的事」同一份）：以前这里从格子推断，水费预填一保存，没抄电表的户也显示「已录入」。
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

const errorText = computed(() => [props.row.water, props.row.electric].find((cell) => cell.error)?.error || '')
const LOCKED_HINT = '本月账单已收齐，读数和水费不能再改；录错了请联系管理员'
const titleText = computed(() => errorText.value || ([props.row.water, props.row.electric].some((cell) => cell.locked) ? LOCKED_HINT : undefined))

const statuses = computed(() => {
  const { water, electric } = props.row
  const cells = [water, electric]
  const waterSt = waterState(water)
  const changed = isReadingChanged(electric)
  const firstReading = electric.previous_reading === null || electric.previous_reading === undefined
  const belowLast = changed && !firstReading && !isBlankValue(electric.edit) && meterUsage(electric.edit, electric.previous_reading) === null
  const list = []
  if (cells.some((cell) => cell.error) || belowLast) list.push({ label: belowLast ? '低于上次读数' : '有错误', color: 'var(--danger)' })
  if (props.checkHint) list.push({ label: '请核对用量', color: 'var(--warning)' })
  if (changed || waterSt === 'dirty') list.push({ label: '未保存', color: 'var(--warning)' })
  if (waterSt === 'prefill') list.push({ label: '水费已算好，待保存', color: 'var(--info)' })
  if (cells.some((cell) => cell.locked)) list.push({ label: '已收齐，不能改', color: 'var(--neutral)' })
  if (!list.length) {
    const missing = props.row.missing || []
    if (missing.includes('electric')) list.push({ label: '电表未录', color: 'var(--warning)' })
    if (missing.includes('water')) list.push({ label: '水费未录', color: 'var(--warning)' })
    if (!list.length) list.push({ label: '已录完', color: 'var(--success)' })
  }
  return list
})
</script>
