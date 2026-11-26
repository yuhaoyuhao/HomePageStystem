<template>
  <div class="page-card bills-page">
    <PageHeader class="bills-header" title="账单管理" description="按账期核对应收，逐笔登记收款">
      <template #actions>
        <UButton color="neutral" variant="outline" icon="i-lucide-download" :loading="exporting" :disabled="!canExport" @click="exportExcel">导出账单</UButton>
        <UButton v-if="isAdmin" color="primary" variant="solid" icon="i-lucide-sparkles" @click="openGenerate">生成账单</UButton>
      </template>
    </PageHeader>

    <!-- 数据条在最上面：先读「这个账期应收多少、收了多少」，再看月柱和明细 -->
    <section class="bill-overview" aria-label="账单金额汇总">
      <div class="stat-strip bill-stats" aria-label="账单汇总">
        <div v-for="card in billKpis" :key="card.label" class="stat">
          <AmountValue :value="card.value" :tone="card.tone" strong />
          <span class="stat-label">{{ card.label }}</span>
        </div>
      </div>
      <div class="bill-income-note">
        <span v-if="isRefundTab">押金退款单独核算 · 押金收取 {{ money(summary.deposit_received) }} · 已退押金 {{ money(summary.refund_received) }}</span>
        <span v-else>经营收入不含押金 · 押金收取 {{ money(summary.deposit_received) }} · 押金退还 {{ money(summary.refund_received) }}</span>
      </div>
    </section>

    <!-- 账期月柱：柱高是应收，绿色是已收。点一根就切账期 -->
    <section v-if="chartPeriods.length" class="month-bars" :class="{ 'is-open': chartOpen }" :aria-label="`近 ${chartPeriods.length} 个账期应收`">
      <div class="month-bars-head">
        <h2>账期应收</h2>
        <p><i class="mb-key is-due" />应收 <i class="mb-key is-received" />已收 · 点一根只看那个月</p>
        <!-- 只在手机上出现：图占半屏会把账单列表挤到很下面，默认收起 -->
        <UButton class="mb-toggle" color="neutral" variant="ghost" size="sm" :trailing-icon="'i-lucide-chevron-down'" :ui="{ trailingIcon: 'disclosure-chevron' }" :aria-expanded="chartOpen" @click="chartOpen = !chartOpen">{{ chartOpen ? '收起' : '展开' }}</UButton>
      </div>
      <div class="mb-row" :style="{ gridTemplateColumns: `repeat(${chartPeriods.length}, minmax(0, 1fr))` }">
        <button
          v-for="item in chartPeriods"
          :key="item.period"
          type="button"
          class="mb-col"
          :class="{ 'is-active': query.period === item.period }"
          :aria-pressed="query.period === item.period"
          :title="`${item.period} · 应收 ${money(item.due)} · 账期实收 ${money(item.received)}`"
          @click="pickPeriod(item.period)"
        >
          <span class="mb-plot">
            <span class="mb-stack" :style="{ height: barHeight(item) }">
              <i class="mb-fill" :style="{ height: fillHeight(item) }" />
            </span>
          </span>
          <span class="mb-label">{{ item.period.slice(5) }}</span>
        </button>
      </div>
    </section>

    <div class="desktop-only bill-desktop-filters">
      <FilterTabs v-model="query.status" :items="billTabs" class="bills-status-tabs" @update:model-value="reload" />

      <div class="bill-filter-panel" role="group" aria-label="账单筛选条件">
        <div class="filter-bar bills-filters">
          <UFormField label="账期" name="bill-period"><PeriodInput v-model="query.period" aria-label="账期" clearable @change="reload" /></UFormField>
          <UFormField label="院落" name="bill-courtyard"><USelect v-model="query.courtyard_id" :items="courtyardItems" value-key="value" placeholder="全部院落" aria-label="院落" @update:model-value="reload" /></UFormField>
          <UFormField label="搜索账单" name="bill-keyword"><UInput v-model="query.keyword" class="w-full" icon="i-lucide-search" placeholder="房号 / 租客 / 单据号，输入即搜" aria-label="搜索账单" @keydown.enter="onPlainEnter($event, searchNow)" /></UFormField>
          <div v-if="hasFilters" class="actions bill-filter-actions"><UButton color="neutral" variant="ghost" icon="i-lucide-x" @click="resetFilters">清除筛选</UButton></div>
        </div>
        <div v-if="query.room_id" class="active-filter" role="status">
          <span>仅显示房间 <strong class="num">{{ roomFilterLabel }}</strong> 的账单</span>
          <UButton color="neutral" variant="ghost" size="sm" icon="i-lucide-x" @click="clearRoomFilter">清除房间筛选</UButton>
        </div>
      </div>
    </div>

    <div class="mobile-only bill-mobile-filters">
      <FilterTabs v-model="query.status" :items="mobileBillTabs" class="bills-status-tabs" @update:model-value="reload" />
      <UFormField label="账期" name="mobile-bill-period"><PeriodInput v-model="query.period" aria-label="账期" clearable @change="reload" /></UFormField>
      <div class="mobile-filter-toolbar">
        <UButton color="neutral" variant="outline" icon="i-lucide-sliders-horizontal" :aria-expanded="mobileMoreVisible" @click="toggleMobileFilters">更多筛选<span v-if="mobileHiddenFilterCount">（{{ mobileHiddenFilterCount }}）</span></UButton>
        <UButton v-if="hasFilters" color="neutral" variant="ghost" icon="i-lucide-x" @click="resetFilters">清除筛选</UButton>
      </div>
      <!-- 清掉一个筛选条件：那一枚滑走，旁边的补上来 -->
      <TransitionGroup v-if="mobileActiveFilters.length" tag="div" name="list" class="mobile-active-filters list-host" role="status" aria-label="已应用的账单筛选" @before-leave="pinLeaving">
        <span v-for="filter in mobileActiveFilters" :key="filter.key" class="active-filter-chip">
          {{ filter.label }}
          <UButton color="neutral" variant="ghost" size="sm" icon="i-lucide-x" :aria-label="`清除${filter.name}`" @click="clearMobileFilter(filter.key)" />
        </span>
      </TransitionGroup>
      <div v-if="mobileMoreVisible" class="bill-filter-panel mobile-more-filters arrive" style="--arrive-y: calc(var(--sp-05) * -1)" role="group" aria-label="更多账单筛选条件">
        <UFormField label="状态" name="mobile-bill-status"><USelect v-model="query.status" :items="statusItems" value-key="value" aria-label="账单状态" @update:model-value="reload" /></UFormField>
        <UFormField label="院落" name="mobile-bill-courtyard"><USelect v-model="query.courtyard_id" :items="courtyardItems" value-key="value" placeholder="全部院落" aria-label="院落" @update:model-value="reload" /></UFormField>
        <UFormField label="搜索账单" name="mobile-bill-keyword"><UInput v-model="query.keyword" class="w-full" icon="i-lucide-search" placeholder="房号 / 租客 / 单据号，输入即搜" aria-label="搜索账单" @keydown.enter="onPlainEnter($event, searchNow)" /></UFormField>
      </div>
    </div>

    <div v-if="query.lease_id" class="active-filter" role="status" data-test="lease-filter">
      <span>仅显示当前合同 {{ items.find(row => row.lease_id === query.lease_id)?.lease_no || `编号 ${query.lease_id}` }} 的账单</span>
      <UButton color="neutral" variant="ghost" @click="clearMobileFilter('lease_id')">显示全部合同</UButton>
    </div>
    <LoadState v-if="error" :error="error" error-description="账单没有取到" @retry="load" />

    <template v-else>
      <div class="desktop-only">
        <DataTable :rows="items" :columns="billColumns" :loading="!loaded || loading" sticky-header empty-label="暂无账单" selectable @select="openBillDrawer">
          <template #room="{ row }">
            <div class="bill-identity">
              <div class="bill-location">
                <span class="bill-courtyard text-muted">{{ row.courtyard_name || '—' }}</span>
                <RoomCode :code="row.room_no" data-shared="code" />
                <span class="text-muted bill-tenant">{{ row.tenant_name || '—' }}</span>
              </div>
              <div v-if="row.bill_no" class="bill-number">
                <span class="num">{{ row.bill_no }}</span>
                <UButton color="neutral" variant="ghost" size="sm" :icon="billNoCopiedFor(row.id) ? 'i-lucide-check' : 'i-lucide-copy'" :ui="{ leadingIcon: billNoCopiedFor(row.id) ? 'draw-check' : '' }" :disabled="billNoCopyingFor(row.id)" :aria-label="`复制单据号 ${row.bill_no}`" @click.stop="copyBillNo(row)" />
              </div>
            </div>
          </template>
          <template #type="{ row }">
            <span class="bill-type-badge" :class="{ refund: row.is_refund }">{{ row.type_label }}</span>
          </template>
          <template #period="{ row }"><span class="num">{{ row.period }}</span></template>
          <template #charges="{ row }">
            <!-- 桌面上费用明细进抽屉：在行里展开会把这一行撑成三四行高，表格的行就对不齐了 -->
            <UButton color="neutral" variant="ghost" size="sm" @click="openBillDrawer(row)">费用明细</UButton>
          </template>
          <template #due="{ row }"><AmountValue :value="row.amount_due" strong data-shared="amount" /></template>
          <template #received="{ row }">
            <div class="received-cell">
              <AmountValue :value="row.amount_received" :tone="row.amount_received > 0 ? 'default' : 'muted'" />
              <small v-if="billOverpaid(row) > 0" class="overpaid-note" data-test="overpaid-note">{{ overpaidNote(billOverpaid(row)) }}</small>
            </div>
          </template>
          <template #remaining="{ row }"><AmountValue :value="billRemaining(row)" :tone="remainingTone(row)" /></template>
          <template #dueDate="{ row }"><span class="num">{{ row.due_date }}</span></template>
          <template #status="{ row }"><StatusBadge :map="BILL_STATUS" :status="row.effective_status" :label="row.effective_status_label" :strong="row.effective_status === 'overdue'" /></template>
          <template #actions="{ row }">
            <div class="table-actions">
              <!-- 常用的排前面（收款 / 登记退款），会让钱往外走或丢掉账单的收进「更多」 -->
              <UButton v-if="canPay(row)" color="primary" :variant="row.effective_status === 'overdue' ? 'solid' : 'soft'" size="sm" @click="openPay(row.id)">收款</UButton>
              <UButton v-if="canRegisterRefund(row)" color="primary" variant="solid" size="sm" @click="openRefund(row)">登记退款</UButton>
              <UButton v-if="canEdit(row)" color="neutral" variant="ghost" size="sm" @click="openEdit(row)">调整</UButton>
              <UButton v-if="canShare(row)" color="neutral" variant="ghost" size="sm" :loading="receiptBusy(row.id)" :disabled="receiptBusy(row.id)" @click="shareReceipt(row)">收据</UButton>
              <UDropdownMenu v-if="moreItems(row).length" :items="[moreItems(row)]" :content="{ align: 'end' }">
                <UButton color="neutral" variant="ghost" size="sm" icon="i-lucide-ellipsis" aria-label="账单更多操作">更多</UButton>
              </UDropdownMenu>
            </div>
          </template>
        </DataTable>
      </div>

      <div class="mobile-only stack-cards">
        <!-- 只有第一次是「正在加载」；换筛选、搜索时卡片留在原位淡一层（D-17：滚动位置不丢、不闪） -->
        <div v-if="!loaded" class="stack-card stack-card-loading">正在加载账单…</div>
        <div v-for="row in items" v-else :key="row.id" class="stack-card is-stale-able" :class="{ 'is-stale': loading }">
          <div class="flex-between">
            <div class="bill-identity">
              <div class="bill-location"><span class="bill-courtyard text-muted">{{ row.courtyard_name || '—' }}</span><RoomCode :code="row.room_no" /><span class="text-muted bill-tenant">{{ row.tenant_name || '—' }}</span></div>
              <div v-if="row.bill_no" class="bill-number"><span class="num">{{ row.bill_no }}</span><UButton color="neutral" variant="ghost" size="sm" :icon="billNoCopiedFor(row.id) ? 'i-lucide-check' : 'i-lucide-copy'" :ui="{ leadingIcon: billNoCopiedFor(row.id) ? 'draw-check' : '' }" :disabled="billNoCopyingFor(row.id)" :aria-label="`复制单据号 ${row.bill_no}`" @click.stop="copyBillNo(row)" /></div>
            </div>
            <StatusBadge :map="BILL_STATUS" :status="row.effective_status" :label="row.effective_status_label" :strong="row.effective_status === 'overdue'" />
          </div>
          <div class="bill-card-meta"><span class="bill-type-badge" :class="{ refund: row.is_refund }">{{ row.type_label }}</span><span class="text-muted num">{{ row.period }}</span></div>
          <div class="bill-card-amounts">
            <div class="cell"><span class="k">{{ row.is_refund ? '应退' : '应收' }}</span><AmountValue :value="row.amount_due" strong /></div>
            <div class="cell"><span class="k">{{ row.is_refund ? '已退' : '已收' }}</span><AmountValue :value="row.amount_received" :tone="row.amount_received > 0 ? 'default' : 'muted'" strong /></div>
            <div class="cell"><span class="k">{{ row.is_refund ? '待退' : '待收' }}</span><AmountValue :value="billRemaining(row)" :tone="remainingTone(row)" strong /></div>
          </div>
          <p v-if="billOverpaid(row) > 0" class="overpaid-note" data-test="overpaid-note">{{ overpaidNote(billOverpaid(row)) }}</p>
          <div class="bill-card-details">
            <UButton color="neutral" variant="ghost" size="sm" :aria-expanded="chargeExpanded(row.id)" @click="toggleChargeDetails(row.id)">{{ chargeExpanded(row.id) ? '收起费用明细' : '查看费用明细' }}</UButton>
            <ChargeBreakdown v-if="chargeExpanded(row.id)" class="arrive" style="--arrive-y: calc(var(--sp-05) * -1)" :lines="chargeLinesOf(row)" />
          </div>
          <div class="flex-between bill-card-foot">
            <span class="text-muted num">应缴 {{ row.due_date }}</span>
            <div class="table-actions">
              <!-- 常用的排前面（收款 / 登记退款），会让钱往外走或丢掉账单的收进「更多」 -->
              <UButton v-if="canPay(row)" color="primary" :variant="row.effective_status === 'overdue' ? 'solid' : 'soft'" size="sm" @click="openPay(row.id)">收款</UButton>
              <UButton v-if="canRegisterRefund(row)" color="primary" variant="solid" size="sm" @click="openRefund(row)">登记退款</UButton>
              <UButton v-if="canEdit(row)" color="neutral" variant="ghost" size="sm" @click="openEdit(row)">调整</UButton>
              <UButton v-if="canShare(row)" color="neutral" variant="ghost" size="sm" :loading="receiptBusy(row.id)" :disabled="receiptBusy(row.id)" @click="shareReceipt(row)">收据</UButton>
              <UDropdownMenu v-if="moreItems(row).length" :items="[moreItems(row)]" :content="{ align: 'end' }">
                <UButton color="neutral" variant="ghost" size="sm" icon="i-lucide-ellipsis" aria-label="账单更多操作">更多</UButton>
              </UDropdownMenu>
            </div>
          </div>
        </div>
        <div v-if="loaded && !items.length" class="empty-state">
          <UIcon name="i-lucide-file-search" aria-hidden="true" />
          <strong>当前筛选条件下暂无账单</strong>
          <span>调整账期、院落或搜索关键字后再试</span>
        </div>
      </div>

      <div class="list-footer">
        <ListPagination v-model:page="query.page" v-model:page-size="query.page_size" :total="total" @change="load" />
      </div>
    </template>

    <!-- 点行出抽屉：归属、费用构成、收款进度。内容全部来自行数据（费用行由后端给），不重算金额 -->
    <DialogPanel v-model="billDrawerVisible" :title="billDrawer ? `账单 ${billDrawer.bill_no || ''}` : '账单'" description="归属、费用构成与收款进度" drawer width="424px">
      <template v-if="billDrawer">
        <div class="drawer-head" data-test="bill-drawer">
          <StatusBadge :map="BILL_STATUS" :status="billDrawer.effective_status" :label="billDrawer.effective_status_label" :strong="billDrawer.effective_status === 'overdue'" />
          <span class="bill-type-badge" :class="{ refund: billDrawer.is_refund }">{{ billDrawer.type_label }}</span>
          <AmountValue :value="billDrawer.amount_due" strong data-shared-target="amount" />
        </div>
        <h3 class="drawer-group">归属</h3>
        <dl class="detail-list compact">
          <div class="detail-row"><dt>房间</dt><dd><RoomCode :code="billDrawer.room_no" data-shared-target="code" /> {{ billDrawer.courtyard_name || '' }}</dd></div>
          <div class="detail-row"><dt>租客</dt><dd>{{ billDrawer.tenant_name || '—' }}</dd></div>
          <div class="detail-row"><dt>账期</dt><dd class="num">{{ billDrawer.period || '—' }}</dd></div>
          <div class="detail-row"><dt>应缴日</dt><dd class="num">{{ billDrawer.due_date || '—' }}</dd></div>
        </dl>
        <h3 class="drawer-group">费用构成</h3>
        <ChargeBreakdown v-if="chargeLinesOf(billDrawer).length" :lines="chargeLinesOf(billDrawer)" />
        <p v-else class="text-muted drawer-none">这张单没有费用行</p>
        <h3 class="drawer-group">{{ billDrawer.is_refund ? '退款进度' : '收款进度' }}</h3>
        <dl class="detail-list compact">
          <div class="detail-row"><dt>{{ billDrawer.is_refund ? '应退' : '应收' }}</dt><dd><AmountValue :value="billDrawer.amount_due" strong /></dd></div>
          <div class="detail-row"><dt>{{ billDrawer.is_refund ? '已退' : '已收' }}</dt><dd><AmountValue :value="billDrawer.amount_received" :tone="billDrawer.amount_received > 0 ? 'default' : 'muted'" /><small v-if="billOverpaid(billDrawer) > 0" class="overpaid-note"> {{ overpaidNote(billOverpaid(billDrawer)) }}</small></dd></div>
          <div class="detail-row"><dt>{{ billDrawer.is_refund ? '待退' : '待收' }}</dt><dd><AmountValue :value="billRemaining(billDrawer)" :tone="remainingTone(billDrawer)" strong /></dd></div>
        </dl>
      </template>
      <template #footer>
        <UButton v-if="billDrawer && canShare(billDrawer)" color="neutral" variant="ghost" :loading="receiptBusy(billDrawer.id)" :disabled="receiptBusy(billDrawer.id)" @click="shareReceipt(billDrawer)">收据</UButton>
        <UButton v-if="billDrawer && canOrdinaryRefund(billDrawer)" color="neutral" variant="ghost" @click="fromBillDrawer(openOrdinaryRefund)">退款</UButton>
        <UButton v-if="billDrawer && canEdit(billDrawer)" color="neutral" variant="outline" @click="fromBillDrawer(openEdit)">调整</UButton>
        <UButton v-if="billDrawer && canRegisterRefund(billDrawer)" color="primary" @click="fromBillDrawer(openRefund)">登记退款</UButton>
        <UButton v-if="billDrawer && canPay(billDrawer)" color="primary" @click="fromBillDrawer((row) => openPay(row.id))">收款</UButton>
      </template>
    </DialogPanel>

    <PaymentDrawer v-model="payVisible" :bill-id="payTarget" :next-bill-id="payNextId" @success="refreshAll" @next="openPay" @reopen="openPay" />
    <ReceiptShareDialog v-model="receiptVisible" :code="receiptCode" :hint="receiptHint" :manageable="isAdmin" :managing="receiptManaging" @revoke="revokeCurrentReceipt" @reissue="reissueCurrentReceipt" />

    <DialogPanel v-model="genVisible" title="生成月度账单" description="给这个账期在租的合同出账单。已经出过的不会重复出。" :busy="generating" width="32rem">
      <UFormField v-if="!genResult" label="账期" name="gen-period" :error="genPeriodError || undefined"><PeriodInput v-model="genPeriod" aria-label="生成账期" /></UFormField>
      <!-- 结果留在弹窗里看清楚，跳过了哪几份、为什么，不靠一条 5 秒就消失的提示 -->
      <div v-else class="gen-result arrive" role="status" data-test="gen-result">
        <p class="gen-result-lead">{{ genResult.created ? `${genResult.period} 新出了 ${genResult.created} 张账单` : `${genResult.period} 的账单之前都出过了，这次没有新出` }}</p>
        <template v-if="genResult.skipped.length">
          <p class="gen-result-warn">有 {{ genResult.skipped.length }} 份合同没出账，请核对它们的租金或读数：</p>
          <ul class="gen-result-list">
            <li v-for="item in genResult.skipped" :key="item.lease_no || item.reason"><span class="num">{{ item.lease_no || '合同' }}</span> · {{ item.reason || '已跳过' }}</li>
          </ul>
        </template>
      </div>
      <template #footer>
        <UButton v-if="genResult" color="primary" @click="genVisible = false">看这个月的账单</UButton>
        <template v-else>
          <UButton color="neutral" variant="outline" :disabled="generating" @click="genVisible = false">取消</UButton>
          <UButton color="primary" :loading="generating" @click="doGenerate">生成账单</UButton>
        </template>
      </template>
    </DialogPanel>

    <DialogPanel v-model="ordinaryRefundVisible" title="退款" description="把这张单上收过的钱退一部分或全部给租客。原来的收款记录会留着，方便以后对账。" :busy="ordinaryRefunding || ordinaryRefundLoading" :dirty="ordinaryRefundDirty" width="42rem">
      <div v-if="ordinaryRefundTarget" class="detail-list">
        <div class="detail-row"><span class="text-muted">账单</span><strong>{{ ordinaryRefundTarget.bill_no || '—' }} · {{ ordinaryRefundTarget.type_label || '—' }}</strong></div>
        <div class="detail-row"><span class="text-muted">当前已收</span><AmountValue :value="ordinaryRefundTarget.amount_received" strong /></div>
      </div>
      <p v-if="ordinaryRefundLoading" class="text-muted arrive">正在查这张单收过哪些钱…</p>
      <template v-else>
        <div v-if="!ordinaryRefundPaymentItems.length" class="empty-state compact"><strong>这张单没有能从这里退的钱</strong><span>已经退完、退租时抵了押金，或者查不清来源的收款，请到退租结算或押金退还里处理。</span></div>
        <div v-else class="form-grid arrive">
          <UFormField label="退哪一笔" name="ordinary-refund-payment" required>
            <p v-if="ordinaryRefundOnlyPayment" class="refund-only-payment" data-test="refund-only-payment">{{ ordinaryRefundOnlyPayment }}</p>
            <USelect v-else v-model="ordinaryRefundForm.payment_id" :items="ordinaryRefundPaymentItems" value-key="value" :disabled="ordinaryRefunding" aria-label="退哪一笔收款" />
          </UFormField>
          <UFormField label="退多少（元）" name="ordinary-refund-amount" required :error="ordinaryRefundAmountError || undefined" :help="ordinaryRefundRemaining ? `最多 ${money(ordinaryRefundRemaining)}` : undefined">
            <UInputNumber ref="ordinaryRefundAmountInput" v-model="ordinaryRefundForm.amount" :min="0" :step="0.01" :step-snapping="false" :disabled="ordinaryRefunding" disable-wheel-change :increment="false" :decrement="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" />
          </UFormField>
          <UFormField label="退了以后" name="ordinary-refund-effect" required>
            <USelect v-model="ordinaryRefundForm.effect" :items="ordinaryRefundEffectItems" value-key="value" :disabled="ordinaryRefunding" aria-label="退了以后租客还要不要补交" />
          </UFormField>
          <UFormField label="退款方式" name="ordinary-refund-method" required>
            <USelect v-model="ordinaryRefundForm.pay_method" :items="payMethodItems" value-key="value" :disabled="ordinaryRefunding" aria-label="普通退款方式" />
          </UFormField>
          <UFormField label="备注（选填）" name="ordinary-refund-remark" class="form-grid-wide">
            <UInput v-model="ordinaryRefundForm.remark" :disabled="ordinaryRefunding" placeholder="例如：退还多收租金" />
          </UFormField>
        </div>
        <p v-if="ordinaryRefundPaymentItems.length && ordinaryRefundForm.effect === 'restore_due'" class="edit-hint">退完这张单又会显示「待收」，租客还要再交这笔钱（比如收错了金额要重收）。</p>
        <p v-else-if="ordinaryRefundPaymentItems.length && ordinaryRefundForm.effect === 'discount'" class="edit-hint">这张单的应收会减少同样的金额，租客不用再交（比如给的优惠）。费用明细里会多一行「退款减免」。</p>
      </template>
      <template #footer>
        <UButton color="neutral" variant="outline" :disabled="ordinaryRefunding" @click="ordinaryRefundVisible = false">取消</UButton>
        <UButton v-if="ordinaryRefundPaymentItems.length" color="primary" :loading="ordinaryRefunding" @click="submitOrdinaryRefund">退款</UButton>
      </template>
    </DialogPanel>

    <DialogPanel v-model="refundVisible" title="登记退款" description="押金已经退给租客后在这里记一笔。押金退还不算经营收入。" :busy="refunding" :dirty="refundDirty" width="32rem">
      <div class="detail-list">
        <div class="detail-row"><span class="text-muted">租客 / 房间</span><strong>{{ refundTarget?.tenant_name || '—' }} · {{ refundTarget?.courtyard_name || '—' }} · {{ refundTarget?.room_no || '—' }}</strong></div>
        <div class="detail-row"><span class="text-muted">待退金额</span><AmountValue :value="refundRemaining" tone="bad" strong /></div>
      </div>
      <div class="form-grid">
        <UFormField label="这次退了多少（元）" name="refund-amount" :error="refundAmountError || undefined"><UInputNumber ref="refundAmountInput" v-model="refundForm.amount" :min="0" :step="0.01" :step-snapping="false" disable-wheel-change :increment="false" :decrement="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" /></UFormField>
        <UFormField label="退款方式" name="refund-method"><USelect v-model="refundForm.pay_method" :items="payMethodItems" value-key="value" /></UFormField>
      </div>
      <template #footer>
        <UButton color="neutral" variant="outline" :disabled="refunding" @click="refundVisible = false">取消</UButton>
        <UButton color="primary" :loading="refunding" @click="submitRefund">登记退款</UButton>
      </template>
    </DialogPanel>

    <DialogPanel v-model="editVisible" :title="editIsRefund ? '调整押金退还单' : '调整账单'" :description="editDescription" :busy="editSaving" :dirty="editDirty" width="32rem">
      <div v-if="editTarget" class="detail-list">
        <div class="detail-row"><span class="text-muted">原{{ editIsRefund ? '应退' : '应收' }}</span><AmountValue :value="editTarget.amount_due" strong /></div>
        <div class="detail-row"><span class="text-muted">{{ editIsRefund ? '已退' : '已收' }}</span><AmountValue :value="editTarget.amount_received" tone="ok" /></div>
      </div>
      <p v-if="editAmountLocked" class="edit-hint" data-test="edit-hint">{{ editTarget?.status === 'paid' ? '这张单已经收清，金额不能再改。' : '押金和押金退还单的金额只有管理员能改，需要改请找管理员。' }}</p>
      <p v-else-if="editIsRefund" class="edit-hint warning" data-test="edit-hint">改低的差额将生成一张「退租后追加扣款」并计入收入（从押金里扣），改成 0 即全部扣下；改高不能超过退租结算算出的应退额，也不能低于已退金额。押金退还单不能作废。</p>
      <p v-else-if="editReceived > 0" class="edit-hint" data-test="edit-hint">已收 {{ money(editReceived) }}，新应收不能低于已收；等于已收即结清（抹零）。</p>
      <div class="form-grid">
        <UFormField :label="editIsRefund ? '应退金额' : '应收金额'" name="edit-amount" :error="editAmountError || undefined"><UInputNumber ref="editAmountInput" v-model="editForm.amount_due" :disabled="editAmountLocked" :min="0" :step="0.01" :step-snapping="false" disable-wheel-change :increment="false" :decrement="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" /></UFormField>
        <UFormField label="应缴日" name="edit-due-date"><UInput v-model="editForm.due_date" type="date" /></UFormField>
        <UFormField label="备注" name="edit-remark"><UInput v-model="editForm.remark" /></UFormField>
      </div>
      <template #footer>
        <UButton color="neutral" variant="outline" :disabled="editSaving" @click="editVisible = false">取消</UButton>
        <UButton color="primary" :loading="editSaving" @click="saveEdit">保存调整</UButton>
      </template>
    </DialogPanel>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { listBills, getPeriodSummary, generateBills, voidBill, exportBills } from '../api'
