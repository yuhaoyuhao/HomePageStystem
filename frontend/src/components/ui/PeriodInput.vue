<template>
  <UInput
    ref="periodInput"
    class="app-period-input"
    :model-value="draft"
    type="text"
    placeholder="YYYY-MM"
    :aria-label="ariaLabel"
    :disabled="disabled"
    :ui="{ trailing: 'pointer-events-auto' }"
    @update:model-value="draft = $event ?? ''"
    @change="commit"
    @blur="commit"
    @keydown.enter="onPlainEnter($event, commit)"
  >
    <template #trailing>
      <UPopover v-model:open="open" :reference="periodInput?.$el" :content="{ align: 'start' }" :ui="{ content: 'period-popover' }">
        <UButton color="neutral" variant="ghost" icon="i-lucide-calendar-days" :disabled="disabled" :aria-label="`选择${ariaLabel}`" />
        <template #content>
          <section class="period-picker" :aria-label="`${ariaLabel}月份选择`">
            <header class="period-year">
              <UButton color="neutral" variant="ghost" icon="i-lucide-chevron-left" aria-label="上一年" :disabled="year <= 2000" @click="year--" />
              <strong class="num" aria-live="polite">{{ year }}年</strong>
              <UButton color="neutral" variant="ghost" icon="i-lucide-chevron-right" aria-label="下一年" :disabled="year >= 2099" @click="year++" />
            </header>
            <div class="period-months" role="group" aria-label="月份">
              <UButton
                v-for="month in 12"
                :key="month"
                :color="isSelected(month) ? 'primary' : 'neutral'"
                :variant="isSelected(month) ? 'solid' : 'ghost'"
                :aria-label="`${year}年${month}月`"
                :aria-pressed="isSelected(month)"
                :class="{ 'current-month': monthValue(month) === periodStr() }"
                @click="selectPeriod(monthValue(month))"
              >{{ month }}月</UButton>
            </div>
            <footer class="period-actions">
              <UButton v-if="clearable" color="neutral" variant="ghost" @click="selectPeriod('')">清空</UButton>
              <UButton color="primary" variant="soft" @click="selectPeriod(periodStr())">本月</UButton>
            </footer>
          </section>
        </template>
      </UPopover>
    </template>
  </UInput>
</template>

<script setup>
import { ref, watch } from 'vue'
import { normalizePeriod, periodStr } from '../../utils/format'
import { onPlainEnter } from '../../utils/keyboard'
import { notify } from '../../services/feedback'

/**
 * 统一的账期输入与月份面板。在提交前把「2026/9」之类的写法规范成 YYYY-MM，
 * 无法识别的给中文提示并恢复原值。
 * 只有规范后的值真正变化时才发 update:modelValue 与 change，页面据此重新查询。
 */
const props = defineProps({
  modelValue: { type: String, default: '' },
  ariaLabel: { type: String, default: '账期' },
  disabled: Boolean,
  clearable: Boolean,
})
const emit = defineEmits(['update:modelValue', 'change'])
const draft = ref(props.modelValue || '')
const periodInput = ref(null)
const open = ref(false)
const year = ref(Number(periodStr().slice(0, 4)))
watch(() => props.modelValue, (value) => { draft.value = value || '' })
watch(open, (value) => {
  if (value) year.value = Number((normalizePeriod(draft.value) || periodStr()).slice(0, 4))
})
watch(() => props.disabled, (value) => { if (value) open.value = false })

const monthValue = month => `${year.value}-${String(month).padStart(2, '0')}`
const isSelected = month => monthValue(month) === normalizePeriod(draft.value)
const selectPeriod = value => {
  draft.value = value
  commit()
  open.value = false
}

const commit = () => {
  const normalized = normalizePeriod(draft.value)
  if (normalized === null || (normalized === '' && !props.clearable)) {
    notify.warning(normalized === null ? '账期格式应为 YYYY-MM，例如 2026-09' : '请填写账期')
    draft.value = props.modelValue || ''
    return
  }
  draft.value = normalized
  if (normalized === (props.modelValue || '')) return
  emit('update:modelValue', normalized)
  emit('change', normalized)
}

defineExpose({ commit })
</script>

<style scoped>
.period-picker { width: 100%; padding: var(--sp-15); color: var(--text-body); }
.period-year { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-1); margin-bottom: var(--sp-1); }
.period-year strong { color: var(--text-title); font-size: var(--fs-md); }
.period-months { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--sp-05); }
.period-months :deep(button) { justify-content: center; }
.current-month { box-shadow: inset 0 0 0 1px var(--primary); }
.period-actions { display: flex; justify-content: flex-end; gap: var(--sp-1); border-top: 1px solid var(--line); margin-top: var(--sp-15); padding-top: var(--sp-1); }
</style>
