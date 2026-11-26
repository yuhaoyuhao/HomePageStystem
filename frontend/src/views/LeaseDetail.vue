<template>
  <section class="lease-detail page-stack" :style="{ '--lease-context-height': `${contextHeight}px` }">
    <LoadState v-if="error || (loading && !lease.id)" :error="error" :loading="loading && !lease.id" shape="stats" error-description="合同详情加载失败，请检查网络后重试" empty-description="暂无合同详情" @retry="load" />
    <template v-else-if="lease.id">
        <PageHeader ref="contextHeader" class="lease-context-bar" role="region" aria-label="合同对象摘要与操作" :title="`${lease.courtyard_name || '—'} · ${lease.room_no || '—'}`">
          <template #description>
            <div class="header-meta">
              <span>{{ lease.tenant_name || '—' }}</span>
              <StatusBadge :map="LEASE_STATUS" :status="lease.status" :label="lease.end_reason_label || undefined" />
            </div>
          </template>
          <template #actions>
            <UButton class="lease-context-back" color="neutral" variant="ghost" icon="i-lucide-arrow-left" aria-label="返回合同列表" title="返回合同列表" @click="router.push('/leases')"><span class="lease-back-label">返回合同列表</span></UButton>
            <UButton v-if="canRenew" color="primary" variant="solid" @click="renewVisible = true">续约</UButton>
            <UButton v-if="canCheckout && !compactContext" color="neutral" variant="outline" @click="checkoutVisible = true">退租结算</UButton>
            <UButton v-if="canCancel && !compactContext" color="error" variant="outline" :loading="cancelling" @click="cancelPending">取消合同</UButton>
            <UDropdownMenu :items="contextMenuItems" :content="{ align: 'end', collisionPadding: 8 }">
              <UButton color="neutral" variant="outline" icon="i-lucide-ellipsis" aria-label="合同更多操作" />
            </UDropdownMenu>
          </template>
        </PageHeader>

        <div class="summary-strip panel-card">
          <div class="summary-item summary-term">
            <span class="summary-label">租期</span>
            <strong class="num">{{ lease.start_date }} 至 {{ lease.end_date }}</strong>
            <!-- 租期进度：光给两个日期看不出还剩多久，房东最常问的就是这个 -->
            <div v-if="termProgress.totalDays > 0" class="term">
              <div class="term-track">
                <i :style="{ width: termProgress.pct + '%' }" :class="{ expired: termProgress.daysLeft <= 0 }" />
                <em v-if="termProgress.daysLeft > 0" class="term-now" :style="{ left: termProgress.pct + '%' }" />
              </div>
              <div class="term-ends">
                <span v-if="termProgress.daysLeft > 0">已过 {{ termProgress.monthsPassed }} 个月</span>
                <span v-else class="tone-danger">已到期 {{ -termProgress.daysLeft }} 天</span>
                <span>剩余 {{ Math.max(0, termProgress.daysLeft) }} 天</span>
              </div>
            </div>
            <small v-if="lease.status === 'expired'" class="tone-danger">到期待退租，仍占用房间</small>
          </div>
          <div class="summary-item">
            <span class="summary-label">月租金</span>
            <AmountValue :value="lease.rent_price" strong />
          </div>
          <div class="summary-item">
            <span class="summary-label">实收押金合计</span>
            <AmountValue :value="depositTotalPaid" strong tone="ok" />
            <small class="text-muted">房屋 {{ money(houseDepositPaid) }} + 电费 {{ money(electricDepositPaid) }}，退租时退</small>
          </div>
          <div class="summary-item">
            <span class="summary-label">交租日</span>
            <strong>{{ payDayText }}</strong>
          </div>
        </div>

        <!-- 续约前后两份合同互相指一下：续过的老合同不会被当成没续上，新合同也找得到从哪来 -->
        <div v-if="lease.successor || lease.predecessor" class="state-alert info-alert" data-test="succession">
          <span v-if="lease.successor">已续约：新合同 <strong class="num">{{ lease.successor.lease_no }}</strong>，{{ lease.successor.start_date }} 起</span>
          <UButton v-if="lease.successor" color="neutral" variant="outline" size="sm" @click="router.push(`/leases/${lease.successor.id}`)">打开新合同</UButton>
          <span v-if="lease.predecessor">接续自 <strong class="num">{{ lease.predecessor.lease_no }}</strong>（到 {{ lease.predecessor.end_date }}）</span>
          <UButton v-if="lease.predecessor" color="neutral" variant="ghost" size="sm" @click="router.push(`/leases/${lease.predecessor.id}`)">打开原合同</UButton>
        </div>

        <div v-if="lease.status === 'expired' && !lease.successor" class="state-alert danger-alert" role="alert">
          合同已于 {{ lease.end_date }} 到期，人还住着、房间还算占用。要走就办退租结算，要住就续约。
        </div>
        <!-- 只有逾期才是「催缴」；还没到交租日的是待收，不标红（逾期口径由后端 overdue_amount 给）。
             U-33：unpaid_amount 含未收押金，横幅把房租水电和押金分开写 -->
        <div v-if="overdueAmount > 0" class="state-alert danger-alert unpaid-alert" role="alert" data-test="unpaid-banner">
          <span>已逾期 <AmountValue :value="overdueAmount" tone="bad" strong /> 没收</span>
          <span v-if="pendingTotal > overdueAmount" class="text-muted">（一共待收 {{ money(pendingTotal) }}）</span>
          <UButton v-if="firstUnpaid" color="primary" size="sm" data-test="collect-now" @click="openPayment(firstUnpaid)">去收款</UButton>
        </div>
        <div v-else-if="currentDue > 0 || depositUnpaid > 0" class="state-alert info-alert unpaid-alert" data-test="unpaid-banner">
          <span v-if="currentDue > 0">待收房租水电 <AmountValue :value="currentDue" strong /></span>
          <span v-if="depositUnpaid > 0">待收押金 <AmountValue :value="depositUnpaid" strong /></span>
          <span class="text-muted">还没逾期</span>
          <UButton v-if="firstUnpaid" color="primary" variant="outline" size="sm" data-test="collect-now" @click="openPayment(firstUnpaid)">去收款</UButton>
        </div>

        <SectionTabs :model-value="activeTab" :items="SECTION_ITEMS" label="合同详情分区" class="detail-tabs" @update:model-value="selectTab" />

        <div class="detail-grid">
          <section class="detail-main">
            <section v-show="activeTab === 'terms'" id="lease-section-terms" class="panel-card detail-panel arrive">
              <div class="panel-header">
                <div>
                  <h2>租赁条款</h2>
                  <p>合同约定与费用规则</p>
                </div>
                <UButton v-if="canRenew" color="neutral" variant="ghost" icon="i-lucide-repeat-2" @click="renewVisible = true">续约条款</UButton>
              </div>
              <div class="detail-list two-col-list">
                <div class="detail-row"><span>合同编号</span><strong class="num">{{ lease.lease_no }}</strong></div>
                <div class="detail-row"><span>房屋位置</span><strong>{{ lease.courtyard_name }} · {{ lease.room_no }}</strong></div>
                <div class="detail-row"><span>租赁期限</span><strong class="num">{{ lease.start_date }} 至 {{ lease.end_date }}</strong></div>
                <div class="detail-row"><span>租金标准</span><strong class="num">{{ money(lease.rent_price) }} / 月</strong></div>
                <div class="detail-row"><span>交租日</span><strong>{{ payDayText }}</strong></div>
                <div class="detail-row"><span>水费</span><strong>按大人、小孩数每月计，单价见系统设置</strong></div>
                <div class="detail-row occupants-row">
                  <span>入住人数</span>
                  <strong class="occupants-value">
                    <span class="num">{{ headcountText(lease.adults, lease.children) }}</span>
                    <UButton v-if="canEditOccupants" color="neutral" variant="ghost" size="sm" icon="i-lucide-pencil" aria-label="修改入住人数" @click="openOccupants">修改</UButton>
                  </strong>
                </div>
                <div class="detail-row"><span>电费押金</span><strong class="num">{{ electricDepositText }}</strong></div>
                <div class="detail-row"><span>电费单价</span><strong class="num">{{ money(lease.electric_price ?? lease.room?.electric_price) }} / 度</strong></div>
                <div class="detail-row"><span>其他约定</span><strong>{{ lease.remark || '无' }}</strong></div>
              </div>
            </section>

            <section v-show="activeTab === 'terms'" class="panel-card detail-panel arrive fee-panel">
              <div class="panel-header">
                <div>
                  <h2>费用与押金</h2>
                  <p>房租水电和押金分开记账：押金退租时要退，不算收入</p>
                </div>
              </div>
              <div class="finance-cards">
                <div class="finance-card due-card">
                  <div>
                    <span class="summary-label">待收房租水电</span>
                    <AmountValue class="money" :value="currentDue" :tone="overdueAmount > 0 ? 'bad' : 'default'" strong />
                    <small class="text-muted">押金不在这里，单独列在右边</small>
                  </div>
                  <UButton color="neutral" variant="outline" @click="selectTab('bills')">查看账单</UButton>
                </div>
                <div class="finance-card deposit-card">
                  <div>
                    <span class="summary-label">实收押金合计</span>
                    <AmountValue class="money" :value="depositTotalPaid" tone="ok" strong />
                    <small class="text-muted">退租时按实际收到的押金结算</small>
                  </div>
                </div>
              </div>
              <dl class="deposit-breakdown">
                <div class="deposit-line"><dt>房屋押金</dt><dd><span class="text-muted">约定 {{ money(lease.deposit) }}</span><span>实收 <AmountValue :value="houseDepositPaid" tone="ok" /></span></dd></div>
                <div class="deposit-line"><dt>电费押金</dt><dd><span class="text-muted">约定 {{ electricDepositText }}</span><span>实收 <AmountValue :value="electricDepositPaid" tone="ok" /></span></dd></div>
              </dl>
              <p class="deposit-explain text-muted">电费押金退租时与房屋押金一起结算退还，平时电费照常按表收。</p>
            </section>

            <section v-show="activeTab === 'bills'" id="lease-section-bills" class="panel-card detail-panel arrive">
              <div class="panel-header">
                <div>
                  <h2>账单与收付</h2>
                  <p>租金、水电、杂费和押金单据</p>
                </div>
                <UButton color="primary" variant="solid" icon="i-lucide-plus" :disabled="manualSaving" @click="manualVisible = true">添加杂费</UButton>
              </div>
              <div class="desktop-only">
              <DataTable :rows="lease.bills || []" :columns="billColumns" :loading="loading" sticky-offset="calc(var(--lease-context-height, 0px) + max(var(--sp-1), env(safe-area-inset-top)) + var(--sp-1))" empty-label="暂无账单记录">
                <template #bill_no="{ row }"><span class="num bill-no">{{ row.bill_no }}</span></template>
                <template #type="{ row }">
                  <span class="bill-type" :class="{ refund: row.is_refund }">{{ row.type_label || billTypeLabelOf(row) }}</span>
                </template>
                <template #utility="{ row }">
                  <div class="utility-cell">
                    <span v-if="row.detail?.water" class="num">水 {{ money(row.detail.water) }}</span>
                    <span v-if="row.detail?.electric" class="num">电 {{ money(row.detail.electric) }}</span>
                    <span v-if="!row.detail?.water && !row.detail?.electric" class="text-muted">—</span>
                  </div>
                </template>
                <template #amount_due="{ row }"><AmountValue :value="row.amount_due" strong /></template>
                <template #amount_received="{ row }">
                  <div class="received-cell">
                    <AmountValue :value="row.amount_received" tone="ok" />
                    <small v-if="billOverpaid(row) > 0" class="overpaid-note" data-test="overpaid-note">{{ overpaidNote(billOverpaid(row)) }}</small>
                  </div>
                </template>
                <template #status="{ row }"><StatusBadge :map="BILL_STATUS" :status="row.effective_status || row.status" :label="row.effective_status_label || row.status_label" :strong="(row.effective_status || row.status) === 'overdue'" /></template>
                <template #actions="{ row }">
                  <div class="row-actions" @click.stop>
                    <UButton v-if="row.is_refund && isAdmin && !['paid', 'voided'].includes(row.status)" color="primary" variant="solid" size="sm" @click="openRefund(row)">登记退款</UButton>
                    <UButton v-else-if="!row.is_refund && !['paid', 'voided'].includes(row.status)" color="primary" variant="solid" size="sm" @click="openPayment(row)">收款</UButton>
                  </div>
                </template>
              </DataTable>
              </div>
              <!-- 手机卡片（C-25）：账期、类型、状态、应收已收与收款按钮，不用横滑 9 列 -->
              <div class="mobile-only stack-cards">
                <p v-if="!(lease.bills || []).length" class="text-muted">暂无账单记录</p>
                <article v-for="row in lease.bills || []" :key="row.id" class="stack-card bill-card">
                  <div class="flex-between">
                    <span><span class="num">{{ row.period || '—' }}</span> · <span class="bill-type" :class="{ refund: row.is_refund }">{{ row.type_label || billTypeLabelOf(row) }}</span></span>
                    <StatusBadge :map="BILL_STATUS" :status="row.effective_status || row.status" :label="row.effective_status_label || row.status_label" :strong="(row.effective_status || row.status) === 'overdue'" />
                  </div>
                  <div class="flex-between">
                    <span class="text-muted">{{ row.is_refund ? '应退' : '应收' }} <AmountValue :value="row.amount_due" strong /></span>
                    <span class="text-muted">{{ row.is_refund ? '已退' : '已收' }} <AmountValue :value="row.amount_received" tone="ok" /></span>
                  </div>
                  <small v-if="billOverpaid(row) > 0" class="overpaid-note">{{ overpaidNote(billOverpaid(row)) }}</small>
                  <div class="flex-between">
                    <span class="num text-muted">{{ row.bill_no }}</span>
                    <UButton v-if="row.is_refund && isAdmin && !['paid', 'voided'].includes(row.status)" color="primary" variant="solid" size="sm" @click="openRefund(row)">登记退款</UButton>
                    <UButton v-else-if="!row.is_refund && !['paid', 'voided'].includes(row.status)" color="primary" variant="solid" size="sm" @click="openPayment(row)">收款</UButton>
                  </div>
                </article>
              </div>
            </section>

            <section v-show="activeTab === 'files'" id="lease-section-files" class="panel-card detail-panel arrive">
              <div class="panel-header">
                <div>
                  <h2>合同附件</h2>
                  <p>扫描件含身份证，每次查看都会记入操作日志</p>
                </div>
              </div>
              <div v-if="lease.contract_files?.length" class="file-list">
                <button
                  v-for="(url, index) in lease.contract_files"
                  :key="url + '-' + index"
                  type="button"
                  class="file-item"
                  :disabled="openingFile === url"
                  @click="openFile(url)"
                >
                  <span class="file-type">{{ url.split('.').pop()?.toUpperCase() || 'FILE' }}</span>
                  <span class="file-name">租赁合同扫描件 {{ index + 1 }}</span>
                  <span class="text-muted">{{ url.split('.').pop()?.toUpperCase() }}</span>
                  <span class="file-action">{{ openingFile === url ? '打开中' : '查看' }}</span>
                </button>
              </div>
              <div v-else class="empty-inline">暂无合同附件</div>
            </section>
          </section>

          <aside class="detail-side">
            <section v-if="lease.tenant" class="panel-card detail-panel arrive">
              <div class="panel-header">
                <div>
                  <h2>租客档案</h2>
                  <p>基础联系信息与脱敏证件</p>
                </div>
                <UButton color="neutral" variant="outline" @click="router.push({ path: '/tenants', query: { tenant_id: lease.tenant.id } })">打开档案</UButton>
              </div>
              <div class="profile-list">
                <div class="profile-row"><span>姓名</span><strong>{{ lease.tenant.name || '—' }}</strong></div>
                <div class="profile-row"><span>联系电话</span><strong class="num">{{ lease.tenant.phone || '—' }}</strong></div>
                <div class="profile-row"><span>身份证号</span><strong class="num">{{ lease.tenant.id_card_masked || '—' }}</strong></div>
                <div class="profile-row"><span>紧急联系</span><strong>{{ lease.tenant.emergency_contact || '—' }}</strong></div>
                <div class="profile-row"><span>职业</span><strong>{{ lease.tenant.occupation || '—' }}</strong></div>
                <div class="profile-row"><span>黑名单</span><strong :class="lease.tenant.is_blacklist ? 'tone-danger' : 'tone-ok'">{{ lease.tenant.is_blacklist ? '是' : '否' }}</strong></div>
              </div>
            </section>

            <section class="panel-card detail-panel arrive activity-panel">
              <div class="panel-header">
                <div>
                  <h2>合同动态</h2>
                  <p>关键业务记录</p>
                </div>
                <UButton color="neutral" variant="ghost" @click="selectTab('bills')">全部记录</UButton>
              </div>
              <ol class="timeline">
                <li>
                  <span class="timeline-dot"></span>
                  <div><strong>签订合同</strong><span class="text-muted">{{ lease.status === 'pending' ? `合同已签订，${lease.start_date} 起生效。` : '合同已签订，租期开始生效。' }}</span></div>
                  <time class="num">{{ lease.sign_date || lease.start_date }}</time>
                </li>
                <li v-if="lastPaidBill">
                  <span class="timeline-dot"></span>
                  <div><strong>已收经营账单</strong><span class="text-muted">{{ lastPaidBill.type_label || '经营费用' }} {{ lastPaidBill.bill_no }}，已收 {{ money(lastPaidBill.amount_received) }}。</span></div>
                  <time class="num">{{ formatDateTime(lastPaidBill.paid_at) }}</time>
                </li>
                <!-- 取消的合同退租日记在起租日前一天（从未入住），不是退租结算（C-15） -->
                <li v-if="lease.checkout_date && !settledLease">
                  <span class="timeline-dot"></span>
                  <div><strong>取消合同</strong><span class="text-muted">合同在生效前取消，租客未入住。</span></div>
                  <time class="num">{{ lease.checkout_date }}</time>
                </li>
                <!-- 续约接续的老合同也是「已退租」状态，但人没走、押金也没结算：单独说 -->
                <li v-else-if="lease.end_reason === 'renewed'">
                  <span class="timeline-dot"></span>
                  <div><strong>续约接续</strong><span class="text-muted">租期到了，由新合同 {{ lease.successor?.lease_no || '' }} 接着住，押金转到新合同。</span></div>
                  <time class="num">{{ lease.checkout_date }}</time>
                </li>
                <li v-else-if="lease.checkout_date">
                  <span class="timeline-dot"></span>
                  <div><strong>办理退租</strong><span class="text-muted">合同已完成退租结算。</span></div>
                  <time class="num">{{ lease.checkout_date }}</time>
                </li>
                <li v-else class="pending-event">
                  <span class="timeline-dot"></span>
                  <div><strong>待收经营费用</strong><span class="text-muted">按月等待下一期账单。</span></div>
                  <time class="num">{{ nextDueDate || '—' }}</time>
                </li>
              </ol>
            </section>
          </aside>
        </div>
    </template>

    <CheckoutDialog v-model="checkoutVisible" :lease="lease" @success="load" />
    <RenewDialog v-model="renewVisible" :lease="lease" @success="onRenewed" />
    <!-- 收完一张，收据上「下一笔待收」接着收这份合同的下一张 -->
    <PaymentDrawer v-model="payVisible" :bill-id="payTarget" :next-bill-id="nextUnpaidId" @success="load" @next="openPaymentId" @reopen="openPaymentId" />

    <DialogPanel v-model="occupantsVisible" title="修改入住人数" description="抄表页按大人、小孩数预填每月水费，已录的水费不受影响" width="420px" :busy="occupantsSaving" :dirty="occupantsDirty">
      <div ref="occupantsForm" class="manual-form">
        <UFormField label="大人" name="adults" data-field="adults" required :hint="`${hc.adultsMin}-${hc.adultsMax} 人`" :error="occupantsError?.field === 'adults' ? occupantsError.message : undefined">
          <UInputNumber v-model="occupantsDraft.adults" aria-label="大人数" :min="hc.adultsMin" :max="hc.adultsMax" :step="1" />
        </UFormField>
        <UFormField label="小孩" name="children" data-field="children" :hint="`${hc.childrenMin}-${hc.childrenMax} 人，没有小孩填 0`" :error="occupantsError?.field === 'children' ? occupantsError.message : undefined">
          <UInputNumber v-model="occupantsDraft.children" aria-label="小孩数" :min="hc.childrenMin" :max="hc.childrenMax" :step="1" />
        </UFormField>
      </div>
      <template #footer>
        <UButton color="neutral" variant="outline" :disabled="occupantsSaving" @click="occupantsVisible = false">取消</UButton>
        <UButton color="primary" :loading="occupantsSaving" @click="saveOccupants">保存</UButton>
      </template>
    </DialogPanel>

    <DialogPanel v-model="manualVisible" title="添加杂费账单" description="这里只登记额外杂费，租金与水电由月度出账流程生成" width="560px" :busy="manualSaving" :dirty="manualDirty">
      <p v-if="settledLease" class="manual-after-checkout" data-test="manual-after-checkout">合同已退租结算：这里开的单不会从押金里扣，会作为欠款单独追缴。发现损坏要从押金多扣，请管理员调低押金退还单的金额（退租后追加扣款）。</p>
      <div class="form-grid misc-bill-form">
        <UFormField label="类型" name="type">
          <USelect v-model="manualForm.type" :items="manualBillItems" value-key="value" class="w-full" :disabled="manualSaving" />
        </UFormField>
        <UFormField label="应缴日" name="due_date">
          <UInput v-model="manualForm.due_date" type="date" class="w-full" :disabled="manualSaving" />
        </UFormField>
        <UFormField label="金额（元）" name="amount_due" required class="misc-full-row" :error="manualError || undefined">
          <UInputNumber v-model="manualForm.amount_due" class="w-full misc-amount" placeholder="请输入金额" aria-label="杂费金额（元）" :disabled="manualSaving" :increment="false" :decrement="false" disable-wheel-change :min="0.01" :max="limits.moneyMax" :step="0.01" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" />
        </UFormField>
        <UFormField label="备注" name="remark" class="misc-full-row">
          <UTextarea v-model="manualForm.remark" class="w-full" placeholder="例如：换锁费用、维修材料费" :rows="4" :disabled="manualSaving" />
        </UFormField>
      </div>
      <template #footer>
        <UButton color="neutral" variant="outline" :disabled="manualSaving" @click="manualVisible = false">取消</UButton>
        <UButton color="primary" :loading="manualSaving" @click="saveManual">保存</UButton>
      </template>
    </DialogPanel>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getLease, createBill, signFileUrl, updateLease } from '../api'