import { money, normalizePeriod, periodStr, billOverpaid, billRemaining, overpaidNote, BILL_STATUS, BILL_TYPE, SEMANTIC, manualPayMethodItems } from '../utils/format'
import { courtyardOptions } from '../utils/options'
import { queryId } from '../utils/routeQuery'
import { pinLeaving, sharedElementTransition } from '../utils/motion'
import { saveBlob } from '../utils/download'
import { useListPage } from '../composables/useListPage'
import { useBillEdit } from '../composables/useBillEdit'
import { useDepositRefund } from '../composables/useDepositRefund'
import { useOrdinaryRefund } from '../composables/useOrdinaryRefund'
import { useReceiptShare } from '../composables/useReceiptShare'
import { useUserStore } from '../stores/user'
import { useMetaStore } from '../stores/meta'
import PaymentDrawer from '../components/PaymentDrawer.vue'
import ReceiptShareDialog from '../components/ReceiptShareDialog.vue'
import PageHeader from '../components/ui/PageHeader.vue'
import DataTable from '../components/ui/DataTable.vue'
import DialogPanel from '../components/ui/DialogPanel.vue'
import ListPagination from '../components/ui/ListPagination.vue'
import FilterTabs from '../components/ui/FilterTabs.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import ChargeBreakdown from '../components/ui/ChargeBreakdown.vue'
import StatusBadge from '../components/ui/StatusBadge.vue'
import RoomCode from '../components/ui/RoomCode.vue'
import LoadState from '../components/ui/LoadState.vue'
import PeriodInput from '../components/ui/PeriodInput.vue'
import { notify, confirmAction } from '../services/feedback'
import { onPlainEnter } from '../utils/keyboard'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const isAdmin = computed(() => userStore.isAdmin)
// 摆不摆按钮由后端说了算（会被拒的不摆）：作废看 can_void（bill_service._void_refusal），
// 普通退款看 can_refund（payment_service.refundable_receipts），都只给管理员
const canVoid = (row) => isAdmin.value && row?.can_void === true
const canPay = (row) => !!row && !row.is_refund && !['paid', 'voided'].includes(row.status)
const canRegisterRefund = (row) => isAdmin.value && !!row?.is_refund && !['paid', 'voided'].includes(row.status)

