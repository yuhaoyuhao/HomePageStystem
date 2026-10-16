<template>
  <main class="receipt-page">
    <header class="receipt-toolbar"><BrandLogo :name="companyName" /><UButton color="neutral" variant="outline" icon="i-lucide-printer" :disabled="loading || !!error" @click="printReceipt">打印收据</UButton></header>
    <LoadState v-if="loading || error" :loading="loading" :error="error" :error-description="error" @retry="load" />
    <article v-else-if="data" class="receipt-paper">
      <div class="receipt-caption">电子凭证</div><h1>{{ isRefund ? (data.is_payment_receipt ? '退款收据' : '退款账单凭证') : '收款收据' }}</h1>
      <p class="receipt-number num">凭证编号 {{ data.is_payment_receipt ? data.payments?.[0]?.voucher_no : data.bill.bill_no }}</p>
      <span class="receipt-status" :class="{ 'receipt-pending': data.bill.remaining > 0 }">{{ data.bill.status }}</span>
      <dl class="receipt-details"><div><dt>开具日期</dt><dd>{{ data.today || data.generated_at?.slice(0,10) }}</dd></div><div><dt>租客</dt><dd>{{ data.bill.tenant_name || '—' }}</dd></div><div><dt>院落</dt><dd>{{ data.bill.courtyard_name || '—' }}</dd></div><div><dt>房间</dt><dd>{{ data.bill.room_no || '—' }}</dd></div><div><dt>账期</dt><dd>{{ data.bill.period || '—' }}</dd></div><div><dt>费用项目</dt><dd>{{ data.bill.type_label }}</dd></div><div v-if="data.payments?.length === 1"><dt>{{ isRefund ? '退款方式' : '收款方式' }}</dt><dd>{{ data.payments[0].method }}</dd></div></dl>
      <table class="receipt-fees"><thead><tr><th>费用项目</th><th>金额（元）</th></tr></thead><tbody><tr v-for="(line,index) in data.bill.charge_lines || []" :key="line.key || index"><td>{{ line.label }}</td><td><AmountValue :value="line.amount" /></td></tr><tr v-if="!data.bill.charge_lines?.length"><td>{{ data.bill.type_label }}</td><td><AmountValue :value="data.bill.amount_due" /></td></tr></tbody><tfoot><tr><th>合计</th><th><AmountValue :value="data.bill.amount_due" /></th></tr></tfoot></table>
      <section class="receipt-total"><span>{{ isRefund ? (data.is_payment_receipt ? '本次退款' : '已退金额') : (data.is_payment_receipt ? '本次收款' : '已收金额') }}</span><strong class="num">{{ money(paidAmount()) }}</strong></section>
      <p class="receipt-balance num">{{ isRefund ? '已退合计' : '已收合计' }} {{ money(data.bill.amount_received) }} · <template v-if="data.bill.remaining >= 0">{{ isRefund ? '待退' : '剩余待收' }} {{ money(data.bill.remaining) }}</template><template v-else-if="isRefund">应退结余 {{ money(-data.bill.remaining) }}</template><template v-else>剩余待收 {{ money(0) }}（{{ overpaidNote(-data.bill.remaining) }}）</template></p>
      <section v-if="data.payments?.length" class="receipt-payments"><h2>{{ isRefund ? '退款记录' : '收款记录' }}</h2><div v-for="payment in data.payments" :key="payment.voucher_no" class="receipt-payment"><span class="num">{{ money(payment.amount) }}</span><span>{{ payment.method }} · {{ payment.paid_at }}</span><span class="num">{{ payment.voucher_no }}</span></div></section>
      <footer class="receipt-sign">
        <div class="receipt-signature"><span>收款人签字</span><i /></div>
        <!-- 财务专用章：低透明度、旋转，像盖上去的；aria-hidden 因为它纯装饰，
             aria 不该读到一个空的假控件。颜色用 --rc-seal（琥珀），不用红色 ——
             红色在本系统是「异常/资金风险」语义，印章不该占用那个信号。 -->
        <div class="receipt-seal" aria-hidden="true"><span>{{ companyName }}</span><b>财务专用章</b></div>
      </footer>
      <footer class="receipt-foot"><p>本凭证不含联系电话与证件号，承租人姓名按凭证惯例保留。</p><p>由 {{ companyName }} 生成 · {{ data.generated_at }} · 可凭账单号向房东核实</p></footer>
    </article>
  </main>
</template>
<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { getPublicReceipt } from '../api'
import { money, overpaidNote } from '../utils/format'
import BrandLogo from '../components/ui/BrandLogo.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import LoadState from '../components/ui/LoadState.vue'