import { notify } from '../services/feedback'
import { useFormSnapshot } from '../utils/formSnapshot'
// 租期进度：用 todayStr() 取业务时区的今天（与项目其他处一致），别直接 new Date()
const termProgress = computed(() => {
  const start = lease.value.start_date
  const end = lease.value.end_date
  if (!start || !end) return { pct: 0, daysLeft: 0, monthsPassed: 0, totalDays: 0 }
  const totalDays = daysBetween(start, end)
  const passedDays = daysBetween(start, todayStr())
  return {
    totalDays,
    pct: totalDays > 0 ? Math.min(100, Math.max(0, (passedDays / totalDays) * 100)) : 0,
    daysLeft: daysBetween(todayStr(), end),
    monthsPassed: Math.floor(Math.max(0, passedDays) / 30),
  }
})

import { daysBetween, money, billOverpaid, overpaidNote, MANUAL_BILL_TYPE, BILL_STATUS, LEASE_STATUS, todayStr, billTypeLabelOf } from '../utils/format'
import { useMetaStore } from '../stores/meta'
import { useUserStore } from '../stores/user'
import CheckoutDialog from '../components/CheckoutDialog.vue'
import PaymentDrawer from '../components/PaymentDrawer.vue'
import RenewDialog from '../components/RenewDialog.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import DataTable from '../components/ui/DataTable.vue'
import DialogPanel from '../components/ui/DialogPanel.vue'
import LoadState from '../components/ui/LoadState.vue'
import PageHeader from '../components/ui/PageHeader.vue'
import StatusBadge from '../components/ui/StatusBadge.vue'
import SectionTabs from '../components/ui/SectionTabs.vue'
import { useLeaseCancel } from '../composables/useLeaseCancel'
import { sumAmounts } from '../utils/meterMoney'
import { headcountLimits, childrenOrZero, headcountError, headcountText } from '../utils/headcount'

