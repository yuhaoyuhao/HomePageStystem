<template>
  <DialogPanel v-if="request" :key="request.id" :model-value="true" :title="request.options.title || (request.kind === 'prompt' ? '填写信息' : '确认操作')"
    width="30rem" @update:model-value="value => !value && finish(false)">
    <p>{{ request.message }}</p>
    <UFormField v-if="request.kind === 'prompt'" label="输入内容" class="feedback-input">
      <UInput v-model="input" :type="request.options.inputType || 'text'" autofocus class="w-full" @keydown.enter="!$event.isComposing && $event.keyCode !== 229 && finish(true)" />
    </UFormField>
    <template #footer>
      <UButton color="neutral" variant="outline" @click="finish(false)">{{ request.options.cancelLabel || '取消' }}</UButton>
      <UButton :color="CONFIRM_COLOR[request.options.tone] || 'primary'" @click="finish(true)">{{ request.options.confirmLabel || '确定' }}</UButton>
    </template>
  </DialogPanel>
</template>
<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useToast } from '@nuxt/ui/composables'
import { connectToasts, feedbackState, settleRequest } from '../../services/feedback'
import DialogPanel from './DialogPanel.vue'
// 删除 / 作废等不可逆操作传 danger；warning 用于有副作用但可撤回的操作（批量开单、丢弃修改）
const CONFIRM_COLOR = { danger: 'error', warning: 'warning' }
const toast = useToast()
const disconnect = connectToasts(entry => toast.add(entry))
onBeforeUnmount(disconnect)
const request = computed(() => feedbackState.requests[0])
const input = ref('')
watch(() => request.value?.id, () => { input.value = request.value?.options.initialValue || '' }, { immediate: true })
function finish(accepted) {
  if (!request.value) return
  const value = request.value.kind === 'prompt' ? (accepted ? input.value : null) : accepted
  settleRequest(request.value.id, value)
}
</script>