const route = useRoute()
const data = ref(null)
const loading = ref(true)
const error = ref('')
const isRefund = computed(() => data.value?.bill.is_refund || data.value?.bill.direction === 'out')

// 金额一律走 utils/format.js：这里以前自带一份，且空值显示 '0.00'（看着像确实零元）
// 而全局是 '—'（无数据）。收据是要发给租客的凭证，两种说法不能混。
const paidAmount = () => {
  const pays = data.value?.payments || []
  return pays.length === 1 ? pays[0].amount : data.value.bill.amount_received
}

let loadVersion = 0
const load = async () => {
  const version = ++loadVersion
  loading.value = true
  error.value = ''
  try {
    const result = await getPublicReceipt(route.params.code)
    if (version === loadVersion) data.value = result
  } catch (e) {
    if (version === loadVersion) error.value = e?.response?.status === 404 ? '收据不存在或已失效' : '加载失败，请稍后重试'
  } finally {
    if (version === loadVersion) {
      loading.value = false
      document.title = '电子收据'
    }
  }
}
watch(() => route.params.code, load, { immediate: true })
onBeforeUnmount(() => { ++loadVersion })
const companyName = computed(() => data.value?.company_name && data.value.company_name !== '平房租房管理系统' ? data.value.company_name : '院落经营台')
const printReceipt = () => window.print()
</script>
<style scoped>
.receipt-page { --rc-canvas: #f4f0e9; --rc-bg: #f8f4ee; --rc-card: #fffdf9; --rc-ink: #2a2419; --rc-sub: #7d7059; --rc-line: rgba(48, 32, 20, .1); --rc-brand: #b87c16; --rc-seal: #b87c16; --rc-success: var(--success-on-light); --primary: var(--rc-brand); --text-title: var(--rc-ink); --text-body: var(--rc-ink); --text-muted: var(--rc-sub); --card: var(--rc-card); --line: var(--rc-line); --ui-primary: var(--rc-brand);
  /* 纸面始终浅色：Nuxt UI 的 --ui-* 在 :root 已按暗色代入（自定义属性在声明处解析），改 --card 管不到它们，
     暗色下「打印收据」按钮仍是暗底浅字；品牌标识用的 --primary-light / --primary-soft 同理（D-19） */
  --rc-brand-light: rgba(192, 135, 28, .13); --rc-brand-soft: #e5c88c; --rc-fill: #f8f4ee; --rc-border: rgba(48, 32, 20, .15);
  --primary-light: var(--rc-brand-light); --primary-soft: var(--rc-brand-soft); --fill: var(--rc-fill); --border: var(--rc-border);
  --ui-bg: var(--rc-card); --ui-bg-muted: var(--rc-fill); --ui-bg-elevated: var(--rc-card); --ui-bg-accented: var(--rc-fill);
  --ui-text: var(--rc-ink); --ui-text-highlighted: var(--rc-ink); --ui-text-muted: var(--rc-sub); --ui-text-dimmed: var(--rc-sub);
  --ui-border: var(--rc-border); --ui-border-muted: var(--rc-line); --ui-border-accented: var(--rc-border);
  min-height: 100dvh; background: var(--rc-canvas); color: var(--rc-ink); padding-bottom: var(--sp-4); }
