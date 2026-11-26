<template>
  <main class="receipt-page">
    <header class="receipt-toolbar">
      <!-- 租客拿到的是免登录链接：「返回账单」会把他带到登录页，只给在系统里预览的经办人 -->
      <div class="receipt-toolbar-left">
        <UButton v-if="staffPreview" color="neutral" variant="ghost" icon="i-lucide-chevron-left" to="/bills">返回账单</UButton>
      </div>
      <BrandLogo :name="companyName" />
      <UButton color="neutral" variant="outline" icon="i-lucide-printer" :disabled="loading || !!error" @click="printReceipt">打印收据</UButton>
    </header>
    <LoadState v-if="loading || error" :loading="loading" :error="error" :error-description="error?.userMessage" @retry="load">
      <!-- 打不开的收据：租客没有「上一页」可回，告诉他找谁 -->
      <template #error-action><span /></template>
    </LoadState>
    <article v-else-if="data" class="receipt-paper arrive">
      <!-- 抬头：机构在左、单据号在右。收据是凭证，抬头要像凭证而不是像网页标题 -->
      <div class="receipt-head">
        <div class="receipt-org">
          <div class="receipt-mark" aria-hidden="true">院</div>
          <div><b>{{ companyName }}</b><small>平房院落出租管理</small></div>
        </div>
        <div class="receipt-no">
          <span>{{ data.is_payment_receipt ? '流水凭证号' : '凭证编号' }}</span>
          <b class="num">{{ data.is_payment_receipt ? data.payments?.[0]?.voucher_no : data.bill.bill_no }}</b>
        </div>
      </div>

      <!-- 标题行：标题靠左，收讫章靠右压住行尾 —— 章是盖上去的，不该居中像按钮 -->
      <div class="receipt-title-row">
        <h1>{{ isRefund ? (data.is_payment_receipt ? '退款收据' : '退款账单凭证') : (data.is_payment_receipt ? '房屋租赁费收款收据' : '账单收款凭证') }}</h1>
        <span class="receipt-status" :class="{ 'receipt-pending': data.bill.remaining > 0 }">{{ stampText }}</span>
      </div>

      <dl class="receipt-details">
        <div><dt>承租人</dt><dd>{{ data.bill.tenant_name || '—' }}</dd></div>
        <div><dt>承租房屋</dt><dd>{{ [data.bill.courtyard_name, data.bill.room_no].filter(Boolean).join(' ') || '—' }}</dd></div>
        <div><dt>所属账期</dt><dd class="num">{{ data.bill.period || '—' }}</dd></div>
        <div><dt>费用项目</dt><dd>{{ data.bill.type_label }}</dd></div>
        <div><dt>应缴日期</dt><dd class="num">{{ data.bill.due_date || '—' }}</dd></div>
        <!-- 单笔收据写这笔钱真正收 / 退的那天；整单凭证写开具那天（不是收钱那天，补发时会差好几天） -->
        <div><dt>{{ dateLabel }}</dt><dd class="num">{{ dateValue }}</dd></div>
      </dl>

      <section class="receipt-block">
        <h2>费用明细</h2>
        <table class="receipt-fees">
          <thead><tr><th>项目</th><th>说明</th><th class="receipt-th-right">金额（元）</th></tr></thead>
          <tbody>
            <tr v-for="(line, index) in chargeRows" :key="line.key || index">
              <td><b>{{ line.label }}</b></td>
              <td class="receipt-fee-note">{{ line.note }}</td>
              <td class="receipt-td-right"><AmountValue :value="line.amount" /></td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 有押金才说押金：金额已在上面的明细里，这里只解释它是什么，不再写一遍数，更不印「押金 ¥0.00」 -->
      <section v-if="depositAmount > 0" class="receipt-block receipt-deposit" data-test="receipt-deposit">
        <h2>关于押金</h2>
        <p class="receipt-tip">上面的押金 {{ money(depositAmount) }} 是暂存在房东处的钱，不算房租。退租时扣掉没交清的费用后，剩下的退还给您。</p>
      </section>

      <section class="receipt-total">
        <div class="receipt-total-label">
          <span>{{ isRefund ? (data.is_payment_receipt ? '本次退款' : '已退金额') : (data.is_payment_receipt ? '本次实收' : '已收金额') }}</span>
          <small>大写：{{ amountToChinese(paidAmount()) }}</small>
        </div>
        <strong class="num">{{ money(paidAmount()) }}</strong>
      </section>
      <p class="receipt-balance num">{{ isRefundBill ? '已退合计' : '已收合计' }} {{ money(data.bill.amount_received) }} · <template v-if="data.bill.remaining >= 0">{{ isRefundBill ? '待退' : '剩余待收' }} {{ money(data.bill.remaining) }}</template><template v-else-if="isRefundBill">应退结余 {{ money(-data.bill.remaining) }}</template><template v-else>剩余待收 {{ money(0) }}（{{ overpaidNote(-data.bill.remaining) }}）</template></p>

      <section v-if="data.payments?.length" class="receipt-flow">
        <h2>{{ isRefund ? '退款流水' : '收款流水' }}</h2>
        <dl class="receipt-flow-list">
          <div v-for="payment in data.payments" :key="payment.voucher_no">
            <dt>{{ payment.direction === 'out' ? '退款方式' : '记账方式' }}</dt><dd>{{ payment.method }}</dd>
            <dt>{{ payment.direction === 'out' ? '退款时间' : '记账时间' }}</dt><dd class="num">{{ payment.paid_at }}</dd>
            <dt>流水号</dt><dd class="num">{{ payment.voucher_no }}</dd>
            <template v-if="payment.source_voucher_no"><dt>原收款流水</dt><dd class="num">{{ payment.source_voucher_no }}</dd></template>
            <dt>金额</dt><dd class="num">{{ payment.direction === 'out' || payment.amount < 0 ? '−' : '+' }}{{ money(Math.abs(payment.amount)) }}</dd>
          </div>
        </dl>
      </section>

      <footer class="receipt-sign">
        <!-- 签字：签发人姓名随快照冻结（signer_name）；旧收据没有这个字段，留空线手签 -->
        <div class="receipt-signature" :class="{ 'is-signed': data.signer_name }"><span>收款人签字</span><i><b v-if="data.signer_name" data-test="receipt-signer">{{ data.signer_name }}</b></i></div>
        <!-- 财务专用章：低透明度、旋转，像盖上去的；aria-hidden 因为它纯装饰，
             aria 不该读到一个空的假控件。颜色用 --rc-seal（主色墨绿），不用红色 ——
             红色在本系统是「异常/资金风险」语义，印章不该占用那个信号。 -->
        <div class="receipt-seal" aria-hidden="true"><span>{{ companyName }}</span><b>财务专用章</b></div>
      </footer>
      <footer class="receipt-foot">
        <p>本凭证不含联系电话与证件号，承租人姓名按凭证惯例保留。</p>
        <p>由 {{ companyName }} 生成<span v-if="data.generated_at"> · 签发时间：{{ data.generated_at }}</span> · 可凭{{ data.is_payment_receipt ? '流水号' : '凭证编号' }}向房东核实</p>
      </footer>
    </article>
  </main>