const meta = useMetaStore()
const courtyards = computed(() => meta.courtyards)
const courtyardItems = computed(() => courtyardOptions(courtyards.value, { all: true }))
// 押金抵扣只由退租结算产生，手工收款/退款下拉不提供
const payMethodItems = computed(() => manualPayMethodItems())

// syncRoute：筛选和页码写进地址栏，点进别处再返回、刷新，看到的还是这一批
const { items, total, summary, loading, loaded, error, appliedQuery, query, load, reload, isOwnRouteWrite } = useListPage(listBills, {
  syncRoute: true,
  status: route.query.status || '',
  period: route.query.period || '',
  courtyard_id: queryId(route.query.courtyard_id),
  room_id: queryId(route.query.room_id),
  lease_id: queryId(route.query.lease_id),
  keyword: route.query.keyword || '',
})
function resetFilters() {
  clearTimeout(searchTimer)
  Object.assign(query, { status: '', period: '', courtyard_id: null, room_id: null, lease_id: null, keyword: '' })
  mobileFiltersOpen.value = false
  reload()
}
const hasFilters = computed(() => !!(query.status || query.period || query.courtyard_id || query.room_id || query.lease_id || query.keyword))

// 输入即搜：停手 300ms 再查，不用找「查询」按钮；回车立刻查
let searchTimer = null
const searchNow = () => { clearTimeout(searchTimer); return reload() }
watch(() => query.keyword, (value) => {
  clearTimeout(searchTimer)
  if ((value || '') === (appliedQuery.value?.keyword || '')) return
  searchTimer = setTimeout(reload, 300)
})

