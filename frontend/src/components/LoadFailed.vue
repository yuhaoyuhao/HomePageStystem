<template>
  <el-empty v-if="error" class="load-failed" :description="description" :image-size="90">
    <el-button type="primary" :loading="retrying" @click="onRetry">重新加载</el-button>
  </el-empty>
</template>

<script setup>
/**
 * 列表/区块的加载失败态 —— 语义收口件。
 *
 * 收口的原因：useListPage 已经统一吐出了 `error`，但多数页面只解构出来、
 * 模板里根本没用，于是接口一挂就是一张空表，没有任何提示也无法重试。
 * 这里让页面只需写一行，且不必再手写 v-if——组件自己判断 error。
 *
 * 用法：<LoadFailed :error="error" desc="合同列表加载失败，请检查网络后重试" @retry="load" />
 */
import { ref } from 'vue'

const props = defineProps({
  /** 直接把 useListPage 的 error 传进来（它是个 Error 对象，有值即失败） */
  error: { type: [Object, Error, String, Boolean], default: null },
  description: { type: String, default: '加载失败，请检查网络后重试' },
  /** 失败后重试的间隔，防止连点 */
  cooldown: { type: Number, default: 0 },
})

const emit = defineEmits(['retry'])
const retrying = ref(false)

const onRetry = async () => {
  if (retrying.value) return
  retrying.value = true
  try {
    emit('retry')
  } finally {
    // 交给父组件的 error 变化来复位；这里兜一个上限，避免父组件不处理时永久 loading
    setTimeout(() => { retrying.value = false }, 3000)
  }
}
</script>

<style scoped>
/* 失败态要占住整块区域，避免表格/卡片的高度塌陷导致页面跳动 */
.load-failed {
  padding: var(--sp-4) 0;
}
</style>