</template>
<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { getPublicReceipt } from '../api'
import { money, overpaidNote, amountToChinese } from '../utils/format'
import BrandLogo from '../components/ui/BrandLogo.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import LoadState from '../components/ui/LoadState.vue'

const route = useRoute()
const data = ref(null)
const loading = ref(true)
const error = ref(null)
// 本机登录过的经办人（在系统里点「预览效果」打开）才显示回到系统的入口
const staffPreview = (() => { try { return !!localStorage.getItem('token') } catch { return false } })()
const isRefundBill = computed(() => data.value?.bill.is_refund || data.value?.bill.direction === 'out')
const isPaymentRefund = computed(() => data.value?.is_payment_receipt && data.value?.payments?.[0]?.direction === 'out')
const isRefund = computed(() => isRefundBill.value || isPaymentRefund.value)
/** 收讫章：退款凭证写「退讫」。退款单上盖「已收讫」是把退钱说成收钱，凭证不能自相矛盾。 */
const stampText = computed(() => {
  const partial = !isPaymentRefund.value && Number(data.value?.bill.remaining || 0) > 0
  return isRefund.value ? (partial ? '部分退讫' : '已退讫') : (partial ? '部分收讫' : '已收讫')
})

// 金额一律走 utils/format.js：这里以前自带一份，且空值显示 '0.00'（看着像确实零元）
// 而全局是 '—'（无数据）。收据是要发给租客的凭证，两种说法不能混。
const singlePayment = computed(() => (data.value?.is_payment_receipt ? data.value?.payments?.[0] : null))
const dateLabel = computed(() => (singlePayment.value ? (isRefund.value ? '退款日期' : '收款日期') : '开具日期'))
const dateValue = computed(() => {
  const paidAt = singlePayment.value?.paid_at
  if (paidAt) return String(paidAt).slice(0, 10)
  return data.value?.today || data.value?.generated_at?.slice(0, 10) || '—'
})

