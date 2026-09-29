<template>
  <el-dialog v-model="visible" title="收据已生成" width="440px">
    <p class="share-tip">复制链接通过微信发给对方,打开就是免登录收据页,截图即可存档。</p>
    <el-input :model-value="link" readonly>
      <template #append><el-button @click="copy">复制链接</el-button></template>
    </el-input>
    <template #footer>
      <el-button @click="preview">预览效果</el-button>
      <el-button type="primary" @click="visible = false">完成</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed } from 'vue'
import { ElMessage } from 'element-plus'

const props = defineProps({ modelValue: Boolean, code: String })
const emit = defineEmits(['update:modelValue'])

const visible = computed({
  get: () => props.modelValue,
  set: (v) => emit('update:modelValue', v),
})
const link = computed(() => (props.code ? `${location.origin}/receipt/${props.code}` : ''))

const copy = async () => {
  try {
    await navigator.clipboard.writeText(link.value)
  } catch {
    // 微信内置浏览器等不支持 clipboard API 的兜底
    const ta = document.createElement('textarea')
    ta.value = link.value
    document.body.appendChild(ta)
    ta.select()
    document.execCommand('copy')
    ta.remove()
  }
  ElMessage.success('链接已复制')
}
const preview = () => window.open(link.value, '_blank')
</script>

<style scoped>
.share-tip { font-size: var(--fs-2xs); color: var(--text-secondary); margin: 0 0 12px; line-height: 1.6; }
</style>
