<template>
  <span class="animated-value num" :class="['tone-' + tone, { strong }]">{{ text }}</span>
</template>

<script setup>
import { computed } from 'vue'
import { useCountUp } from '../../composables/useCountUp'
import { money, percentText, rateText } from '../../utils/format'

/**
 * 会平滑过渡的数值。
 *
 * 只用于「状态变化」（刷新后金额变了、账期切了），不用于「内容出现」：
 * 列表项入场时逐个滚动会让眼睛不知道该看哪儿。
 *
 * 格式规则不在这里定义——money / rateText / percentText 归 utils/format.js 所有，
 * 这里只负责把动画过程中的裸数字交给它们格式化，保证动画前后格式完全一致
 * （固定两位小数、缺失显示「—」、比率向下截断）。
 */
const props = defineProps({
  value: { type: [Number, String], default: null },
  /** money（金额）/ rate（比率）/ percent（百分比） */
  format: { type: String, default: 'money' },
  tone: { type: String, default: 'default' },
  strong: Boolean,
  /** 过渡时长（秒），不传用 utils/motion.js 的默认值 */
  duration: { type: Number, default: undefined },
})

const FORMATS = { money, rate: rateText, percent: percentText }

const formatter = computed(() => FORMATS[props.format] || money)
const { current } = useCountUp(() => props.value, { duration: props.duration })
const text = computed(() => formatter.value(current.value))
</script>
