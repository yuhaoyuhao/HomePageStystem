<template>
  <UInput
    :model-value="draft"
    type="month"
    placeholder="YYYY-MM"
    :aria-label="ariaLabel"
    :disabled="disabled"
    @update:model-value="draft = $event ?? ''"
    @change="commit"
    @blur="commit"
    @keyup.enter="commit"
  />
</template>

<script setup>
import { ref, watch } from 'vue'
import { normalizePeriod } from '../../utils/format'
import { notify } from '../../services/feedback'

/**
 * 统一的账期输入。支持 type=month 的浏览器照常弹月份选择；Safari 桌面版退化成文本框时，
 * 在提交前把「2026/9」之类的写法规范成 YYYY-MM，无法识别的给中文提示并恢复原值。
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
watch(() => props.modelValue, (value) => { draft.value = value || '' })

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