// Tab 徽标数量（来自后端 status_counts；无数据时显示空白）
const tabCount = (key) => {
  const c = summary.value.status_counts?.[key]
  return c == null ? undefined : c
}

// 状态与类型的中文标签都取自后端 meta（applyEnums 覆盖后的常量），不在页面另写一份
const billTabs = computed(() => [
  { label: '全部', value: '', count: tabCount('') },
  { label: BILL_STATUS.unpaid.label, value: 'unpaid', count: tabCount('unpaid') },
  { label: BILL_STATUS.overdue.label, value: 'overdue', count: tabCount('overdue'), color: SEMANTIC.danger },
  { label: BILL_STATUS.partial.label, value: 'partial', count: tabCount('partial') },
  { label: BILL_STATUS.paid.label, value: 'paid', count: tabCount('paid'), color: SEMANTIC.success },
  { label: BILL_STATUS.voided.label, value: 'voided', count: tabCount('voided'), color: SEMANTIC.muted },
  { label: BILL_TYPE.deposit_refund, value: 'refund', count: tabCount('refund'), color: SEMANTIC.warning },
  // 只看还没退完的押金退还单：与工作台「待退押金」、押金台账「待退」同一批单
  { label: '待退押金', value: 'refund_pending', count: tabCount('refund_pending'), color: SEMANTIC.warning },
])