// 入住人数上下限取自后端（GET /config 的 `_limits`，所有者 domain/limits.py）
const hc = computed(headcountLimits)

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const meta = useMetaStore()
const isAdmin = computed(() => userStore.isAdmin)
const limits = computed(() => meta.limits || {})
const lease = ref({})
const loading = ref(true)
const error = ref(null)
const SECTION_ITEMS = [{ label: '合同条款', value: 'terms' }, { label: '账单与收付', value: 'bills' }, { label: '附件记录', value: 'files' }]
// 地址栏的 ?tab= 决定先看哪块：签完约落在「账单与收付」，当场收押金
const tabFromRoute = () => (SECTION_ITEMS.some((item) => item.value === route.query?.tab) ? route.query.tab : 'terms')
const activeTab = ref(tabFromRoute())
const contextHeader = ref(null)
const contextHeight = ref(0)
const contextMedia = window.matchMedia('(max-width: 767px)')
const compactContext = ref(contextMedia.matches)
const updateCompactContext = (event) => { compactContext.value = event.matches }
contextMedia.addEventListener('change', updateCompactContext)
let contextObserver
watch(contextHeader, (header) => {
  contextObserver?.disconnect()
  if (!header) return
  const element = header.$el
  const measure = () => { contextHeight.value = element.getBoundingClientRect().height }
  measure()
  if (typeof ResizeObserver !== 'undefined') {
    contextObserver = new ResizeObserver(measure)
    contextObserver.observe(element)
  }
})
// 放不放续约 / 退租 / 取消入口由后端给（所有者 domain/occupancy.lease_actions），这里不列状态。
// 待生效合同还没开始履行，只能取消，不能走退租结算
const canRenew = computed(() => Boolean(lease.value.can_renew))
const canCheckout = computed(() => Boolean(lease.value.can_checkout))
const canCancel = computed(() => Boolean(lease.value.can_cancel))
const { cancelling, cancelPendingLease } = useLeaseCancel()
const cancelPending = async () => {
  if (await cancelPendingLease(lease.value)) load()
}
const contextMenuItems = computed(() => [[
  { label: '查看账单记录', icon: 'i-lucide-wallet', onSelect: () => selectTab('bills') },
  { label: '查看附件记录', icon: 'i-lucide-files', onSelect: () => selectTab('files') },
  { label: '添加杂费账单', icon: 'i-lucide-plus', onSelect: () => { manualVisible.value = true } },
  ...(compactContext.value && canCheckout.value ? [{ label: '退租结算', icon: 'i-lucide-log-out', onSelect: () => { checkoutVisible.value = true } }] : []),
  ...(compactContext.value && canCancel.value ? [{ label: '取消合同', icon: 'i-lucide-ban', color: 'error', disabled: cancelling.value, onSelect: cancelPending }] : []),
]])
// 只有月付（D1）：不再写「月付」两个字，直接说每月几号交
const payDayText = computed(() => (lease.value.payment_day ? `每月 ${lease.value.payment_day} 日` : '—'))
// 已逾期的未收：口径由后端给（services/overdue），页面只决定标不标红
const overdueAmount = computed(() => Number(lease.value.overdue_amount) || 0)
// 按分整数累加未结清余额，避免浮点噪声
const outstandingOf = (predicate) => (lease.value.bills || [])
  .filter((bill) => bill.status !== 'voided' && !bill.is_refund && predicate(bill))
  .reduce((cents, bill) => cents + Math.max(0, Math.round(Number(bill.amount_due || 0) * 100) - Math.round(Number(bill.amount_received || 0) * 100)), 0) / 100