:global(html.dark .receipt-page) { --rc-canvas: #100e0c; }
.receipt-toolbar { background: var(--rc-card); display: flex; align-items: center; justify-content: space-between; padding: var(--sp-15) var(--sp-4); border-bottom: 1px solid var(--rc-line); }
.receipt-paper { position: relative; width: min(780px, calc(100% - var(--sp-4))); margin: var(--sp-4) auto var(--sp-0); background: var(--rc-card); border: 1px solid var(--rc-line); border-radius: var(--radius-paper); padding: var(--sp-5) var(--sp-4); box-shadow: var(--shadow-card); }
.receipt-caption, .receipt-number { text-align: center; color: var(--rc-sub); font-size: var(--fs-xs); }.receipt-caption { letter-spacing: .3em; }.receipt-paper h1 { text-align: center; font-size: calc(var(--fs-title) * 1.2); margin: var(--sp-1) var(--sp-0); }/* 收讫章：财务凭证惯例是红色印章，但红色在本系统里是「异常 / 资金风险」的语义色，
   用琥珀色做章——有章的样子，又不会和「这里出问题了」撞色。 */
.receipt-status { display: inline-block; text-align: center; margin-top: var(--sp-15); padding: var(--sp-05) var(--sp-15); font-size: var(--fs-xs); font-weight: 700; letter-spacing: .06em; color: var(--rc-seal); border: 1px solid currentColor; border-radius: var(--radius-paper); transform: rotate(-4deg); opacity: .78; }
.receipt-details { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: var(--sp-4); margin: var(--sp-3) var(--sp-0); }.receipt-details > div { display: grid; grid-template-columns: minmax(4.5rem, auto) minmax(0, 1fr); gap: var(--sp-1); align-items: baseline; padding: var(--sp-1) var(--sp-0); border-bottom: 1px dashed var(--rc-line); }.receipt-details dt { color: var(--rc-sub); }.receipt-details dd { min-width: 0; margin: var(--sp-0); overflow-wrap: anywhere; }
.receipt-fees { width: 100%; border-collapse: collapse; font-size: var(--fs-sm); }.receipt-fees td, .receipt-fees th { padding: var(--sp-15) var(--sp-2); text-align: left; border-bottom: 1px solid var(--rc-line); }.receipt-fees thead, .receipt-fees tfoot { background: var(--rc-bg); }.receipt-fees td:last-child, .receipt-fees th:last-child { text-align: right; }
.receipt-total { display: flex; align-items: baseline; justify-content: space-between; gap: var(--sp-3); margin-top: var(--sp-3); padding: var(--sp-15) var(--sp-2); background: var(--rc-bg); border: 1px solid var(--rc-line); border-radius: var(--radius-control); font-weight: 600; }.receipt-total strong { font-size: calc(var(--fs-kpi) * 1.1); color: var(--rc-brand); line-height: 1.25; }
.receipt-balance { margin: var(--sp-1) var(--sp-0) var(--sp-3); color: var(--rc-sub); font-size: var(--fs-xs); }.receipt-payments { border-top: 1px dashed var(--rc-line); padding-top: var(--sp-2); }.receipt-payments h2 { font-size: var(--fs-sm); margin-bottom: var(--sp-1); }
.receipt-status.receipt-pending { color: var(--rc-sub); opacity: .55; transform: none; }
.receipt-payment { display: grid; grid-template-columns: minmax(6rem, auto) minmax(0, 1fr) auto; align-items: baseline; gap: var(--sp-15); font-size: var(--fs-xs); padding: var(--sp-1) var(--sp-0); border-bottom: 1px solid var(--rc-line); }.receipt-payment:last-child { border-bottom: 0; }.receipt-payment > :first-child { font-weight: 600; }.receipt-payment > :last-child { text-align: right; }
/* 签字区 + 财务专用章 */
.receipt-sign { display: flex; align-items: flex-end; justify-content: space-between; gap: var(--sp-4); margin-top: var(--sp-4); }
.receipt-signature { display: flex; flex-direction: column; gap: var(--sp-6); }
.receipt-signature span { font-size: var(--fs-2xs); color: var(--rc-sub); }
.receipt-signature i { display: block; width: 130px; border-bottom: 1px solid var(--rc-border); }
.receipt-seal {
  width: 72px; height: 72px; flex-shrink: 0; display: grid; place-content: center; text-align: center;
  border: 2px solid currentColor; border-radius: 50%; color: var(--rc-seal);
  transform: rotate(-12deg); opacity: .42;
}
.receipt-seal span { display: block; font-size: var(--fs-2xs); letter-spacing: .04em; }
.receipt-seal b { display: block; font-size: var(--fs-xs); font-weight: 700; margin-top: var(--sp-05); }

.receipt-foot { margin-top: var(--sp-3); padding-top: var(--sp-2); border-top: 1px dashed var(--rc-line); color: var(--rc-sub); font-size: var(--fs-2xs); }
@media (max-width: 600px) { .receipt-toolbar { padding: var(--sp-15) var(--sp-2); }.receipt-toolbar .brand-lockup { font-size: var(--fs-sm); }.receipt-paper { width: calc(100% - var(--sp-3)); padding: var(--sp-3) var(--sp-2); }.receipt-details { grid-template-columns: 1fr; column-gap: 0; margin-top: var(--sp-2); }.receipt-details > div { grid-template-columns: 90px 1fr; }.receipt-total { flex-wrap: wrap; gap: var(--sp-1); }.receipt-total strong { font-size: var(--fs-kpi); }.receipt-payment { grid-template-columns: minmax(5.5rem, auto) 1fr; }.receipt-payment > :last-child { grid-column: 1 / -1; text-align: left; color: var(--rc-sub); } }
@media print { .receipt-page { min-height: 0; background: var(--rc-card); padding: var(--sp-0); }.receipt-toolbar { display: none; }.receipt-paper { width: 100%; border: 0; padding: var(--sp-0); margin: var(--sp-0); box-shadow: none; border-radius: 0; }.receipt-payment { break-inside: avoid; } }
</style>
