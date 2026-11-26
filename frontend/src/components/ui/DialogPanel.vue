<template>
  <component :is="drawer ? USlideover : UModal" v-model:open="open" :title="title" :description="description || undefined"
    v-bind="drawer ? { side } : {}"
    :dismissible="closable && !busy" :close="closable && !busy" :content="{ style: { '--dialog-width': width } }"
    :ui="{ content: drawer ? 'app-drawer' : 'app-modal', header: 'overlay-header', body: 'overlay-body', footer: 'overlay-footer', title: 'overlay-title', description: 'overlay-description' }">
    <template #body><slot /></template>
    <template v-if="$slots.footer" #footer><slot name="footer" /></template>
  </component>
</template>
<script setup>
import { computed, nextTick } from 'vue'
import UModal from '@nuxt/ui/components/Modal.vue'
import USlideover from '@nuxt/ui/components/Slideover.vue'
import { confirmAction } from '../../services/feedback'
const props = defineProps({
  modelValue: Boolean, title: { type: String, required: true }, description: { type: String, default: '' },
  drawer: Boolean, width: { type: String, default: '36rem' }, busy: Boolean, closable: { type: Boolean, default: true },
  side: { type: String, default: 'right' },
  // 表单填过还没保存：点遮罩、按 Esc、点右上角关闭时先问一句，别让一下误触把整份填写清空。
  // 页脚的「取消」是页面自己关的，算明确的放弃，不经过这里
  dirty: Boolean,
})
const emit = defineEmits(['update:modelValue'])
let asking = false
async function close() {
  // 数字框要失焦才把输入的数交出来：光标还在框里就按 Esc，刚敲的数字还没算进表单。
  // 先让焦点离开、等页面把新值传回来，再判断改没改
  const active = typeof document !== 'undefined' ? document.activeElement : null
  if (active && typeof active.blur === 'function' && active.closest?.('[role="dialog"]')) {
    active.blur()
    await nextTick()
  }
  if (props.dirty) {
    if (asking) return
    asking = true
    try {
      const leave = await confirmAction('填写的内容还没保存，关掉就没了。', {
        title: '还没保存', confirmLabel: '不保存，关掉', cancelLabel: '继续填写', tone: 'warning',
      })
      if (!leave) return
    } finally {
      asking = false
    }
  }
  emit('update:modelValue', false)
}
const open = computed({
  get: () => props.modelValue,
  set: (value) => {
    if (value) return emit('update:modelValue', true)
    if (props.busy) return
    close()
  },
})
</script>