// 经营欠款：计入收入的账单（租金、水电、杂费）
const currentDue = computed(() => outstandingOf((bill) => bill.counts_as_income === true))
// 未收押金：押金类账单（不计收入、也不是退款单）
const depositUnpaid = computed(() => outstandingOf((bill) => bill.counts_as_income === false))
// 一共待收用后端给的合计（bill_service 的口径：退租后不再追缴的单不算），页面不自己再加一遍
const pendingTotal = computed(() => Number(lease.value.unpaid_amount) || 0)
// 还没收齐、能收款的单，按应缴日从早到晚：「去收款」先收最早的，收据上接着收下一张
const unpaidBills = computed(() => (lease.value.bills || [])
  .filter((bill) => !bill.is_refund && !['paid', 'voided'].includes(bill.status))
  .slice()
  .sort((a, b) => String(a.due_date || '').localeCompare(String(b.due_date || '')) || a.id - b.id))
const firstUnpaid = computed(() => unpaidBills.value[0] || null)
// 「下一笔」沿着打开收款那一刻记下的待收顺序走：收完一张页面会刷新，收清的单从待收列表里掉出去，
// 拿实时列表去找当前这张就找不到了，「下一笔待收」也就没了
const payQueue = ref([])
const nextUnpaidId = computed(() => {
  const at = payQueue.value.indexOf(payTarget.value)
  return at >= 0 ? payQueue.value[at + 1] ?? null : null
})
const lastPaidBill = computed(() => (lease.value.bills || [])
  .filter((bill) => bill.counts_as_income === true && bill.status === 'paid' && bill.paid_at)
  .sort((a, b) => String(b.paid_at).localeCompare(String(a.paid_at)))[0] || null)
