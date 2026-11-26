<template>
  <div v-if="state === 'legacy'" class="water-cell locked">
    <span class="num">历史水表 {{ money(cell.legacy_amount) }}</span>
    <span class="water-flag text-muted">该账期以前按水表计</span>
  </div>
  <div v-else-if="cell.locked" class="water-cell locked">
    <span class="num">{{ lockedText }}</span>
    <span class="water-flag text-muted" title="本月账单已收齐，水费不能再改；录错了请联系管理员">已收齐，不能改</span>
  </div>
  <div v-else class="water-cell">
    <div class="water-mode-group" role="group" :aria-label="`${label}水费录入方式`">
      <!-- 按钮文字缩成两个字省宽度，读屏仍读完整名称（aria-label） -->
      <button
        v-for="mode in MODES"
        :key="mode.value"
        type="button"
        class="water-mode"
        :class="{ active: cell.editMode === mode.value }"
        :aria-label="mode.full"
        :aria-pressed="cell.editMode === mode.value"
        :disabled="disabled"
        @click="emit('update', { editMode: mode.value })"
      >{{ mode.text }}</button>
    </div>
    <div class="water-input-line">
      <UInputNumber
        v-if="cell.editMode === 'amount'"
        :model-value="cell.editAmount"
        :min="0"
        :max="moneyMax"
        :step="1"
        :step-snapping="false"
        :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }"
        :disabled="disabled"
        placeholder="本月水费金额"
        class="meter-input water-input"
        :data-meter-input="true"
        :aria-label="`${label}本月水费金额（元）`"
        @update:model-value="emit('update', { editAmount: $event })"
        @keyup.enter="emit('enter', $event)"
      />
      <template v-else>
        <!-- 紧凑的「大人 [n]」「小孩 [n]」输入：标签贴在输入框左侧，参与 Enter 跳格。
             小孩为 0 时弱化显示，不抢视线；有小孩时与大人同等显示 -->
        <label v-for="field in headcountFields" :key="field.key" class="headcount-input" :class="{ muted: field.muted }">
          <span class="headcount-label">{{ field.text }}</span>
          <UInputNumber
            :model-value="cell[field.key]"
            :min="field.min"
            :max="field.max"
            :step="1"
            :disabled="disabled"
            class="meter-input water-count"
            :class="{ 'is-dirty': state === 'dirty' }"
            :data-meter-input="true"
            :aria-label="`${label}本月水费${field.text}数`"
            @update:model-value="emit('update', { [field.key]: $event })"
            @keyup.enter="emit('enter', $event)"
          />
        </label>
      </template>
      <button
        v-if="hasRecord"
        type="button"
        class="water-delete"
        :disabled="disabled"
        :aria-label="`删除${label}本月水费记录`"
        @click="emit('remove')"
      >删除</button>
    </div>
    <span v-if="cell.error" class="meter-error">{{ cell.error }}</span>
  </div>
</template>

<script setup>
// 抄表页的水费格：按人数（大人 / 小孩）或按金额录入。格子状态与金额规则在 utils/meterWater，
// 这里只渲染与发事件；改值、删除、Enter 跳格都交回页面处理（页面持有保存状态）。
// 三种形态：旧账期按水表计过的段（只读）、已锁定（只读）、可编辑。模板根上不要放注释节点：
// 多一个节点就成了多根组件，页面给的 class 与作用域样式落不到这一格上。
// 样式在 MeterSheet.vue 里用 :deep() 给，本组件不带样式。
import { computed } from 'vue'
import UInputNumber from '@nuxt/ui/components/InputNumber.vue'
import { money } from '../../utils/format'
import { headcountLimits, headcountText } from '../../utils/headcount'
import { waterHasRecord, waterState } from '../../utils/meterWater'

const props = defineProps({
  row: { type: Object, required: true },
  // 读屏用的格子名：房号（含分段区间）
  label: { type: String, required: true },
  disabled: { type: Boolean, default: false },
  moneyMax: { type: Number, default: undefined },
})
const emit = defineEmits(['update', 'remove', 'enter'])

const MODES = [
  { value: 'persons', text: '人数', full: '按人数' },
  { value: 'amount', text: '金额', full: '按金额' },
]

const cell = computed(() => props.row.water)
const state = computed(() => waterState(cell.value))
const hasRecord = computed(() => waterHasRecord(cell.value))
const lockedText = computed(() => {
  if (!hasRecord.value) return '未录'
  return cell.value.mode === 'amount' ? '按金额' : headcountText(cell.value.adults, cell.value.children)
})
// 入住人数上下限取自后端（GET /config 的 `_limits`，所有者 domain/limits.py）
const headcountFields = computed(() => {
  const hc = headcountLimits()
  return [
    { key: 'editAdults', text: '大人', min: hc.adultsMin, max: hc.adultsMax, muted: false },
    { key: 'editChildren', text: '小孩', min: hc.childrenMin, max: hc.childrenMax, muted: !Number(cell.value.editChildren) },
  ]
})
</script>
