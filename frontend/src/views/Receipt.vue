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
   应该像纸一样恒为浅色。因此这里用固定色值而不是主题令牌，配色自洽、对比度达标。 */
.receipt-page { min-height: 100dvh; background: #F6F9FC; padding-bottom: 32px; }
.state { text-align: center; padding: 120px 24px; color: #64748B; font-size: 16px; }
.state-ico { font-size: 40px; margin-bottom: 10px; }
.hero { background: linear-gradient(135deg, #4F46E5, #6D28D9); color: #fff; text-align: center; padding: 34px 20px 58px; }
.hero-name { font-size: 17px; opacity: .92; letter-spacing: 1px; }
.hero-type { font-size: 13px; opacity: .75; margin-top: 8px; letter-spacing: 4px; }
.card { width: min(420px, calc(100% - 32px)); margin: -38px auto 0; background: #fff; border-radius: 16px; box-shadow: 0 10px 32px rgba(13, 37, 61, .10); padding: 22px 20px; }
.amount-hero { text-align: center; padding-bottom: 16px; border-bottom: 1px dashed #E3E8EE; position: relative; }
.amount-label { font-size: 13px; color: #64748B; }
.amount-value { font-size: 44px; font-weight: 300; letter-spacing: -1px; color: #0D253D; margin-top: 4px; font-variant-numeric: tabular-nums; }
.amount-rest { margin-top: 2px; font-size: 13.5px; color: #DC2626; }
.status-tag { position: absolute; right: 0; top: 0; font-size: 12.5px; padding: 3px 10px; border-radius: 999px; }
.status-tag.ok { color: #059669; background: rgba(16, 185, 129, .12); }
.status-tag.warn { color: #B45309; background: rgba(245, 158, 11, .14); }
.rows { padding: 8px 0 4px; }
.row { display: flex; justify-content: space-between; gap: 12px; padding: 8px 0; font-size: 15px; border-bottom: 1px solid #F6F8FB; }
.row:last-child { border-bottom: none; }
.k { color: #64748B; flex-shrink: 0; }
.v { color: #0D253D; text-align: right; word-break: break-all; }
.pay-list { border-top: 1px dashed #E3E8EE; padding-top: 12px; }
.pay-title { font-size: 13px; color: #64748B; margin-bottom: 6px; }
.pay-row { display: flex; align-items: baseline; gap: 10px; padding: 6px 0; font-size: 14px; }
.pay-amount { font-weight: 600; color: #059669; }
.pay-meta { color: #64748B; font-size: 12.5px; flex: 1; }
.pay-no { color: #94A3B8; font-size: 12px; }
.foot { border-top: 1px dashed #E3E8EE; margin-top: 8px; padding-top: 12px; text-align: center; color: #94A3B8; font-size: 12px; line-height: 1.8; }
.hint { text-align: center; color: #94A3B8; font-size: 12.5px; margin-top: 14px; }
</style>