const nextDueDate = computed(() => (lease.value.bills || [])
  .find((bill) => bill.counts_as_income === true && !['paid', 'voided'].includes(bill.status))?.due_date || '')
// 押金分两笔：deposit_paid 是房屋押金实收，electric_deposit_paid 是电费押金实收，
// deposit_total_paid 是后端给的合计；老接口没有合计时前端定点相加兜底
const houseDepositPaid = computed(() => lease.value.deposit_paid ?? lease.value.deposit)
const electricDepositPaid = computed(() => lease.value.electric_deposit_paid ?? 0)
// electric_deposit 为 null：功能上线前的老合同还没设定电费押金（等管理员补开），不能显示成 ¥0
const electricDepositText = computed(() => (lease.value.electric_deposit === null || lease.value.electric_deposit === undefined ? '未设定（待补开）' : money(lease.value.electric_deposit)))
const depositTotalPaid = computed(() => lease.value.deposit_total_paid ?? sumAmounts(houseDepositPaid.value, electricDepositPaid.value))

// 入住人数：只有未退租的合同可改（PATCH /leases/{id} { adults, children }）
const canEditOccupants = computed(() => !!lease.value.id && lease.value.status !== 'terminated')
const occupantsVisible = ref(false)
const occupantsSaving = ref(false)
const occupantsDraft = reactive({ adults: null, children: 0 })
const { take: snapshotOccupants, dirty: occupantsDirty } = useFormSnapshot(occupantsDraft)
const occupantsError = ref(null)
const occupantsForm = ref(null)
watch(() => JSON.stringify(occupantsDraft), () => { occupantsError.value = null }, { flush: 'sync' })
const openOccupants = () => {
  occupantsDraft.adults = lease.value.adults ?? 1
  occupantsDraft.children = lease.value.children ?? 0
  snapshotOccupants()
  occupantsVisible.value = true
}
const saveOccupants = async () => {
  if (occupantsSaving.value || !canEditOccupants.value) return
  const invalid = headcountError(occupantsDraft.adults, occupantsDraft.children)
  if (invalid) {
    // 错误落在出错的那一栏上，焦点跟过去
    const field = headcountError(occupantsDraft.adults, hc.value.childrenMin) ? 'adults' : 'children'
    occupantsError.value = { field, message: invalid }
    await nextTick()
    occupantsForm.value?.querySelector(`[data-field="${field}"] input`)?.focus()
    return
  }
  const id = lease.value.id
  occupantsSaving.value = true
  try {
    await updateLease(id, { adults: Number(occupantsDraft.adults), children: childrenOrZero(occupantsDraft.children) })
    notify.success('入住人数已更新')
    occupantsVisible.value = false
    if (String(lease.value.id) === String(id)) load()
  } catch {
    // 请求层已提示（如已退租合同不能修改），保留弹窗便于重试。
  } finally {
    occupantsSaving.value = false
  }
}
const formatDateTime = (value) => value ? String(value).replace('T', ' ').slice(0, 16) : '—'