const paidAmount = () => {
  const pays = data.value?.payments || []
  return data.value.is_payment_receipt && pays.length === 1 ? Math.abs(pays[0].amount) : data.value.bill.amount_received
}

/** 本期押金：押金与电费押金两个行项目相加。行项目是应收口径（部分收款时不等于实收），
 *  所以标签写「应收」；实收看上面的收款记录与收讫章。押金退还是退出去的钱，不算在内。 */
const DEPOSIT_CODES = ['deposit', 'electric_deposit']
const depositAmount = computed(() => (data.value?.bill.charge_lines || [])
  .filter((line) => DEPOSIT_CODES.includes(line.code))
  .reduce((sum, line) => sum + Number(line.amount || 0), 0))

/* 明细的「说明」列只写能核实的：账期与款项性质。
   原型那里写的是「2026-11-01 至 2026-11-30 · 31 天」「电 112 度」，
   而公开收据接口不下发租期起止与表读数（免登录的凭证不能带这些）——
   与其编一个天数让人核对不上，不如写确定的信息。 */
const FEE_NOTES = {
  rent: '账期租金',
  water: '按人计费',
  electric: '按表读数计费',
  gas: '按用气量计费',
  deposit: '签约押金',
  electric_deposit: '电费押金',
  deposit_refund: '退租结算退还',
  discount: '本期减免',
  compensation: '赔偿',
  surcharge: '调增',
}
const chargeRows = computed(() => {
  const bill = data.value?.bill
  const lines = bill?.charge_lines || []
  if (!lines.length) return bill ? [{ key: 'all', label: bill.type_label, note: bill.period ? bill.period + ' 账期' : '', amount: bill.amount_due }] : []
  return lines.map((line) => ({ ...line, key: line.code, note: FEE_NOTES[line.code] || (bill.period ? bill.period + ' 账期' : '') }))
})

