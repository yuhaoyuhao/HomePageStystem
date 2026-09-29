<template>
  <span class="money num" :class="[`tone-${tone}`, { strong }]">{{ text }}</span>
</template>

<script setup>
/**
 * 金额 —— 语义收口件。
 *
 * 收口的原因：DESIGN.md §3 要求所有金额等宽（tabular-nums）、
 * §7 要求表格金额右对齐。散着写就是靠每个页面自觉加 `.num`，
 * 漏一处不会报错、只会让数字对不齐。放进组件后这件事无法漏。
 *
 * 口径来自 `utils/format.js`（空值统一显示 '—'，万位缩写走 moneyShort），
 * 组件本身不含任何金额换算逻辑。
 *
 * 用法：<Money :value="row.amount_due" strong /> / <Money :value="x" tone="bad" short />
 */
import { computed } from 'vue'
import { money, moneyShort } from '../utils/format'

const props = defineProps({
  /** 金额数值；null / undefined / '' 统一渲染为 '—' */
  value: { type: [Number, String], default: null },
  /** default | ok | bad | muted —— 语义色，只允许这四个 */
  tone: {
    type: String,
    default: 'default',
    validator: (v) => ['default', 'ok', 'bad', 'muted'].includes(v),
  },
  /** 万位缩写（¥1.2万），KPI / 卡片头用，表格明细不用 */
  short: { type: Boolean, default: false },
  /** 加粗：表格里的关键金额（应收/已收） */
  strong: { type: Boolean, default: false },
  /** 小数位，仅在非 short 时生效 */
  digits: { type: Number, default: 2 },
})

const text = computed(() =>
  props.short ? moneyShort(props.value) : money(props.value, props.digits)
)
</script>

<style scoped>
/* tone 只改变语义色，默认色交给继承的 --text-body，
   避免在组件里硬编码任何十六进制。
   strong 只加字重、不设颜色——否则与 tone 同时用时颜色会被这里吃掉
   （.strong 写在 .tone-* 后面，同优先级下会覆盖 tone 的红/绿）。 */
.tone-ok { color: var(--success); }
.tone-bad { color: var(--danger); }
.tone-muted { color: var(--text-muted); }
.strong { font-weight: 600; }
</style>