const COMMON_MOBILE_STATUSES = new Set(['', 'unpaid', 'overdue', 'partial', 'paid'])
const mobileBillTabs = computed(() => {
  const tabs = billTabs.value.filter((tab) => COMMON_MOBILE_STATUSES.has(tab.value))
  if (!COMMON_MOBILE_STATUSES.has(query.status)) {
    const selected = billTabs.value.find((tab) => tab.value === query.status)
    if (selected) tabs.push(selected)
  }
  return tabs
})
const statusItems = computed(() => billTabs.value.map(({ label, value }) => ({ label, value })))

// 从房间详情跳来时带 room_id：页面上没有房间下拉，筛选条件必须看得见、能清除
const roomFilterLabel = computed(() => items.value.find((row) => row.room_id === query.room_id)?.room_no || `编号 ${query.room_id}`)
const clearRoomFilter = () => {
  query.room_id = null
  reload()
}

const appliedStatus = computed(() => appliedQuery.value ? (appliedQuery.value.status || '') : query.status)
const isRefundTab = computed(() => ['refund', 'refund_pending'].includes(appliedStatus.value))
// 数据条说清楚统计的是哪一段：没选账期时是全部账期的合计，别让人当成「本月」读。
// 押金不进这三格（负债不是收入，ADR-0005），收取 / 退还写在下面那行说明里；
// 「在手押金」的口径归 deposit_settlement，看统计报表的押金台账，这里不自己减一个数出来
const kpiScope = computed(() => (appliedQuery.value?.period ? appliedQuery.value.period : '全部账期'))
const billKpis = computed(() => [
  { label: `${isRefundTab.value ? '应退金额' : '经营应收'} · ${kpiScope.value}`, value: summary.value[isRefundTab.value ? 'refund_due' : 'income_due'], tone: 'default' },
  { label: isRefundTab.value ? '已退金额' : '经营已收', value: summary.value[isRefundTab.value ? 'refund_received' : 'income_received'], tone: 'default' },
  { label: isRefundTab.value ? '待退金额' : '经营待收', value: summary.value[isRefundTab.value ? 'refund_remaining' : 'income_remaining'], tone: appliedStatus.value === 'overdue' ? 'bad' : 'default' },
])

const billColumns = [
  { key: 'room', label: '院落 / 房间 / 租客 / 单据号', width: '15rem', sticky: 'start' },
  { key: 'type', label: '类型', width: '6rem' },
  { key: 'period', label: '账期', width: '6rem' },
  { key: 'charges', label: '费用明细', width: '7rem' },
  { key: 'due', label: '应收 / 应退', align: 'right', width: '8rem' },
  { key: 'received', label: '已收 / 已退', align: 'right', width: '8rem' },
  { key: 'remaining', label: '待收 / 待退', align: 'right', width: '8rem' },
  { key: 'dueDate', label: '应缴日', width: '8rem' },
  { key: 'status', label: '状态', width: '7rem' },
  { key: 'actions', label: '操作', width: '11rem', sticky: 'end' },
]

// 费用构成由后端 bill_presentation.charge_lines 提供。列表只展示原始行项目，
// 不从 amount_due 或 detail 重新推导账务金额。
const chargeLinesOf = (row) => (Array.isArray(row?.charge_lines) ? row.charge_lines : [])
const remainingTone = (row) => billRemaining(row) <= 0 ? 'muted' : row.effective_status === 'overdue' ? 'bad' : 'default'
// 抽屉只存账单 id，内容从当前列表里取：收款、调整后列表刷新，抽屉里不会留一份旧金额
const billDrawerId = ref(null)
const billDrawer = computed(() => items.value.find((row) => row.id === billDrawerId.value) || null)
const billDrawerVisible = computed({
  get: () => billDrawer.value !== null,
  set: (open) => { if (!open) billDrawerId.value = null },
})
// source 是被点的那一行（表格才有）：房号和金额从行里移到抽屉里
const openBillDrawer = (row, source) => sharedElementTransition(source, () => { billDrawerId.value = row.id })
// 从抽屉里收款 / 调整：先收起抽屉再开下一个浮层，两个浮层不叠在一起
const fromBillDrawer = (action) => {
  const row = billDrawer.value
  billDrawerId.value = null
  if (row) action(row)
}
// 手机卡片里费用明细仍在卡片内展开（卡片本来就是纵向的，展开不破坏对齐）
const expandedBills = reactive(new Set())
const chargeExpanded = (id) => expandedBills.has(id)
const toggleChargeDetails = (id) => {
  if (expandedBills.has(id)) expandedBills.delete(id)
  else expandedBills.add(id)
}

