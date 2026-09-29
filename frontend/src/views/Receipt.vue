<template>
  <div class="receipt-page">
    <div v-if="loading" class="state">加载中…</div>
    <div v-else-if="error" class="state">
      <div class="state-ico">⚠️</div>
      <p>{{ error }}</p>
    </div>
    <template v-else-if="data">
      <!-- 顶部品牌区 -->
      <div class="hero">
        <div class="hero-name">{{ data.company_name }}</div>
        <div class="hero-type">{{ data.is_payment_receipt ? '收款收据' : '账单凭证' }}</div>
      </div>

      <!-- 收据主体(适合长按存图) -->
      <div class="card">
        <div class="amount-hero">
          <div class="amount-label">{{ data.is_payment_receipt ? '本笔收款' : '已收金额' }}</div>
          <div class="amount-value num">¥{{ money(data.is_payment_receipt ? paidAmount() : data.bill.amount_received) }}</div>
          <div v-if="data.bill.remaining > 0" class="amount-rest num">待收 ¥{{ money(data.bill.remaining) }}</div>
          <span class="status-tag" :class="data.bill.status === '已收' ? 'ok' : 'warn'">{{ data.bill.status }}</span>
        </div>

        <div class="rows">
          <div class="row"><span class="k">房间</span><span class="v">{{ data.bill.courtyard_name }} · {{ data.bill.room_no }}</span></div>
          <div class="row"><span class="k">租客</span><span class="v">{{ data.bill.tenant_name || '—' }}</span></div>
          <div class="row"><span class="k">账期</span><span class="v num">{{ data.bill.period || '—' }}</span></div>
          <div class="row"><span class="k">费用项目</span><span class="v">{{ data.bill.type_label }}</span></div>
          <div class="row"><span class="k">应收</span><span class="v num">¥{{ money(data.bill.amount_due) }}</span></div>
          <div class="row"><span class="k">应缴日</span><span class="v num">{{ data.bill.due_date }}</span></div>
          <div class="row"><span class="k">账单号</span><span class="v num">{{ data.bill.bill_no }}</span></div>
        </div>

        <div v-if="data.payments.length" class="pay-list">
          <div class="pay-title">收款记录</div>
          <div v-for="(p, i) in data.payments" :key="i" class="pay-row">
            <span class="num pay-amount">¥{{ money(p.amount) }}</span>
            <span class="pay-meta">{{ p.method }} · {{ p.paid_at }}</span>
            <span class="num pay-no">{{ p.voucher_no }}</span>
          </div>
        </div>

        <div class="foot">
          <div>收据由 {{ data.company_name }} 系统自动生成</div>
          <div>生成时间 {{ data.generated_at }} · 可凭账单号向房东核实</div>
        </div>
      </div>
      <div class="hint">截图即可保存发给房东 / 租客</div>
    </template>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { getPublicReceipt } from '../api'

const route = useRoute()
const data = ref(null)
const loading = ref(true)
const error = ref('')

const money = (v) => (v == null ? '0.00' : Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }))
const paidAmount = () => {
  const pays = data.value?.payments || []
  return pays.length === 1 ? pays[0].amount : data.value.bill.amount_received
}

onMounted(async () => {
  try {
    data.value = await getPublicReceipt(route.params.code)
  } catch (e) {
    error.value = e?.response?.status === 404 || e?.message?.includes('404') ? '收据不存在或已失效' : '加载失败,请稍后重试'
  } finally {
    loading.value = false
    document.title = '电子收据'
  }
})
</script>

<style scoped>
/* 收据页刻意不跟随暗色模式：它是发给租客的凭据（在微信里打开、可能会打印），
   应该像纸一样恒为浅色。所以**颜色**不走主题令牌，而是用下面这套页面私有调色板，
   集中定义一次，换品牌色时只改 --rc-brand 一处即可。
   但**字号**仍然接主题的 --fs-* 四档：字体大小不是「纸张身份」的一部分，
   适老字号对看收据的老人同样有效。 */
