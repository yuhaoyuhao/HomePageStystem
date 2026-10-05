<template>
  <section v-if="manualBills.length" class="offset-block manual" role="alert" data-test="manual-offset-bills">
    <h3><span class="alert-icon" aria-hidden="true">!</span>{{ settled ? '以下手工账单已从押金中扣除' : '以下手工账单将从押金中扣除' }}</h3>
    <p v-if="settled">这些是退租前手工开的单（赔偿、其他、报修收费等），已从押金里抵扣，合计 <b class="num">{{ money(manualTotal) }}</b>。</p>
    <p v-else>这些是退租前手工开的单（赔偿、其他、报修收费等），确认退租后会从押金里抵扣，合计 <b class="num">{{ money(manualTotal) }}</b>。如有误，请先取消退租，到账单页作废或改额后再办理。</p>
    <ul>
      <li v-for="(bill, i) in manualBills" :key="rowKey(bill, i)">
        <span class="num bill-no">{{ bill.bill_no || '—' }}</span>
        <span>{{ bill.type_label || BILL_TYPE[bill.type] || bill.type || '—' }}</span>
        <span class="num">{{ bill.period || '—' }}</span>
        <b class="num">{{ money(bill.amount) }}</b>
      </li>
    </ul>
  </section>
  <section v-if="offsetBills.length" class="offset-block" data-test="offset-bills">
    <h3>押金抵扣明细（{{ offsetBills.length }} 笔，合计 <span class="num">{{ money(offsetTotal) }}</span>）</h3>
    <ul>
      <li v-for="(bill, i) in offsetBills" :key="rowKey(bill, i)" :class="{ manual: isManual(bill) }">
        <span class="num bill-no">{{ bill.bill_no || (bill.new ? '本次新开' : '—') }}</span>
        <span>{{ bill.type_label || BILL_TYPE[bill.type] || bill.type || '—' }}<small v-if="isManual(bill)" class="manual-tag">手工单</small></span>
        <span class="num">{{ bill.period || '—' }}</span>
        <b class="num">{{ money(bill.amount) }}</b>
      </li>
    </ul>
  </section>
</template>

<script setup>
import { computed } from 'vue'
import { BILL_TYPE, money } from '../utils/format'

// 退租预览 / 结果里的押金抵扣账单（后端 offset_bills / manual_offset_bills，D3）
const props = defineProps({
  offsetBills: { type: Array, default: () => [] },
  manualBills: { type: Array, default: () => [] },
  // true = 结算结果（已扣除），false = 预览（确认后扣除）
  settled: Boolean,
})
const centsTotal = (bills) => bills.reduce((cents, bill) => cents + Math.round(Number(bill?.amount || 0) * 100), 0) / 100
const offsetTotal = computed(() => centsTotal(props.offsetBills))
const manualTotal = computed(() => centsTotal(props.manualBills))
// 预览里本次结算新开的单（如赔偿参数开的单）回滚后不存在：bill_id 为 null、可能也没有单号。
// 行 key 退到下标；「是否手工单」只按真实 bill_id 匹配——手工单一定是退租前就存在的单，
// 用 null/空单号去匹配会把新开的单误标成手工单。
const rowKey = (bill, index) => bill.bill_id ?? bill.bill_no ?? `new-${index}`
const manualIds = computed(() => new Set(props.manualBills.map((bill) => bill.bill_id).filter((id) => id != null)))
const isManual = (bill) => bill.bill_id != null && manualIds.value.has(bill.bill_id)
</script>

<style scoped>
.offset-block { display: flex; flex-direction: column; gap: var(--sp-05); padding: var(--sp-15); border: 1px solid var(--line); border-radius: var(--radius-control); background: var(--card); text-align: left; }
.offset-block h3 { display: flex; align-items: center; gap: var(--sp-1); margin: 0; color: var(--text-title); font-size: var(--fs-sm); }
.offset-block p { margin: 0; font-size: var(--fs-xs); line-height: 1.6; }
.offset-block ul { display: flex; flex-direction: column; margin: 0; padding: 0; list-style: none; }
.offset-block li { display: grid; grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr) auto auto; align-items: center; gap: var(--sp-1); padding: var(--sp-05) 0; border-top: 1px solid var(--line-soft); font-size: var(--fs-xs); }
.offset-block li b { color: var(--text-title); text-align: right; }
.bill-no { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.offset-block.manual { border-color: var(--danger-border); background: var(--danger-soft); color: var(--danger); }
.offset-block.manual h3, .offset-block.manual li b { color: var(--danger); }
.offset-block.manual li { border-top-color: var(--danger-border); }
.alert-icon { display: grid; place-items: center; flex: 0 0 var(--sp-2); width: var(--sp-2); height: var(--sp-2); border: 1px solid currentColor; border-radius: 50%; font-weight: 700; }
li.manual { color: var(--danger); }
.manual-tag { margin-left: var(--sp-05); padding: 0 var(--sp-05); border: 1px solid var(--danger-border); border-radius: 999px; color: var(--danger); font-size: var(--fs-2xs); }

@media (max-width: 600px) {
  .offset-block li { grid-template-columns: minmax(0, 1fr) auto; }
}
</style>