const mobileFiltersOpen = ref(false)
const mobileHiddenFilterCount = computed(() => {
  let count = 0
  if (!COMMON_MOBILE_STATUSES.has(query.status)) count += 1
  if (query.courtyard_id) count += 1
  if (query.room_id) count += 1
  if (query.keyword) count += 1
  return count
})
const mobileMoreVisible = computed(() => mobileFiltersOpen.value)
const toggleMobileFilters = () => { mobileFiltersOpen.value = !mobileFiltersOpen.value }
const filterCourtyardLabel = (id) => {
  const current = courtyards.value?.find((courtyard) => courtyard.id === id)
  return current?.name || `院落 ${id}`
}
const filterStatusLabel = (status) => billTabs.value.find((tab) => tab.value === status)?.label || status
const mobileActiveFilters = computed(() => {
  const applied = appliedQuery.value
  if (!applied) return []
  const filters = []
  if (applied.period) filters.push({ key: 'period', name: '账期筛选', label: `账期 ${applied.period}` })
  if (applied.status) filters.push({ key: 'status', name: '状态筛选', label: `状态 ${filterStatusLabel(applied.status)}` })
  if (applied.courtyard_id) filters.push({ key: 'courtyard_id', name: '院落筛选', label: filterCourtyardLabel(applied.courtyard_id) })
  if (applied.room_id) filters.push({ key: 'room_id', name: '房间筛选', label: `房间 ${items.value.find((row) => row.room_id === applied.room_id)?.room_no || `编号 ${applied.room_id}`}` })
  if (applied.keyword) filters.push({ key: 'keyword', name: '搜索条件', label: `搜索 ${applied.keyword}` })
  return filters
})
const clearMobileFilter = (key) => {
  if (key === 'status' || key === 'period' || key === 'keyword') query[key] = ''
  else query[key] = null
  reload()
}

const payVisible = ref(false)
const payTarget = ref(null)
const payNextId = ref(null)
const nextPayableId = (id) => {
  const index = items.value.findIndex(row => row.id === id)
  if (index < 0) return null
  return items.value.slice(index + 1).find(row => !row.is_refund && !['paid', 'voided'].includes(row.status))?.id ?? null
}
const openPay = (id) => { payTarget.value = id; payNextId.value = nextPayableId(id); payVisible.value = true }
watch(items, () => {
  if (payVisible.value && payTarget.value) payNextId.value = nextPayableId(payTarget.value)
})
// 从抄表页回来（pay_bill_id）直接打开那张单的收款；打开后就从地址栏拿掉，
// 否则按返回、刷新、切回来会对一张已经收清的单再弹一次
watch(() => route.query.pay_bill_id, (value) => {
  const id = queryId(value)
  if (!id) return
  openPay(id)
  const { pay_bill_id: _drop, ...rest } = route.query
  router?.replace?.({ query: rest })?.catch?.(() => {})
}, { immediate: true })

// 「更多」里放会让钱往外走或丢掉账单的操作，常用按钮旁边不放
const moreItems = (row) => {
  const list = []
  if (canOrdinaryRefund(row)) list.push({ label: '退款', icon: 'i-lucide-undo-2', onSelect: () => openOrdinaryRefund(row) })
  if (canVoid(row)) list.push({ label: '作废', icon: 'i-lucide-ban', color: 'error', onSelect: () => remove(row) })
  return list
}

const billNoCopying = reactive(new Set())
const pageActive = ref(true)
const copyText = async (value) => {
  if (!value) return false
  if (typeof navigator !== 'undefined' && typeof navigator.clipboard?.writeText === 'function') {
    try {
      await navigator.clipboard.writeText(value)
      return true
    } catch {
      // 继续尝试兼容旧浏览器的选择复制，不把失败的 Promise 当成成功。
    }
  }
  if (typeof document === 'undefined' || typeof document.execCommand !== 'function') return false
  const textarea = document.createElement('textarea')
  textarea.value = value
  textarea.setAttribute('readonly', '')
  textarea.style.position = 'fixed'
  textarea.style.opacity = '0'
  document.body?.appendChild(textarea)
  textarea.select()
  let copied = false
  try { copied = document.execCommand('copy') === true } catch { copied = false }
  textarea.remove()
  return copied
}
const billNoCopyingFor = (id) => billNoCopying.has(id)
// 复制成功：那一行的复制图标换成画出来的勾，停一会儿换回来——看得出复制的是哪一张（剪贴板几乎瞬间完成，
// 以前的 loading 只闪一帧转圈，读起来像抖了一下）
const billNoCopied = reactive(new Set())
const billNoCopiedFor = (id) => billNoCopied.has(id)
const flashCopied = (id) => { billNoCopied.add(id); setTimeout(() => billNoCopied.delete(id), 1600) }
const copyBillNo = async (row) => {
  if (!row?.bill_no || billNoCopying.has(row.id)) return
  billNoCopying.add(row.id)
  try {
    if (await copyText(row.bill_no)) { notify.success('单据号已复制'); flashCopied(row.id) }
    else notify.warning('复制失败，请手动选择单据号复制')
  } finally {
    billNoCopying.delete(row.id)
  }
}

// 收据分享、普通退款、押金退还、调整各是一段独立流程，状态与提交逻辑在各自的组合函数里
// （composables/useReceiptShare、useOrdinaryRefund、useDepositRefund、useBillEdit），本页只接线。
const {
  receiptVisible, receiptCode, receiptHint, receiptManaging, receiptCodeFor, canShare, receiptBusy,
  shareReceipt, sharePaymentReceipt, revokeCurrentReceipt, reissueCurrentReceipt, disposeReceipts,
} = useReceiptShare({ isAdmin, pageActive })

// 收付、调整、生成之后列表和月柱一起刷新：月柱里的绿色要跟着长
const refreshAll = () => { load(); loadPeriodSummary() }

const {
  ordinaryRefundVisible, ordinaryRefundLoading, ordinaryRefunding, ordinaryRefundTarget, ordinaryRefundDetail,
  ordinaryRefundForm, ordinaryRefundEffectItems, canOrdinaryRefund, ordinaryRefundPaymentItems, ordinaryRefundOnlyPayment,
  ordinaryRefundPayment, ordinaryRefundRemaining, selectOrdinaryRefundPayment, ordinaryRefundAmountError, ordinaryRefundAmountInput,
  ordinaryRefundDirty, openOrdinaryRefund, submitOrdinaryRefund,
} = useOrdinaryRefund({ isAdmin, onDone: refreshAll })

const {
  refundVisible, refunding, refundTarget, refundForm, refundRemaining, refundAmountError, refundAmountInput, refundDirty,
  openRefund, submitRefund,
} = useDepositRefund({
  isAdmin,
  onDone: refreshAll,
  // 退押金正是租客最需要凭证的时候：登记完直接给退款收据
  onRefunded: ({ billId, paymentId }) => sharePaymentReceipt({ billId, paymentId, billNo: items.value.find((row) => row.id === billId)?.bill_no }),
})

const genVisible = ref(false)
const genPeriod = ref(periodStr())
const genPeriodError = ref('')
const genResult = ref(null)
const generating = ref(false)
const openGenerate = () => {
  genResult.value = null
  genPeriodError.value = ''
  genPeriod.value = query.period || periodStr()
  genVisible.value = true
}
watch(genPeriod, () => { genPeriodError.value = '' })
const doGenerate = async () => {
  if (generating.value) return
  const period = normalizePeriod(genPeriod.value)
  if (!period) { genPeriodError.value = '请写年和月，例如 2026-09，或点右边的日历选'; return }
  generating.value = true
  try {
    const r = await generateBills(period)
    // 单份合同应收超过金额上限时后端跳过它、不整批回滚（U-11）：跳过了谁、为什么留在弹窗里看
    const skipped = Array.isArray(r?.skipped) ? r.skipped : []
    genResult.value = { period, created: Number(r?.created_count || 0), skipped }
    if (genResult.value.created) notify.success(`已生成 ${genResult.value.created} 张账单`)
    query.period = period
    reload()
    loadPeriodSummary()
  } finally { generating.value = false }
}

const {
  editVisible, editSaving, editTarget, editForm, canEdit, canEditAmount, editAmountLocked,
  editIsRefund, editReceived, editDescription, editAmountError, editAmountInput, editDirty, openEdit, saveEdit,
} = useBillEdit({ isAdmin, onDone: refreshAll })

const remove = async (row) => {
  const confirmed = await confirmAction(`作废 ${row.bill_no}（${row.room_no || '—'} · ${row.type_label || '账单'} ${money(row.amount_due)}）后不能恢复，这笔钱也不会再算作待收。确定作废吗？`, {
    title: '作废账单',
    confirmLabel: '作废',
    cancelLabel: '不作废了',
    tone: 'danger',
  })
  if (!confirmed) return
  await voidBill(row.id)
  notify.success(`已作废 ${row.bill_no}`)
  refreshAll()
}