let loadVersion = 0
const load = async () => {
  const version = ++loadVersion
  loading.value = true
  error.value = null
  try {
    const result = await getPublicReceipt(route.params.code)
    if (version === loadVersion) data.value = result
  } catch (e) {
    if (version !== loadVersion) return
    const status = e?.response?.status ?? e?.status
    // 404：链接作废了或抄错了，重试没用，告诉租客找谁；其余是网络问题，可以重试
    const message = status === 404
      ? '这张收据打不开：链接已经作废或不完整。请联系房东重新发一次链接。'
      : status === 403
        ? '你没有权限查看这张收据，请联系房东。'
        : '收据没有加载出来，请检查网络后重试'
    error.value = { status, userMessage: message }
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
/* 收据是凭证，不是网页。它有自己的纸面色板（--rc-*），但品牌色跟系统一致：
   租客拿走的那张纸和系统里是同一个机构，不该印着一个已经换掉的琥珀色。
   --rc-sub 从 3.5:1 提到 ~7:1：次要文字也要读得清，印出来才发现看不清就晚了。 */
.receipt-page { --rc-canvas: #f2efe7; --rc-bg: #f8f6f0; --rc-card: #fffdf9; --rc-ink: #24231f; --rc-sub: #5d5749; --rc-line: rgba(36, 35, 31, .1); --rc-brand: #2f7d4f; --rc-seal: #2f7d4f; --rc-success: var(--success-on-light); --primary: var(--rc-brand); --text-title: var(--rc-ink); --text-body: var(--rc-ink); --text-muted: var(--rc-sub); --card: var(--rc-card); --line: var(--rc-line); --ui-primary: var(--rc-brand);
  /* 纸面始终浅色：Nuxt UI 的 --ui-* 在 :root 已按暗色代入（自定义属性在声明处解析），改 --card 管不到它们，
     暗色下「打印收据」按钮仍是暗底浅字；品牌标识用的 --primary-light / --primary-soft 同理（D-19） */
  --rc-brand-light: rgba(47, 125, 79, .12); --rc-brand-soft: #cfe3d4; --rc-fill: #f8f6f0; --rc-border: rgba(36, 35, 31, .15);
  --rc-brand-deep: #266b2c; --rc-on-brand: #ffffff;
  --primary-light: var(--rc-brand-light); --primary-soft: var(--rc-brand-soft); --fill: var(--rc-fill); --border: var(--rc-border);
  --ui-bg: var(--rc-card); --ui-bg-muted: var(--rc-fill); --ui-bg-elevated: var(--rc-card); --ui-bg-accented: var(--rc-fill);
  --ui-text: var(--rc-ink); --ui-text-highlighted: var(--rc-ink); --ui-text-muted: var(--rc-sub); --ui-text-dimmed: var(--rc-sub);
  --ui-border: var(--rc-border); --ui-border-muted: var(--rc-line); --ui-border-accented: var(--rc-border);
  min-height: 100dvh; background: var(--rc-canvas); color: var(--rc-ink); padding-bottom: var(--sp-4); }
:global(html.dark .receipt-page) { --rc-canvas: #100e0c; }
.receipt-toolbar { background: var(--rc-card); display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); padding: var(--sp-15) var(--sp-4); border-bottom: 1px solid var(--rc-line); }
.receipt-toolbar-left { display: flex; align-items: center; gap: var(--sp-1); min-width: 0; }
/* 纸面说明：收据在暗色模式下依然是一张浅色纸。不说清的话，
   租客看到深色背景里的浅色纸会以为页面坏了。 */
.receipt-paper { position: relative; width: min(780px, calc(100% - var(--sp-4))); margin: var(--sp-4) auto var(--sp-0); background: var(--rc-card); border: 1px solid var(--rc-line); border-radius: var(--radius-paper); padding: var(--sp-5) var(--sp-4); box-shadow: var(--shadow-card); }
/* 抬头：机构在左、单据号在右。收据是凭证，抬头得像凭证而不像网页标题栏 */
.receipt-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--sp-3); }
.receipt-org { display: flex; align-items: center; gap: var(--sp-15); min-width: 0; }
.receipt-mark { display: grid; place-items: center; width: var(--sp-5); height: var(--sp-5); flex-shrink: 0; border-radius: var(--radius-sm); background: var(--rc-brand); color: var(--rc-on-brand); font-size: var(--fs-md); font-weight: 800; }
.receipt-org b { display: block; font-size: var(--fs-sm); color: var(--rc-ink); font-weight: 700; }
.receipt-org small { display: block; font-size: var(--fs-2xs); color: var(--rc-sub); }
.receipt-no { text-align: right; flex-shrink: 0; }
.receipt-no span { display: block; font-size: var(--fs-2xs); color: var(--rc-sub); }
.receipt-no b { display: block; font-size: var(--fs-sm); color: var(--rc-ink); }
/* 标题行：标题靠左，收讫章靠右 —— 章是盖上去的，不该居中像一枚按钮 */
.receipt-title-row { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); margin: var(--sp-3) var(--sp-0) var(--sp-15); padding-bottom: var(--sp-15); border-bottom: 2px solid var(--rc-ink); }
.receipt-title-row h1 { font-size: var(--fs-title); margin: var(--sp-0); color: var(--rc-ink); letter-spacing: .02em; }
/* 收讫章：财务凭证惯例是红色印章，但红色在本系统里是「异常 / 资金风险」的语义色，
   用主色墨绿做章——有章的样子，又不会和「这里出问题了」撞色。 */
