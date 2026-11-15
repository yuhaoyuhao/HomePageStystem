<template>
  <!-- 逐位滚动的数字（工作台主数字与数据条）。每一位数字是一个格子：
       格子里放着真实的那一位（透明，占宽度，可选中、可复制、读屏照常读），
       看得见的 0–9 竖排是格子的 ::before，按 --d 上移到对应那一位（样式在 index.css 的 .rolling-digit）。
       伪元素不进 textContent，所以这个组件的文字和直接写 {{ text }} 完全一样。
       key 从右往左数：金额多出一位时，原有的每一位仍是同一个节点，才滚得起来。 -->
  <span class="rolling"><template v-for="(char, index) in chars" :key="chars.length - index"><span v-if="isDigit(char)" class="rolling-digit" :style="{ '--d': char, '--i': chars.length - 1 - index }"><span>{{ char }}</span></span><template v-else>{{ char }}</template></template></span>
</template>
<script setup>
import { computed } from 'vue'
const props = defineProps({ text: { type: [String, Number], default: '' } })
const chars = computed(() => [...String(props.text ?? '')])
const isDigit = (char) => char >= '0' && char <= '9'
</script>
