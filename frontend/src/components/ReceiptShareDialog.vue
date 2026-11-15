<template>
  <DialogPanel v-model="visible" title="收据已生成" description="复制链接发给租客，打开即可查看免登录收据。" width="28rem">
    <div class="share-field">
      <UInput :model-value="link" readonly aria-label="收据链接" />
      <UButton color="primary" variant="solid" @click="copy">复制链接</UButton>
    </div>
    <!-- 刚收完款的这一刻是发现收错的最好时机：管理员在这里一步撤销；
         房管员没有退款权限（ADR-0007），告诉他该找谁，不摆一个点了会被拒的按钮 -->
    <div v-if="undoable || undoHint" class="share-undo" data-test="share-undo">
      <UButton v-if="undoable" color="error" variant="ghost" icon="i-lucide-undo-2" :loading="undoing" data-test="undo-payment" @click="$emit('undo')">收错了，撤销这笔收款</UButton>
      <p v-else class="text-muted">{{ undoHint }}</p>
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

const props = defineProps({
  modelValue: Boolean, code: String, nextLabel: { type: String, default: '' },
  // 撤销刚才这笔收款：能不能撤、怎么撤由调用方决定，这里只摆入口
  undoable: Boolean, undoing: Boolean, undoHint: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue', 'continue', 'undo'])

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
.share-undo { margin-top: var(--sp-2); padding-top: var(--sp-15); border-top: 1px solid var(--line-soft); font-size: var(--fs-sm); }
.share-undo p { margin: 0; }
@media (max-width: 430px) {
  .share-field { grid-template-columns: 1fr; }
  .share-field :deep(button) { width: 100%; }
}
</style>