const exporting = ref(false)
const canExport = computed(() => loaded.value && !loading.value && !error.value && !!appliedQuery.value)
const exportExcel = async () => {
  if (exporting.value || !canExport.value) return
  exporting.value = true
  try {
    // 导出只复用最近一次成功列表请求的筛选快照，避免未按下查询的输入改变导出范围。
    const applied = appliedQuery.value || {}
    const params = Object.fromEntries(Object.entries(applied).filter(([key, value]) => !['page', 'page_size'].includes(key) && value !== null && value !== ''))
    const { blob, totalCount, exportedCount } = await exportBills(params)
    saveBlob(blob, `账单_${applied.period || periodStr()}.xlsx`)
    // 导出有 5000 条上限，被截断时文件只是「前一部分」：不提示用户会当成全量去对账。
    // 两个计数都是 0 说明后端没回这个头（旧版本），不提示。
    if (exportedCount > 0 && exportedCount < totalCount) {
      notify.warning(`已导出 ${exportedCount} 条，共 ${totalCount} 条，请缩小筛选范围后分批导出`)
    }
  } finally {
    exporting.value = false
  }
}

const periodSummary = ref([])
const currentPeriod = periodStr()
const chartOpen = ref(false)
// 开头那几个还没有任何账的月份不画：一排空位只会把有数的柱子挤窄。
// 只裁开头——中间断掉的月份照常留空，那是真实的「这个月没出账」。
// 当前选中的账期即使在裁掉的范围里也保留，免得点过去后柱子消失。
const chartPeriods = computed(() => {
  const list = periodSummary.value
  const hasData = (item) => (Number(item.due) || 0) > 0 || (Number(item.received) || 0) > 0
  let start = list.findIndex(hasData)
  if (start === -1) return []
  const active = list.findIndex((item) => item.period === (query.period || currentPeriod))
  if (active !== -1) start = Math.min(start, active)
  return list.slice(start)
})
// 柱高默认按线性刻度：柱子从 0 起，高矮之比就是应收之比，涨了多少一眼看得出。
// 只有出现离群账期时才换对数刻度——真实数据里 9、10 两个账期是 1.5 亿 / 1.0 亿，
// 前面十个月是 0 ~ 4.8 万：线性下 1.5 亿那根占满全高，其余十根被压成 0.3%，图上只剩两根柱。
// 判定：最小的非零应收不到最大的 1/10（线性下那根矮于 10%，几乎看不见）。
// 绝对值在 tooltip 里给。
const LOG_SCALE_RATIO = 10
const summaryDues = computed(() => periodSummary.value.map((item) => Number(item.due) || 0).filter((due) => due > 0))
const summaryMaxDue = computed(() => Math.max(0, ...summaryDues.value))
const logScale = computed(() => summaryDues.value.length > 0 && Math.min(...summaryDues.value) * LOG_SCALE_RATIO < summaryMaxDue.value)
const barHeight = (item) => {
  const due = Number(item.due) || 0
  const max = summaryMaxDue.value
  if (!due || !max) return '0%'
  const ratio = logScale.value ? Math.log1p(due) / Math.log1p(max) : due / max
  return Math.round(ratio * 100) + '%'
}
// 填充高度直接用后端给的已收，不在前端再封一次顶。
// 封顶实收的唯一所有者是后端 services/income.capped_received，
// 后端已逐单封好（received ≤ due 恒成立），前端再套一层 Math.min 就是重推规则（ADR-0008）：
// 后端哪天改口径，这里会静默按旧规则截断，和报表页分叉。
// 前端只负责「负数不画成负高度」这一件事。
const fillHeight = (item) => {
  const due = Number(item.due) || 0
  if (!due) return '0%'
  const received = Math.max(Number(item.received) || 0, 0)
  return Math.round((received / due) * 100) + '%'
}
// 再点一下已选中的那根柱子，回到全部账期
function pickPeriod(period) {
  query.period = query.period === period ? '' : period
  reload()
}
async function loadPeriodSummary() {
  try {
    const res = await getPeriodSummary({ months: 12 })
    periodSummary.value = Array.isArray(res) ? res : []
  } catch (e) {
    // 静默失败会让月柱悄悄消失，而页面上没有任何解释——看起来像「这个月没有账」。
    // 记一行，排查时能看出是接口挂了还是真没数据。
    periodSummary.value = []
    console.warn('[bills] 账期汇总加载失败', e)
  }
}

onMounted(() => meta.ensure())
onMounted(loadPeriodSummary)
onBeforeUnmount(() => {
  pageActive.value = false
  clearTimeout(searchTimer)
  disposeReceipts()
  billNoCopying.clear()
})
// 地址栏变了（命令面板、别的页面跳进来）才按它重查；列表自己把筛选写回地址栏时值相同，不重查、不回第一页
watch(() => route.query, (params) => {
  // 列表自己刚写进地址栏的（syncRoute）不当成新的跳转：人可能还在接着打字
  if (isOwnRouteWrite(params)) return
  const next = {
    status: params.status || '',
    period: params.period || '',
    courtyard_id: queryId(params.courtyard_id),
    room_id: queryId(params.room_id),
    lease_id: queryId(params.lease_id),
    keyword: params.keyword || '',
  }
  const page = Number(params.page) || 1
  const same = Object.entries(next).every(([key, value]) => (query[key] ?? '') === (value ?? '')) && Number(query.page) === page
  if (same) return
  Object.assign(query, next)
  if (page !== 1) {
    query.page = page
    load()
  } else reload()
})
</script>

<style scoped>
.month-bars { margin: var(--sp-0) var(--sp-0) var(--sp-2); padding: var(--sp-2) var(--sp-25) var(--sp-15); border: 1px solid var(--line); border-radius: var(--radius); background: var(--card); }
/* 标题不拆词：窄屏放不下时让右边那句说明掉到下一行，不是把「账期应收」折成两行 */
.month-bars-head { display: flex; align-items: baseline; justify-content: space-between; flex-wrap: wrap; gap: var(--sp-05) var(--sp-15); margin-bottom: var(--sp-1); }
.month-bars-head h2 { font-size: var(--fs-section); font-weight: 650; letter-spacing: -.015em; white-space: nowrap; }
.month-bars-head p { font-size: var(--fs-2xs); color: var(--text-muted); }
/* 列数由模板按返回的账期数内联设置（repeat(N, …)），这里不再写死 12：
   写死一份等于留一条会退回旧行为的路。 */
/* 月柱的样子：一根细的圆头柱，浅色是应收、品牌绿是已收（DESIGN「目标 vs 实际」：浅的画目标、深的画实际）。
   柱宽封顶 36px、居中在自己那一列里：账期少的时候不铺成一排墙。
   列之间不留缝，底线才连得起来；悬停只亮柱子，不给整列铺一块灰底。 */