const payVisible = ref(false)
const payTarget = ref(null)
const checkoutVisible = ref(false)
const renewVisible = ref(false)
const manualVisible = ref(false)
const manualSaving = ref(false)
const manualForm = reactive({ type: 'other', amount_due: null, due_date: todayStr(), remark: '' })
const { take: snapshotManual, dirty: manualDirty } = useFormSnapshot(manualForm)
const manualError = ref('')
watch(() => manualForm.amount_due, () => { manualError.value = '' }, { flush: 'sync' })
const manualBillItems = computed(() => Object.entries(MANUAL_BILL_TYPE).map(([value, label]) => ({ value, label })))

const billColumns = [
  { key: 'bill_no', label: '账单编号', width: '145px' },
  { key: 'type', label: '类型', width: '120px' },
  { key: 'utility', label: '水电', width: '135px' },
  { key: 'period', label: '账期', width: '95px' },
  { key: 'amount_due', label: '应收 / 应退', align: 'right', width: '125px' },
  { key: 'amount_received', label: '已收 / 已退', align: 'right', width: '125px' },
  { key: 'due_date', label: '应缴日', width: '110px' },
  { key: 'status', label: '状态', width: '110px' },
  { key: 'actions', label: '操作', align: 'right', width: '110px' },
]

const resetManualForm = () => { Object.assign(manualForm, { type: 'other', amount_due: null, due_date: todayStr(), remark: '' }); manualError.value = '' }
watch(manualVisible, (open) => { if (open) snapshotManual(); else resetManualForm() })

