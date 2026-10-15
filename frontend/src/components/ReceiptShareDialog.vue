<template>
  <DialogPanel v-model="visible" title="收据已生成" description="复制链接发给租客，打开即可查看免登录收据。" width="28rem">
    <div class="share-field">
      <UInput :model-value="link" readonly aria-label="收据链接" />
      <UButton color="primary" variant="solid" @click="copy">复制链接</UButton>
    </div>
    <template #footer>
      <UButton color="neutral" variant="ghost" @click="preview">预览效果</UButton>
      <UButton color="neutral" variant="outline" @click="visible = false">完成</UButton>
      <UButton v-if="nextLabel" color="primary" @click="continueToNext">{{ nextLabel }}</UButton>
    </template>
  </DialogPanel>
</template>

<script setup>
import { computed } from 'vue'
import DialogPanel from './ui/DialogPanel.vue'
import { notify } from '../services/feedback'

const props = defineProps({ modelValue: Boolean, code: String, nextLabel: { type: String, default: '' } })
const emit = defineEmits(['update:modelValue', 'continue'])

const visible = computed({
  get: () => props.modelValue,
  set: (v) => emit('update:modelValue', v),
})
const link = computed(() => (props.code ? `${location.origin}/receipt/${props.code}` : ''))

const copy = async () => {
  let copied = false
  try {
    await navigator.clipboard.writeText(link.value)
    copied = true
  } catch {
    // 微信内置浏览器等不支持 clipboard API 的兜底
    const ta = document.createElement('textarea')
    ta.value = link.value
    document.body.appendChild(ta)
    ta.select()
    try { copied = document.execCommand('copy') } catch { copied = false }
    ta.remove()
  }
  // 兜底也失败时不能说「已复制」，否则用户发出去的是剪贴板里的旧内容（C-23）
  if (copied) notify.success('链接已复制')
  else notify.warning('复制失败，请长按或手动选中上面的链接复制')
}
const preview = () => window.open(link.value, '_blank')
const continueToNext = () => { visible.value = false; emit('continue') }
</script>

<style scoped>
.share-field { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: var(--sp-1); }
.share-field :deep(input) { min-width: 0; text-overflow: ellipsis; }
@media (max-width: 430px) {
  .share-field { grid-template-columns: 1fr; }
  .share-field :deep(button) { width: 100%; }
}
</style>