.receipt-page {
  --rc-bg: #f6f9fc;
  --rc-card: #ffffff;
  --rc-ink: #0d253d;        /* 正文/标题墨蓝 */
  --rc-sub: #64748b;        /* 次要说明 */
  --rc-faint: #94a3b8;      /* 页脚 */
  --rc-line: #e3e8ee;       /* 虚线分隔 */
  --rc-row-line: #f6f8fb;   /* 明细行分隔 */
  --rc-brand: #4f46e5;      /* = --primary，换品牌只改这里 */
  --rc-brand-2: #6d28d9;    /* hero 渐变第二色 */
  --rc-on-brand: #ffffff;
  --rc-ok: #059669;
  --rc-warn: #b45309;
  --rc-danger: #dc2626;
  --rc-shadow: 0 10px 32px rgba(13, 37, 61, .10);
  --rc-ok-bg: rgba(16, 185, 129, .12);
  --rc-warn-bg: rgba(245, 158, 11, .14);
  /* 收据主金额随字号档一起放大，保持原有 44px 基准（大字档 30 + 14） */
  --rc-amount: calc(var(--fs-kpi) + 14px);

  min-height: 100dvh;
  background: var(--rc-bg);
  padding-bottom: var(--sp-4);
}
.state { text-align: center; padding: 120px 24px; color: var(--rc-sub); font-size: var(--fs-md); }
.state-ico { font-size: calc(var(--fs-kpi) + 10px); margin-bottom: 10px; }
.hero {
  background: linear-gradient(135deg, var(--rc-brand), var(--rc-brand-2));
  color: var(--rc-on-brand); text-align: center; padding: 34px 20px 58px;
}
.hero-name { font-size: var(--fs-md); opacity: .92; letter-spacing: 1px; }
.hero-type { font-size: var(--fs-2xs); opacity: .75; margin-top: 8px; letter-spacing: 4px; }
.card {
  width: min(420px, calc(100% - 32px)); margin: -38px auto 0;
  background: var(--rc-card); border-radius: 16px;
  box-shadow: var(--rc-shadow); padding: 22px 20px;
}
.amount-hero { text-align: center; padding-bottom: var(--sp-2); border-bottom: 1px dashed var(--rc-line); position: relative; }
.amount-label { font-size: var(--fs-2xs); color: var(--rc-sub); }
.amount-value { font-size: var(--rc-amount); font-weight: 300; letter-spacing: -1px; color: var(--rc-ink); margin-top: 4px; }
.amount-rest { margin-top: 2px; font-size: var(--fs-xs); color: var(--rc-danger); }
.status-tag { position: absolute; right: 0; top: 0; font-size: var(--fs-2xs); padding: 3px 10px; border-radius: 999px; }
.status-tag.ok { color: var(--rc-ok); background: var(--rc-ok-bg); }
.status-tag.warn { color: var(--rc-warn); background: var(--rc-warn-bg); }
.rows { padding: 8px 0 4px; }
.row { display: flex; justify-content: space-between; gap: var(--sp-2); padding: 8px 0; font-size: var(--fs-sm); border-bottom: 1px solid var(--rc-row-line); }
.row:last-child { border-bottom: none; }
.k { color: var(--rc-sub); flex-shrink: 0; }
.v { color: var(--rc-ink); text-align: right; word-break: break-all; }
.pay-list { border-top: 1px dashed var(--rc-line); padding-top: var(--sp-2); }
.pay-title { font-size: var(--fs-2xs); color: var(--rc-sub); margin-bottom: 6px; }
.pay-row { display: flex; align-items: baseline; gap: 10px; padding: 6px 0; font-size: var(--fs-xs); }
.pay-amount { font-weight: 600; color: var(--rc-ok); }
.pay-meta { color: var(--rc-sub); font-size: var(--fs-2xs); flex: 1; }
.pay-no { color: var(--rc-faint); font-size: var(--fs-2xs); }
.foot { border-top: 1px dashed var(--rc-line); margin-top: 8px; padding-top: var(--sp-2); text-align: center; color: var(--rc-faint); font-size: var(--fs-2xs); line-height: 1.8; }
.hint { text-align: center; color: var(--rc-faint); font-size: var(--fs-2xs); margin-top: 14px; }
</style>