let loadVersion = 0
const load = async () => {
  const version = ++loadVersion
  const id = route.params.id
  loading.value = true
  error.value = null
  try {
    const data = await getLease(id)
    if (version !== loadVersion) return
    lease.value = data
  } catch (loadError) {
    if (version === loadVersion) error.value = loadError
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

// 点「查看」时才换发签名直链：换发即留痕（B-02），进页面不再批量签出。
// 先同步开空白窗口再填地址，避免 await 之后的 window.open 被浏览器当弹窗拦掉
const openingFile = ref('')
const openFile = async (url) => {
  const win = window.open('', '_blank')
  if (win) win.opener = null
  openingFile.value = url
  try {
    const href = await signFileUrl(url)
    if (win) win.location.href = href
    else window.location.assign(href)
  } catch {
    win?.close()
    notify.error('附件打开失败，请稍后重试')
  } finally {
    openingFile.value = ''
  }
}

const openRefund = (bill) => router.push({ path: '/bills', query: { status: 'refund', keyword: bill.bill_no } })
const openPayment = (bill) => openPaymentId(bill.id)
function openPaymentId(id) {
  if (!payQueue.value.includes(id)) payQueue.value = unpaidBills.value.map((bill) => bill.id)
  payTarget.value = id
  payVisible.value = true
}
// 在详情页续约成功：直接去新合同（以前停在旧合同上，还得回列表找）
const onRenewed = (created) => {
  if (created?.id && String(created.id) !== String(lease.value.id)) router.push(`/leases/${created.id}`)
  else load()
}
const selectTab = (tab) => {
  activeTab.value = tab
  nextTick(() => {
    const target = document.getElementById(`lease-section-${tab}`)
    if (typeof target?.scrollIntoView === 'function') target.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' })
  })
}

// 已退租结算（取消的合同退租日早于起租日，不算）：手工单不再参与押金抵扣（B-05）
const settledLease = computed(() => !!lease.value?.checkout_date && lease.value.checkout_date >= lease.value.start_date)
const saveManual = async () => {
  if (manualSaving.value || loading.value || String(lease.value.id) !== String(route.params.id)) return
  if (!manualForm.amount_due) { manualError.value = '请填写金额'; return }
  const payload = { lease_id: lease.value.id, ...manualForm }
  manualSaving.value = true
  try {
    const created = await createBill(payload)
    if (created?.warning) notify.warning(`已添加。${created.warning}`)
    else notify.success('已添加')
    resetManualForm()
    manualVisible.value = false
    load()
  } catch {
    // 保存失败保持弹窗与表单，方便修正后重试。
  } finally {
    manualSaving.value = false
  }
}

// ?action=checkout / renew / cancel：从别处（房态看板、列表、院落与房间）点「退租结算」「续约」「取消合同」进来，
// 直接打开那一步；能不能办以后端给的 can_checkout / can_renew / can_cancel 为准，
// 打开后把 action 从地址栏去掉，刷新不会再弹
const ACTIONS = {
  checkout: { allowed: 'can_checkout', open: () => { checkoutVisible.value = true }, refused: '这份合同现在不能办退租结算' },
  renew: { allowed: 'can_renew', open: () => { renewVisible.value = true }, refused: '这份合同现在不能续约' },
  cancel: { allowed: 'can_cancel', open: () => cancelPending(), refused: '这份合同已经生效，不能取消；人要走请办退租结算' },
}
function runRouteAction() {
  const action = ACTIONS[route.query?.action]
  if (!action || !lease.value.id || String(lease.value.id) !== String(route.params.id)) return
  const { action: _drop, ...rest } = route.query
  router.replace?.({ query: rest })
  if (lease.value[action.allowed]) action.open()
  else notify.info(action.refused)
}
watch(() => [lease.value.id, route.query?.action], runRouteAction)
watch(() => route.query?.tab, () => { if (route.query?.tab) selectTab(tabFromRoute()) })

watch(() => route.params.id, () => {
  lease.value = {}
  activeTab.value = tabFromRoute()
  payVisible.value = false
  checkoutVisible.value = false
  renewVisible.value = false
  manualVisible.value = false
  occupantsVisible.value = false
  resetManualForm()
  load()
}, { immediate: true })
onBeforeUnmount(() => { ++loadVersion; contextObserver?.disconnect(); contextMedia.removeEventListener('change', updateCompactContext) })

defineExpose({ lease, loading, error, occupantsVisible, occupantsDraft, canEditOccupants, openOccupants, saveOccupants, houseDepositPaid, electricDepositPaid, depositTotalPaid, payVisible, payTarget, manualVisible, manualSaving, manualForm, load, saveManual, payDayText, currentDue, depositUnpaid, overdueAmount, firstUnpaid, nextUnpaidId, lastPaidBill, selectTab, activeTab, checkoutVisible, renewVisible, onRenewed, occupantsError, manualError })
</script>

<style scoped>
/* 租期进度：轨道 + 已过部分 + 今天的位置标记。已到期时进度条转危险色，
   这样一眼能看出「这单还活着」还是「到期了却还没退租」。 */
.term { margin-top: var(--sp-05); min-width: 0; }
.term-track { position: relative; height: 6px; border-radius: var(--radius-xs); background: var(--fill); overflow: visible; }
.term-track i { display: block; height: 100%; border-radius: var(--radius-xs); background: var(--primary-mid);
  animation: app-draw var(--dur-draw) var(--ease-out) both; transition: width var(--dur-draw) var(--ease-out), background-color var(--dur-base) var(--ease-out); }
.term-track i.expired { background: var(--danger); }
.term-now { position: absolute; top: calc(var(--sp-05) * -1); width: 2px; height: calc(var(--sp-5) + var(--sp-05));
  background: var(--text-title); border-radius: var(--radius-xs); transform: translateX(-1px);
  /* 「今天」的标记等进度条长到它这儿再出现，不在条还没长出来时孤零零立在轨道上 */
  animation: app-fade var(--dur-base) var(--dur-draw) var(--ease-out) both; }
.term-ends { display: flex; justify-content: space-between; gap: var(--sp-1); margin-top: var(--sp-05);
  font-size: var(--fs-2xs); color: var(--text-muted); }


.lease-context-bar { position: sticky; inset-block-start: max(var(--sp-1), env(safe-area-inset-top)); z-index: 2; display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-1) var(--sp-2); margin-bottom: var(--sp-0); padding: var(--sp-15) var(--sp-2); border: 1px solid var(--line); border-radius: var(--radius); background: var(--card); box-shadow: var(--shadow-card); }
.lease-context-bar :deep(h1) { font-size: var(--fs-section); }
.lease-context-bar :deep(.actions) { gap: var(--sp-1); }
.lease-detail :deep(button), .lease-detail :deep(a), .lease-detail :deep(input), .detail-panel, .detail-tabs { scroll-margin-block-start: calc(var(--lease-context-height, 0px) + var(--sp-2) + max(var(--sp-1), env(safe-area-inset-top))); }
.header-meta { display: flex; align-items: center; flex-wrap: wrap; gap: var(--sp-1); }
.header-meta > span:first-child { min-width: 0; overflow-wrap: anywhere; }
.summary-strip { display: grid; grid-template-columns: 1.5fr repeat(3, 1fr); overflow: hidden; box-shadow: var(--shadow-kpi); }
.summary-item { display: flex; flex-direction: column; justify-content: center; gap: var(--sp-05); min-height: var(--sp-6); padding: var(--sp-15) var(--sp-2); }
.summary-item + .summary-item { border-left: 1px solid var(--line-soft); }
.summary-label { color: var(--text-muted); font-size: var(--fs-xs); }
.summary-item strong { color: var(--text-title); font-size: var(--fs-md); }
.summary-item small { font-size: var(--fs-xs); line-height: 1.5; }
:where(.summary-item small) { color: var(--text-muted); }
.state-alert { padding: var(--sp-15) var(--sp-2); border-radius: var(--radius-control); font-size: var(--fs-sm); }
.danger-alert { border: 1px solid var(--danger-border); background: var(--danger-soft); color: var(--danger); }
.warning-alert { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-05) var(--sp-1); border: 1px solid var(--warning-border); background: var(--warning-soft); color: var(--warning); }
.info-alert { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-05) var(--sp-15); border: 1px solid var(--line); background: var(--fill); color: var(--text-body); }
.unpaid-alert { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-05) var(--sp-15); }
.unpaid-alert :deep(.amount-value) { white-space: normal; overflow-wrap: anywhere; }
.warning-alert > span { min-width: 0; }
.warning-alert :deep(.amount-value) { white-space: normal; overflow-wrap: anywhere; }
.detail-grid { grid-template-columns: minmax(0, 1.9fr) minmax(280px, 1fr); }
.detail-main, .detail-side { display: flex; flex-direction: column; gap: var(--sp-2); min-width: 0; }
.detail-panel { padding: var(--sp-2); }
.panel-header { align-items: flex-start; }
.panel-header p { line-height: 1.4; }
.detail-list { border-top: 1px solid var(--line-soft); }
.two-col-list { grid-template-columns: 1fr 1fr; }
.detail-row { display: grid; grid-template-columns: minmax(80px, .7fr) minmax(0, 1.3fr); gap: var(--sp-2); padding: var(--sp-15) var(--sp-1); }
.detail-row:nth-child(odd) { border-right: 1px solid var(--line-soft); }
.detail-row span, .profile-row span { color: var(--text-muted); font-size: var(--fs-xs); }
.detail-row strong, .profile-row strong { min-width: 0; overflow-wrap: anywhere; font-size: var(--fs-sm); font-weight: 500; }
:where(.detail-row strong, .profile-row strong) { color: var(--text-body); }
.finance-cards { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--sp-1); }
.finance-card { display: flex; flex-wrap: wrap; min-width: 0; align-items: center; justify-content: space-between; gap: var(--sp-1); min-height: var(--sp-5); padding: var(--sp-15); border: 1px solid var(--line); border-radius: var(--radius-control); }
.due-card { background: var(--info-soft); }
.deposit-card { background: var(--success-soft); }
.finance-card > div { display: flex; min-width: 0; flex-direction: column; gap: var(--sp-05); }
.finance-card .money { font-size: var(--fs-kpi); white-space: normal; overflow-wrap: anywhere; }
.bill-no { color: var(--text-title); }
.bill-type { display: inline-flex; padding: var(--sp-05) var(--sp-1); border-radius: 999px; background: var(--fill); color: var(--text-secondary); font-size: var(--fs-xs); }
.bill-type.refund { background: var(--warning-soft); color: var(--warning); }
.utility-cell { display: flex; flex-direction: column; gap: var(--sp-05); font-size: var(--fs-xs); }
.row-actions { display: flex; justify-content: flex-end; gap: var(--sp-05); }
.file-item { display: grid; grid-template-columns: auto minmax(0, 1fr) auto auto; align-items: center; gap: var(--sp-1); width: 100%; padding: var(--sp-1) var(--sp-15); border: 1px solid var(--border); border-radius: var(--radius-control); background: transparent; color: var(--text-body); font: inherit; text-align: left; cursor: pointer; }
.file-item:hover { border-color: var(--primary-ink); background: var(--primary-light); }
.file-item:disabled { opacity: .55; cursor: progress; }
.file-name { min-width: 0; overflow-wrap: anywhere; }
.file-action { color: var(--primary-ink); font-size: var(--fs-xs); }
.empty-inline { padding: var(--sp-15); border: 1px dashed var(--border); border-radius: var(--radius-control); color: var(--text-muted); text-align: center; }
.profile-list { display: flex; flex-direction: column; }
.profile-row { display: grid; grid-template-columns: 80px minmax(0, 1fr); gap: var(--sp-1); padding: var(--sp-1) 0; border-bottom: 1px solid var(--line-soft); }
.timeline { position: relative; display: flex; flex-direction: column; gap: 0; margin: 0; padding: 0; list-style: none; }
.timeline li { position: relative; display: grid; grid-template-columns: var(--sp-2) minmax(0, 1fr) auto; gap: var(--sp-1); padding: 0 0 var(--sp-2); }
.timeline li:not(:last-child)::after { position: absolute; top: var(--sp-2); bottom: 0; left: calc(var(--sp-1) - 1px); width: 1px; background: var(--line); content: ''; }
.timeline-dot { position: relative; z-index: 1; width: var(--sp-1); height: var(--sp-1); margin-top: var(--sp-05); border: 2px solid var(--primary); border-radius: 50%; background: var(--card); }
.timeline div { display: flex; flex-direction: column; gap: var(--sp-05); }
.timeline strong { color: var(--text-title); font-size: var(--fs-sm); }
.timeline span.text-muted { font-size: var(--fs-xs); line-height: 1.5; }
.timeline time { color: var(--text-muted); font-size: var(--fs-xs); }
.pending-event .timeline-dot { border-color: var(--border); }
.occupants-value { display: inline-flex; align-items: center; gap: var(--sp-1); }
.deposit-breakdown { display: grid; gap: 0; margin: var(--sp-15) 0 0; border-top: 1px solid var(--line-soft); }
.deposit-line { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); padding: var(--sp-1) var(--sp-05); border-bottom: 1px solid var(--line-soft); }
.deposit-line dt { color: var(--text-muted); font-size: var(--fs-xs); }
.deposit-line dd { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: var(--sp-05) var(--sp-2); margin: 0; font-size: var(--fs-sm); }
.deposit-explain { margin: var(--sp-1) 0 0; font-size: var(--fs-xs); line-height: 1.5; }
.manual-form { display: flex; flex-direction: column; gap: var(--sp-15); }
.misc-bill-form { gap: var(--sp-2); }
.misc-full-row { grid-column: 1 / -1; }
.misc-amount :deep(input) { padding-inline: var(--sp-15); text-align: left; }