/* 印章是旋转的，旋转后右侧会伸出原位（72px 圆章转 12° 多出约 7px）。
   打印时这点超出正好被纸边切掉，所以给它留出等量余量。
   （A4 宽 794px 下量到的就是：章右缘 795 / 801，视口 794。） */
.receipt-status { flex-shrink: 0; margin-right: var(--sp-05); padding: var(--sp-05) var(--sp-15); font-size: var(--fs-xs); font-weight: 700; letter-spacing: .08em; color: var(--rc-seal); border: 2px solid currentColor; border-radius: var(--radius-paper); transform: rotate(-4deg); opacity: .8; }
.receipt-status.receipt-pending { color: var(--rc-sub); border-width: 1px; opacity: .7; transform: none; }
.receipt-details { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: var(--sp-4); margin: var(--sp-0); }.receipt-details > div { display: grid; grid-template-columns: minmax(4.5rem, auto) minmax(0, 1fr); gap: var(--sp-1); align-items: baseline; padding: var(--sp-1) var(--sp-0); border-bottom: 1px dashed var(--rc-line); }.receipt-details dt { color: var(--rc-sub); }.receipt-details dd { min-width: 0; margin: var(--sp-0); overflow-wrap: anywhere; }
.receipt-block { margin-top: var(--sp-3); }
.receipt-block h2 { font-size: var(--fs-sm); margin-bottom: var(--sp-1); color: var(--rc-ink); }
/* 押金单列一块：混在费用明细里会被当成当期收入读，而它是负债（ADR-0005） */
.receipt-tip { margin-top: var(--sp-1); color: var(--rc-sub); font-size: var(--fs-2xs); }
.receipt-fees { width: 100%; border-collapse: collapse; font-size: var(--fs-sm); }.receipt-fees td, .receipt-fees th { padding: var(--sp-15) var(--sp-2); text-align: left; border-bottom: 1px solid var(--rc-line); }.receipt-fees thead { background: var(--rc-bg); }.receipt-fees b { font-weight: 600; }
.receipt-th-right, .receipt-td-right { text-align: right; }
.receipt-fee-note { color: var(--rc-sub); font-size: var(--fs-xs); }
.receipt-total { display: flex; align-items: baseline; justify-content: space-between; gap: var(--sp-3); margin-top: var(--sp-3); padding: var(--sp-2); background: var(--rc-bg); border: 1px solid var(--rc-line); border-radius: var(--radius-control); }
/* 大写与阿拉伯数字并排：凭证惯例两者都要有，只写数字便于录入、只写大写便于防改 */
.receipt-total-label span { display: block; font-weight: 600; }
.receipt-total-label small { display: block; margin-top: var(--sp-05); color: var(--rc-sub); font-size: var(--fs-2xs); }
.receipt-total strong { font-size: var(--fs-kpi); color: var(--rc-brand); line-height: 1.25; }
.receipt-balance { margin: var(--sp-1) var(--sp-0) var(--sp-3); color: var(--rc-sub); font-size: var(--fs-xs); }
/* 收款流水：定义列表而不是三列裸排 —— 方式/时间/流水号/金额各占一行，不同长度的值不必挤在一行 */
.receipt-flow { border-top: 1px dashed var(--rc-line); padding-top: var(--sp-2); }
.receipt-flow h2 { font-size: var(--fs-sm); margin-bottom: var(--sp-1); color: var(--rc-ink); }
.receipt-flow-list { display: grid; gap: var(--sp-05); margin: var(--sp-0); }
.receipt-flow-list > div { display: grid; grid-template-columns: minmax(4.5rem, auto) minmax(0, 1fr) minmax(4.5rem, auto) minmax(0, 1fr); gap: var(--sp-05) var(--sp-15); align-items: baseline; }
.receipt-flow-list dt { color: var(--rc-sub); font-size: var(--fs-xs); }
.receipt-flow-list dd { min-width: 0; margin: var(--sp-0); overflow-wrap: anywhere; font-size: var(--fs-xs); }
/* 签字区 + 财务专用章 */
.receipt-sign { display: flex; align-items: flex-end; justify-content: space-between; gap: var(--sp-4); margin-top: var(--sp-4); }
.receipt-signature { display: flex; flex-direction: column; gap: var(--sp-6); }
.receipt-signature span { font-size: var(--fs-2xs); color: var(--rc-sub); }
.receipt-signature i { display: block; width: 130px; min-height: 1.6em; border-bottom: 1px solid var(--rc-border); font-style: normal; }
.receipt-signature b { display: block; padding-inline: var(--sp-05); font-size: var(--fs-md); font-weight: 500; color: var(--rc-ink); letter-spacing: .08em; }
/* 有签发人姓名时不必给手签留那么高的空 */
.receipt-signature.is-signed { gap: var(--sp-2); }
.receipt-seal {
  width: 72px; height: 72px; flex-shrink: 0; display: grid; place-content: center; text-align: center;
  border: 2px solid currentColor; border-radius: 50%; color: var(--rc-seal);
  /* 转 12° 后右侧多伸出约 7px：留出余量，否则打印时被纸边切掉 */
  margin-right: var(--sp-1);
  transform: rotate(-12deg); opacity: .58;
}
.receipt-seal span { display: block; font-size: var(--fs-2xs); letter-spacing: .04em; }
.receipt-seal b { display: block; font-size: var(--fs-xs); font-weight: 700; margin-top: var(--sp-05); }

