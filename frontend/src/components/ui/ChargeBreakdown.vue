<template>
  <section class="charge-breakdown">
    <h3 v-if="title" class="panel-title">{{ title }}</h3>
    <div v-for="(line,index) in lines" :key="line.key || index" class="charge-row">
      <span>{{ line.label || CHARGE_LABEL[line.code] || line.name || line.code || line.key }}</span>
      <AmountValue :value="line.value ?? line.amount" :tone="Number(line.value ?? line.amount) < 0 ? 'ok' : 'default'" />
    </div>
    <p v-if="!lines.length" class="text-muted">暂无费用明细</p>
  </section>
</template>
<script setup>
import AmountValue from './AmountValue.vue'
import { CHARGE_LABEL } from '../../utils/format'
defineProps({ lines: { type: Array, default: () => [] }, title: { type: String, default: '' } })
</script>