@media (max-width: 767px) {
  .lease-context-bar { align-items: stretch; }
  .lease-back-label { display: none; }
  .lease-context-back { width: var(--control-height); min-width: var(--control-height); padding: var(--sp-0); justify-content: center; }
}

@media (max-width: 1000px) {
  .detail-grid { grid-template-columns: 1fr; }
  .detail-side { display: grid; grid-template-columns: 1fr 1fr; align-items: start; }
}
@media (max-width: 767px) {
  .misc-bill-form { grid-template-columns: minmax(0, 1fr); }
  .summary-strip, .finance-cards, .detail-side { grid-template-columns: minmax(0, 1fr); }
  .finance-card .money { font-size: var(--fs-md); }
  .summary-item + .summary-item { border-top: 1px solid var(--line-soft); border-left: 0; }
  .two-col-list { grid-template-columns: 1fr; }
  .detail-row:nth-child(odd) { border-right: 0; }
  .detail-tabs { gap: var(--sp-15); }
  .file-item { grid-template-columns: auto minmax(0, 1fr) auto; }
  .file-item > .text-muted { display: none; }
}
.bill-card { display: grid; gap: var(--sp-1); }
.bill-card .overpaid-note { text-align: left; }
.overpaid-note { color: var(--text-muted); font-size: var(--fs-2xs); line-height: 1.4; white-space: normal; text-align: right; }
.manual-after-checkout { margin: 0 0 var(--sp-15); padding: var(--sp-1) var(--sp-15); border: 1px solid var(--warning-border); border-radius: var(--radius-control); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-sm); line-height: 1.6; }
</style>