.receipt-foot { margin-top: var(--sp-3); padding-top: var(--sp-2); border-top: 1px dashed var(--rc-line); color: var(--rc-sub); font-size: var(--fs-2xs); }
@media (max-width: 600px) { .receipt-toolbar { padding: var(--sp-15) var(--sp-2); flex-wrap: wrap; }.receipt-toolbar .brand-lockup { font-size: var(--fs-sm); }.receipt-paper { width: calc(100% - var(--sp-3)); padding: var(--sp-3) var(--sp-2); }.receipt-head { flex-wrap: wrap; }.receipt-details { grid-template-columns: 1fr; column-gap: 0; margin-top: var(--sp-2); }.receipt-details > div { grid-template-columns: 90px 1fr; }.receipt-flow-list > div { grid-template-columns: minmax(4rem, auto) minmax(0, 1fr); }.receipt-total { flex-wrap: wrap; gap: var(--sp-1); } }
@media print { .receipt-page { min-height: 0; background: var(--rc-card); padding: var(--sp-0); }.receipt-toolbar { display: none; }.receipt-paper { width: 100%; border: 0; padding: var(--sp-0); margin: var(--sp-0); box-shadow: none; border-radius: 0; }.receipt-flow-list > div, .receipt-sign { break-inside: avoid; } }
</style>