.mb-row { display: grid; align-items: stretch; height: 112px; }
.mb-col { display: flex; flex-direction: column; min-width: 0; height: 100%; padding: var(--sp-0) var(--sp-05); border: 0; background: transparent; cursor: pointer; }
.mb-plot { display: flex; flex: 1; align-items: flex-end; justify-content: center; min-height: 0; border-bottom: 1px solid var(--line); }
/* 月柱：第一次从底往上长出来；之后收了款、调了账，绿色按新数长上去（叶子元素，只重排自己） */
.mb-row { animation: app-draw-y var(--dur-draw) var(--ease-out) both; }
.mb-stack, .mb-fill { transition: height var(--dur-draw) var(--ease-out); }
.mb-stack { display: flex; flex-direction: column-reverse; width: clamp(10px, 56%, 36px); border-radius: var(--radius-xs) var(--radius-xs) 0 0; background: var(--primary-soft); overflow: hidden; transition: height var(--dur-draw) var(--ease-out), opacity var(--dur-fast) var(--ease-out); }
.mb-fill { display: block; width: 100%; background: var(--primary); }
/* 选中一个月：其余几根退成背景，不再给选中那根套一圈黑框 */
.mb-row:has(.is-active) .mb-col:not(.is-active) .mb-stack { opacity: .38; }
@media (hover: hover) {
  .mb-row:has(.is-active) .mb-col:not(.is-active):hover .mb-stack { opacity: .7; }
  .mb-col:hover .mb-label { color: var(--text-title); }
}
.mb-label { margin-top: var(--sp-05); font-size: var(--fs-2xs); color: var(--text-muted); text-align: center; font-variant-numeric: tabular-nums; }
.mb-col.is-active .mb-label { color: var(--text-title); font-weight: 650; }
/* 图例：一小块色标贴着字 */
.month-bars-head p { display: inline-flex; align-items: center; gap: var(--sp-05); }
.mb-key { display: inline-block; width: 8px; height: 8px; border-radius: 2px; /* token-ok: 8px 色标的圆角 */ }
.mb-key.is-due { background: var(--primary-soft); }
.mb-key.is-received { margin-left: var(--sp-05); background: var(--primary); }
.mb-toggle { display: none; }
@media (max-width: 767px) {
  .month-bars-head { align-items: center; }
  .mb-toggle { display: inline-flex; order: 2; margin-left: auto; }
  .month-bars-head p { order: 3; flex-basis: 100%; }
  .month-bars:not(.is-open) .month-bars-head { margin-bottom: var(--sp-0); }
  .month-bars:not(.is-open) .month-bars-head p,
  .month-bars:not(.is-open) .mb-row { display: none; }
  .month-bars { padding: var(--sp-15) var(--sp-2); }
}
</style>
<style scoped>
.bills-header { flex-wrap: wrap; gap: var(--sp-1) var(--sp-2); margin-bottom: var(--sp-15); }
.bills-status-tabs { margin-bottom: var(--sp-1); }
.bill-overview { margin-bottom: var(--sp-15); }
.bill-filter-panel { display: grid; gap: var(--sp-1); margin-bottom: var(--sp-15); padding: var(--sp-1) var(--sp-15); background: var(--fill); border-radius: var(--radius-control); }
.bills-filters { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(12rem, 100%), 1fr)); align-items: center; margin-bottom: 0; }
.bills-filters > * { min-width: 0; }
.bill-filter-actions { align-self: end; }
/* 数据条的外观全部跟全局 .stat-strip：这里只收一下它与下面那行说明的间距 */
.bill-stats { margin-bottom: var(--sp-1); }
.bill-income-note { display: flex; align-items: center; gap: var(--sp-1); margin: 0; color: var(--text-muted); font-size: var(--fs-xs); }
.bill-identity { display: grid; gap: var(--sp-05); min-width: 0; }
.bill-location { display: flex; align-items: center; flex-wrap: wrap; gap: var(--sp-05) var(--sp-1); min-width: 0; }
.bill-courtyard { max-width: 10rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bill-tenant { max-width: 8rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bill-number { display: flex; align-items: center; gap: var(--sp-05); min-width: 0; color: var(--text-secondary); font-size: var(--fs-xs); }
.bill-number .num { min-width: 0; overflow-wrap: anywhere; word-break: break-word; }
.bill-card-details :deep(.charge-breakdown) { width: min(18rem, 100%); padding: var(--sp-05) var(--sp-1); border: 1px solid var(--line); border-radius: var(--radius-control); background: var(--fill); }
.bill-card-details :deep(.panel-title) { margin: 0 0 var(--sp-05); font-size: var(--fs-xs); }
.bill-card-details :deep(.charge-row) { display: flex; justify-content: space-between; gap: var(--sp-1); padding: var(--sp-05) 0; font-size: var(--fs-xs); }
.bill-card-details :deep(.charge-row + .charge-row) { border-top: 1px solid var(--line); }
.table-actions { display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: var(--sp-05); }
.list-footer { margin-top: var(--sp-2); }
.bill-card-meta { display: flex; align-items: center; gap: var(--sp-1); margin-top: var(--sp-1); }
.bill-card-amounts { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(10rem, 100%), 1fr)); gap: 0; margin: var(--sp-1) 0; padding: var(--sp-05); background: var(--fill); border-radius: var(--radius-control); }
.bill-card-amounts .cell {
  min-width: 0;
  background: transparent;
  padding: var(--sp-05) var(--sp-1);
  display: flex;
  flex-direction: column;
  gap: var(--sp-05);
}
.bill-card-amounts .k { font-size:var(--fs-2xs); color: var(--text-muted); }
.bill-card-foot { flex-wrap: wrap; }
.overpaid-note { margin: 0; color: var(--text-muted); font-size: var(--fs-2xs); line-height: 1.4; white-space: normal; text-align: right; }
p.overpaid-note { text-align: left; }
.bill-card-details { display: grid; justify-items: start; gap: var(--sp-05); margin-bottom: var(--sp-1); }
.mobile-filter-toolbar { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-1); }
.mobile-more-filters { margin-bottom: var(--sp-1); }
.mobile-active-filters { display: flex; flex-wrap: wrap; gap: var(--sp-05); }
.active-filter-chip { display: inline-flex; align-items: center; gap: var(--sp-05); min-width: 0; max-width: 100%; padding: var(--sp-05) var(--sp-05) var(--sp-05) var(--sp-1); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--card); color: var(--text-secondary); font-size: var(--fs-xs); }
.active-filter-chip :deep(button) { flex: 0 0 auto; min-height: max(var(--control-height), 44px); min-width: max(var(--control-height), 44px); padding: var(--sp-05); }
.edit-hint { margin: 0 0 var(--sp-15); padding: var(--sp-1) var(--sp-15); border: 1px solid var(--info-border); border-radius: var(--radius-control); background: var(--info-soft); color: var(--info); font-size: var(--fs-xs); line-height: 1.6; }
.edit-hint.warning { border-color: var(--warning-border); background: var(--warning-soft); color: var(--warning); }
.refund-only-payment { margin: 0; padding: var(--sp-1) 0; color: var(--text-title); font-size: var(--fs-sm); }
.gen-result { display: grid; gap: var(--sp-1); }
.gen-result p { margin: 0; }
.gen-result-lead { color: var(--text-title); font-size: var(--fs-lg); font-weight: 600; }
.gen-result-warn { color: var(--warning); font-size: var(--fs-sm); }
.gen-result-list { display: grid; gap: var(--sp-05); margin: 0; padding: var(--sp-1) var(--sp-15); border: 1px solid var(--warning-border); border-radius: var(--radius-control); background: var(--warning-soft); color: var(--text-body); font-size: var(--fs-sm); list-style: none; }
.bill-card-foot > .text-muted { white-space: normal; overflow-wrap: anywhere; }
@media (min-width: 768px) {
  .bills-header :deep(> div:first-child) { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--sp-05) var(--sp-2); }
  .bills-header :deep(p) { margin-top: 0; }
}
@media (max-width: 767px) {
  .bill-desktop-filters { display: none; }
  .bill-mobile-filters { display: grid !important; grid-template-columns: minmax(0, 1fr); gap: var(--sp-1); margin-bottom: var(--sp-15); }
  .bill-mobile-filters > * { min-width: 0; max-width: 100%; }
  .bill-number :deep(.app-button) { min-height: max(var(--control-height), 44px); min-width: max(var(--control-height), 44px); }
  .bill-location { align-items: flex-start; flex-direction: column; gap: var(--sp-05); }
  .bill-courtyard, .bill-tenant { max-width: min(16rem, 65vw); }
  .bills-filters { grid-template-columns: 1fr; }
  .list-footer { align-items: flex-start; flex-direction: column; }
}
@media (max-width: 430px) {
  .bill-card-amounts { grid-template-columns: 1fr; }
  .bill-card-amounts .cell { flex-direction: row; align-items: center; justify-content: space-between; gap: var(--sp-1); }
}
</style>
