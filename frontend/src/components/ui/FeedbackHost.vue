<template>
  <!-- 弹窗一直挂着、只切开关：回答完之后它要有退场（以前 v-if 一卸载，弹窗一帧消失）。
       退场那一下里内容沿用刚回答的那一条（shown），不闪成空白；连着问下一句时弹窗不关，只把内容换过去 -->
  <DialogPanel :model-value="!!request" :title="shown ? (shown.options.title || (shown.kind === 'prompt' ? '填写信息' : '确认操作')) : '确认操作'"
    width="30rem" @update:model-value="value => !value && finish(false)">
    <div v-if="shown" :key="shown.id" class="arrive">
      <p>{{ shown.message }}</p>
      <!-- 输入框的标签说清楚要填什么（inputLabel）；不给就叫「请填写」，不写「输入内容」这种谁都看不懂的话 -->
      <UFormField v-if="shown.kind === 'prompt'" :label="shown.options.inputLabel || '请填写'" :hint="shown.options.inputHint" class="feedback-input">
        <UInput v-model="input" :type="shown.options.inputType || 'text'" :placeholder="shown.options.placeholder" autofocus class="w-full" @keydown.enter="!$event.isComposing && $event.keyCode !== 229 && finish(true)" />
      </UFormField>
    </div>
    <template #footer>
      <UButton color="neutral" variant="outline" @click="finish(false)">{{ shown?.options.cancelLabel || '取消' }}</UButton>
      <UButton :color="CONFIRM_COLOR[shown?.options.tone] || 'primary'" @click="finish(true)">{{ shown?.options.confirmLabel || '确定' }}</UButton>
    </template>
  </DialogPanel>
</template>
<script setup>
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useToast } from '@nuxt/ui/composables'
import { connectToasts, feedbackState, settleRequest } from '../../services/feedback'
import DialogPanel from './DialogPanel.vue'
import { useUserStore } from '../../stores/user'
// 删除 / 作废等不可逆操作传 danger；warning 用于有副作用但可撤回的操作（批量开单、丢弃修改）
const CONFIRM_COLOR = { danger: 'error', warning: 'warning' }
const toast = useToast()
const user = useUserStore()
// 撤销按钮会发起业务写入，退出或切换账号时一并收起旧会话的提示。
watch(() => user.sessionVersion, () => toast.clear(), { flush: 'sync' })
const disconnect = connectToasts(entry => toast.add(entry), () => user.sessionVersion)
onBeforeUnmount(disconnect)
const request = computed(() => feedbackState.requests[0])
// 正在显示的那一条：请求答完后弹窗还在退场，内容留着，不在退场途中变空
const shown = shallowRef(null)
watch(request, (value) => { if (value) shown.value = value }, { immediate: true })
const input = ref('')
watch(() => request.value?.id, () => { input.value = request.value?.options.initialValue || '' }, { immediate: true })
function finish(accepted) {
  if (!request.value) return
  const value = request.value.kind === 'prompt' ? (accepted ? input.value : null) : accepted
  settleRequest(request.value.id, value)
}
</script>

