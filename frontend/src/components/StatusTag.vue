<template>
  <el-tag :type="type" :effect="strong ? 'dark' : 'light'" :size="size">
    {{ text }}
  </el-tag>
</template>

<script setup>
/**
 * 状态标签 —— 语义收口件。
 *
 * 收口的原因：全站有 13 处 `el-tag :type="XXX_STATUS[code]?.type"`，写法一模一样，
 * 却各自复制一遍。集中到组件后，「状态必须颜色 + 文字双编码」这条规则
 * 只在组件里存在一次（DESIGN.md §7 的禁忌项），新页面无法再漏。
 *
 * 标签文案不在前端硬编码：`map` 指向 `utils/format.js` 的状态映射表，
 * 那些表的 label 由后端 `/api/v1/meta/enums` 经 `applyEnums` 覆盖。
 *
 * 用法：<StatusTag :map="BILL_STATUS" status="overdue" size="small" strong />
 */
import { computed } from 'vue'

const props = defineProps({
  /** 状态映射表：BILL_STATUS / LEASE_STATUS / REPAIR_STATUS / ROOM_STATUS */
  map: { type: Object, required: true },
  /** 状态 code，例如 overdue / active / pending */
  status: { type: [String, Number], default: '' },
  /** 透传给 el-tag 的尺寸；不传则用 EP 默认 */
  size: { type: String, default: undefined },
  /** 实底强调：仅逾期等需要强提示的场景用（DESIGN.md §4 状态标签） */
  strong: { type: Boolean, default: false },
})

const entry = computed(() => props.map?.[props.status] ?? null)
// 映射表可能是 {label,type}，也可能是纯字符串标签，两种都兜住
const text = computed(() => {
  const v = entry.value
  if (v == null) return props.status || '未知'
  return typeof v === 'string' ? v : (v.label ?? props.status ?? '未知')
})
const type = computed(() => {
  const v = entry.value
  return (v && typeof v === 'object' ? v.type : null) || 'info'
})
</script>
