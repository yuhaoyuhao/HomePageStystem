<template>
  <div class="page-card bills-page">
    <PageHeader class="bills-header" title="账单管理" description="按账期核对应收，逐笔登记收款">
      <template #actions>
        <UButton color="neutral" variant="outline" icon="i-lucide-download" :loading="exporting" :disabled="!canExport" @click="exportExcel">导出账单</UButton>
        <UButton v-if="isAdmin" color="primary" variant="solid" icon="i-lucide-sparkles" @click="genVisible = true">生成本月账单</UButton>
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
        <p>柱高是应收（对数刻度），绿色是已收 · 点一根切账期</p>
        <!-- 只在手机上出现：图占半屏会把账单列表挤到很下面，默认收起 -->
        <UButton class="mb-toggle" color="neutral" variant="ghost" size="sm" :trailing-icon="chartOpen ? 'i-lucide-chevron-up' : 'i-lucide-chevron-down'" :aria-expanded="chartOpen" @click="chartOpen = !chartOpen">{{ chartOpen ? '收起' : '展开' }}</UButton>
      </div>
      <div class="mb-row" :style="{ gridTemplateColumns: `repeat(${chartPeriods.length}, minmax(0, 1fr))` }">
        <button
          v-for="item in chartPeriods"
          :key="item.period"
          type="button"
          class="mb-col"
          :class="{ 'is-active': (query.period || currentPeriod) === item.period }"
          :title="`${item.period} · 应收 ${money(item.due)} · 账期实收 ${money(item.received)}`"
          @click="pickPeriod(item.period)"
        >
          <span class="mb-stack" :style="{ height: barHeight(item) }">
            <i class="mb-fill" :style="{ height: fillHeight(item) }" />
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
          <UFormField label="搜索账单" name="bill-keyword"><UInput v-model="query.keyword" class="w-full" icon="i-lucide-search" placeholder="房间 / 租客 / 单据号" aria-label="搜索账单" @keydown.enter="onPlainEnter($event, reload)" /></UFormField>
          <div class="actions bill-filter-actions"><UButton color="neutral" variant="ghost" @click="resetFilters">重置</UButton><UButton @click="reload">查询</UButton></div>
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
        <UButton v-if="mobileActiveFilters.length || pendingKeyword" color="neutral" variant="ghost" @click="resetFilters">重置</UButton>
      </div>
      <div v-if="mobileActiveFilters.length" class="mobile-active-filters" role="status" aria-label="已应用的账单筛选">
        <span v-for="filter in mobileActiveFilters" :key="filter.key" class="active-filter-chip">
          {{ filter.label }}
          <UButton color="neutral" variant="ghost" size="sm" icon="i-lucide-x" :aria-label="`清除${filter.name}`" @click="clearMobileFilter(filter.key)" />
        </span>
      </div>
      <div v-if="pendingKeyword" class="mobile-pending-filters" role="status" aria-label="待查询的账单筛选">
        <span>{{ pendingKeywordLabel }}</span>
        <UButton color="neutral" variant="ghost" size="sm" icon="i-lucide-x" aria-label="清除待查询搜索" @click="clearPendingKeyword" />
      </div>
      <div v-if="mobileMoreVisible" class="bill-filter-panel mobile-more-filters" role="group" aria-label="更多账单筛选条件">
        <UFormField label="状态" name="mobile-bill-status"><USelect v-model="query.status" :items="statusItems" value-key="value" aria-label="账单状态" @update:model-value="reload" /></UFormField>
        <UFormField label="院落" name="mobile-bill-courtyard"><USelect v-model="query.courtyard_id" :items="courtyardItems" value-key="value" placeholder="全部院落" aria-label="院落" @update:model-value="reload" /></UFormField>
        <UFormField label="搜索账单" name="mobile-bill-keyword"><UInput v-model="query.keyword" class="w-full" icon="i-lucide-search" placeholder="房间 / 租客 / 单据号" aria-label="搜索账单" @keydown.enter="onPlainEnter($event, reload)" /></UFormField>
        <div class="actions bill-filter-actions"><UButton color="neutral" variant="ghost" @click="resetFilters">重置</UButton><UButton @click="reload">查询</UButton></div>
      </div>
    </div>

    <div v-if="query.lease_id" class="active-filter" role="status" data-test="lease-filter">
      <span>仅显示当前合同 {{ items.find(row => row.lease_id === query.lease_id)?.lease_no || `编号 ${query.lease_id}` }} 的账单</span>
      <UButton color="neutral" variant="ghost" @click="clearMobileFilter('lease_id')">显示全部合同</UButton>
    </div>
    <LoadState v-if="error" :error="error" error-description="账单加载失败，请检查网络后重试" @retry="load" />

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
                <UButton color="neutral" variant="ghost" size="sm" icon="i-lucide-copy" :loading="billNoCopyingFor(row.id)" :disabled="billNoCopyingFor(row.id)" :aria-label="`复制单据号 ${row.bill_no}`" @click.stop="copyBillNo(row)" />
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
              <UButton v-if="isAdmin && row.is_refund && row.status !== 'paid' && row.status !== 'voided'" color="primary" variant="solid" size="sm" @click="openRefund(row)">登记退款</UButton>
              <UButton v-if="canOrdinaryRefund(row)" color="warning" variant="soft" size="sm" @click="openOrdinaryRefund(row)">退款</UButton>
              <UButton v-if="!row.is_refund && !['paid', 'voided'].includes(row.status)" :color="row.effective_status === 'overdue' ? 'primary' : 'neutral'" :variant="row.effective_status === 'overdue' ? 'solid' : 'soft'" size="sm" @click="openPay(row.id)">收款</UButton>
              <UButton v-if="canEdit(row)" color="neutral" variant="ghost" size="sm" @click="openEdit(row)">调整</UButton>
              <UButton v-if="canShare(row)" color="neutral" variant="ghost" size="sm" :loading="receiptBusy(row.id)" :disabled="receiptBusy(row.id)" @click="shareReceipt(row)">收据</UButton>
              <UButton v-if="isAdmin && receiptCodeFor(row.id)" color="neutral" variant="ghost" size="sm" :loading="receiptAdminBusy(row.id)" :disabled="receiptAdminBusy(row.id)" @click="revokeSharedReceipt(row)">撤销收据</UButton>
              <UButton v-if="isAdmin && reissueCodeFor(row.id)" color="neutral" variant="ghost" size="sm" :loading="receiptAdminBusy(row.id)" :disabled="receiptAdminBusy(row.id)" @click="reissueSharedReceipt(row)">重签收据</UButton>
              <template v-if="isAdmin">
                <UButton v-for="link in row.reversed_receipts" :key="link.code" color="error" variant="ghost" size="sm" :disabled="receiptAdminBusy(row.id)" @click="revokeReversedReceipt(row, link)">作废已撤销收款的收据 {{ link.voucher_no }}</UButton>
              </template>
              <UDropdownMenu v-if="canVoid(row)" :items="[[{ label: '作废', icon: 'i-lucide-ban', color: 'error', onSelect: () => remove(row) }]]" :content="{ align: 'end' }">
                <UButton color="neutral" variant="ghost" size="sm" icon="i-lucide-ellipsis" aria-label="账单更多操作">更多</UButton>
              </UDropdownMenu>
            </div>
          </template>
        </DataTable>
      </div>

      <div class="mobile-only stack-cards">
        <div v-if="!loaded || loading" class="stack-card stack-card-loading">正在加载账单…</div>
        <div v-for="row in items" v-else :key="row.id" class="stack-card">
          <div class="flex-between">
            <div class="bill-identity">
              <div class="bill-location"><span class="bill-courtyard text-muted">{{ row.courtyard_name || '—' }}</span><RoomCode :code="row.room_no" /><span class="text-muted bill-tenant">{{ row.tenant_name || '—' }}</span></div>
              <div v-if="row.bill_no" class="bill-number"><span class="num">{{ row.bill_no }}</span><UButton color="neutral" variant="ghost" size="sm" icon="i-lucide-copy" :loading="billNoCopyingFor(row.id)" :disabled="billNoCopyingFor(row.id)" :aria-label="`复制单据号 ${row.bill_no}`" @click.stop="copyBillNo(row)" /></div>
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
            <ChargeBreakdown v-if="chargeExpanded(row.id)" :lines="chargeLinesOf(row)" />
          </div>
          <div class="flex-between bill-card-foot">
            <span class="text-muted num">应缴 {{ row.due_date }}</span>
            <div class="table-actions">
              <UButton v-if="isAdmin && row.is_refund && row.status !== 'paid' && row.status !== 'voided'" color="primary" variant="solid" size="sm" @click="openRefund(row)">登记退款</UButton>
              <UButton v-if="canOrdinaryRefund(row)" color="warning" variant="soft" size="sm" @click="openOrdinaryRefund(row)">退款</UButton>
              <UButton v-if="!row.is_refund && !['paid', 'voided'].includes(row.status)" :color="row.effective_status === 'overdue' ? 'primary' : 'neutral'" :variant="row.effective_status === 'overdue' ? 'solid' : 'soft'" size="sm" @click="openPay(row.id)">收款</UButton>
              <UButton v-if="canEdit(row)" color="neutral" variant="ghost" size="sm" @click="openEdit(row)">调整</UButton>
              <UButton v-if="canShare(row)" color="neutral" variant="ghost" size="sm" :loading="receiptBusy(row.id)" :disabled="receiptBusy(row.id)" @click="shareReceipt(row)">收据</UButton>
              <UButton v-if="isAdmin && receiptCodeFor(row.id)" color="neutral" variant="ghost" size="sm" :loading="receiptAdminBusy(row.id)" :disabled="receiptAdminBusy(row.id)" @click="revokeSharedReceipt(row)">撤销收据</UButton>
              <UButton v-if="isAdmin && reissueCodeFor(row.id)" color="neutral" variant="ghost" size="sm" :loading="receiptAdminBusy(row.id)" :disabled="receiptAdminBusy(row.id)" @click="reissueSharedReceipt(row)">重签收据</UButton>
              <template v-if="isAdmin">
                <UButton v-for="link in row.reversed_receipts" :key="link.code" color="error" variant="ghost" size="sm" :disabled="receiptAdminBusy(row.id)" @click="revokeReversedReceipt(row, link)">作废已撤销收款的收据 {{ link.voucher_no }}</UButton>
              </template>
              <UDropdownMenu v-if="canVoid(row)" :items="[[{ label: '作废', icon: 'i-lucide-ban', color: 'error', onSelect: () => remove(row) }]]" :content="{ align: 'end' }">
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
        <UButton v-if="billDrawer && canEdit(billDrawer)" color="neutral" variant="outline" @click="fromBillDrawer(openEdit)">调整</UButton>
        <UButton v-if="billDrawer && !billDrawer.is_refund && !['paid', 'voided'].includes(billDrawer.status)" color="primary" @click="fromBillDrawer((row) => openPay(row.id))">收款</UButton>
      </template>
    </DialogPanel>

    <PaymentDrawer v-model="payVisible" :bill-id="payTarget" :next-bill-id="payNextId" @success="load" @next="openPay" />
    <ReceiptShareDialog v-model="receiptVisible" :code="receiptCode" />

    <DialogPanel v-model="genVisible" title="生成月度账单" description="按本账期为在租合同生成账单，已生成的账单不会重复出账。" :busy="generating" width="32rem">
      <UFormField label="账期" name="gen-period"><PeriodInput v-model="genPeriod" aria-label="生成账期" /></UFormField>
      <template #footer>
        <UButton color="neutral" variant="outline" :disabled="generating" @click="genVisible = false">取消</UButton>
        <UButton color="primary" :loading="generating" @click="doGenerate">生成账单</UButton>
      </template>
    </DialogPanel>

    <DialogPanel v-model="ordinaryRefundVisible" title="登记普通账单退款" description="退款必须选择原收款流水和处理方式，原流水与退款流水都会保留。" :busy="ordinaryRefunding || ordinaryRefundLoading" width="42rem">
      <div v-if="ordinaryRefundTarget" class="detail-list">
        <div class="detail-row"><span class="text-muted">账单</span><strong>{{ ordinaryRefundTarget.bill_no || '—' }} · {{ ordinaryRefundTarget.type_label || '—' }}</strong></div>
        <div class="detail-row"><span class="text-muted">当前已收</span><AmountValue :value="ordinaryRefundTarget.amount_received" strong /></div>
      </div>
      <p v-if="ordinaryRefundLoading" class="text-muted">正在读取可退款流水…</p>
      <template v-else>
        <div v-if="!ordinaryRefundPaymentItems.length" class="empty-state compact"><strong>没有可退款的原收款</strong><span>已退清、系统抵扣或来源无法核实的流水不能从这里退款。</span></div>
        <div v-else class="form-grid">
          <UFormField label="原收款流水" name="ordinary-refund-payment" required>
            <USelect v-model="ordinaryRefundForm.payment_id" :items="ordinaryRefundPaymentItems" value-key="value" :disabled="ordinaryRefunding" aria-label="原收款流水" />
          </UFormField>
          <UFormField label="本次退款（元）" name="ordinary-refund-amount" required>
            <UInputNumber v-model="ordinaryRefundForm.amount" :min="0" :max="ordinaryRefundRemaining" :step="0.01" :step-snapping="false" :disabled="ordinaryRefunding" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" />
          </UFormField>
          <UFormField label="退款后的账务处理" name="ordinary-refund-effect" required>
            <USelect v-model="ordinaryRefundForm.effect" :items="ordinaryRefundEffectItems" value-key="value" :disabled="ordinaryRefunding" aria-label="退款后的账务处理" />
          </UFormField>
          <UFormField label="退款方式" name="ordinary-refund-method" required>
            <USelect v-model="ordinaryRefundForm.pay_method" :items="payMethodItems" value-key="value" :disabled="ordinaryRefunding" aria-label="普通退款方式" />
          </UFormField>
          <UFormField label="备注（选填）" name="ordinary-refund-remark" class="form-grid-wide">
            <UInput v-model="ordinaryRefundForm.remark" :disabled="ordinaryRefunding" placeholder="例如：退还多收租金" />
          </UFormField>
        </div>
        <p v-if="ordinaryRefundForm.effect === 'restore_due' && ordinaryRefundRemaining > 0" class="edit-hint">原账单会按退款金额恢复待收。一次退回整笔收款时，对应的单笔收据同时作废。</p>
        <p v-else-if="ordinaryRefundForm.effect === 'discount'" class="edit-hint">同步减免：原账单应收同步减少，费用明细保留原调增和减免，并追加退款减免行。</p>
      </template>
      <template #footer>
        <UButton color="neutral" variant="outline" :disabled="ordinaryRefunding" @click="ordinaryRefundVisible = false">取消</UButton>
        <UButton v-if="ordinaryRefundPaymentItems.length" color="primary" :loading="ordinaryRefunding" @click="submitOrdinaryRefund">确认退款</UButton>
      </template>
    </DialogPanel>

    <DialogPanel v-model="refundVisible" title="登记押金退款" description="押金退还是一笔出账流水，不计入经营收入。" :busy="refunding" width="32rem">
      <div class="detail-list">
        <div class="detail-row"><span class="text-muted">租客 / 房间</span><strong>{{ refundTarget?.tenant_name || '—' }} · {{ refundTarget?.courtyard_name || '—' }} · {{ refundTarget?.room_no || '—' }}</strong></div>
        <div class="detail-row"><span class="text-muted">待退金额</span><AmountValue :value="refundRemaining" tone="bad" strong /></div>
      </div>
      <div class="form-grid">
        <UFormField label="本次退款" name="refund-amount"><UInputNumber v-model="refundForm.amount" :min="0" :step="0.01" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" /></UFormField>
        <UFormField label="退款方式" name="refund-method"><USelect v-model="refundForm.pay_method" :items="payMethodItems" value-key="value" /></UFormField>
      </div>
      <template #footer>
        <UButton color="neutral" variant="outline" :disabled="refunding" @click="refundVisible = false">取消</UButton>
        <UButton color="primary" :loading="refunding" @click="submitRefund">确认已退款</UButton>
      </template>
    </DialogPanel>

    <DialogPanel v-model="editVisible" :title="editIsRefund ? '调整押金退还单' : '调整账单'" :description="editDescription" :busy="editSaving" width="32rem">
      <div v-if="editTarget" class="detail-list">
        <div class="detail-row"><span class="text-muted">原{{ editIsRefund ? '应退' : '应收' }}</span><AmountValue :value="editTarget.amount_due" strong /></div>
        <div class="detail-row"><span class="text-muted">{{ editIsRefund ? '已退' : '已收' }}</span><AmountValue :value="editTarget.amount_received" tone="ok" /></div>
      </div>
      <p v-if="editAmountLocked" class="edit-hint" data-test="edit-hint">{{ editTarget?.status === 'paid' ? '这张单已结清，金额不能再改' : '押金与押金退还单的金额只有管理员可以修改' }}；应缴日与备注仍可修改。</p>
      <p v-else-if="editIsRefund" class="edit-hint warning" data-test="edit-hint">改低的差额将生成一张「退租后追加扣款」并计入收入（从押金里扣），改成 0 即全部扣下；改高不能超过退租结算算出的应退额，也不能低于已退金额。押金退还单不能作废。</p>
      <p v-else-if="editReceived > 0" class="edit-hint" data-test="edit-hint">已收 {{ money(editReceived) }}，新应收不能低于已收；等于已收即结清（抹零）。</p>
      <div class="form-grid">
        <UFormField :label="editIsRefund ? '应退金额' : '应收金额'" name="edit-amount"><UInputNumber v-model="editForm.amount_due" :disabled="editAmountLocked" :min="0" :step="0.01" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" /></UFormField>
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
import { useRoute } from 'vue-router'
import { listBills, getPeriodSummary, generateBills, updateBill, voidBill, exportBills, getBill, refundBill, refundPayment, createReceipt, listReceiptStatus, revokeReceipt, reissueReceipt } from '../api'
import { money, normalizePeriod, periodStr, billOverpaid, billRemaining, overpaidNote, BILL_STATUS, BILL_TYPE, SEMANTIC, manualPayMethodItems, skippedBillsMessage } from '../utils/format'
import { sharedElementTransition } from '../utils/motion'
import { saveBlob } from '../utils/download'
import { newIdempotencyKey } from '../utils/idempotency'
import { useListPage } from '../composables/useListPage'
import { useUserStore } from '../stores/user'
import { useMetaStore } from '../stores/meta'
import { handledByRequestLayer } from '../api/request'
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
const userStore = useUserStore()
const isAdmin = computed(() => userStore.isAdmin)
const canVoid = (row) => row.status === 'unpaid' && isAdmin.value && !row.is_refund

const meta = useMetaStore()
const courtyards = computed(() => meta.courtyards)
const courtyardItems = computed(() => [{ label: '全部院落', value: null }, ...(courtyards.value || []).map((courtyard) => ({ label: courtyard.name, value: courtyard.id }))])
// 押金抵扣只由退租结算产生，手工收款/退款下拉不提供
const payMethodItems = computed(() => manualPayMethodItems())
const queryId = (value) => {
  const raw = Array.isArray(value) ? value[0] : value
  if (raw === undefined || raw === null || raw === '') return null
  const parsed = Number(raw)
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null
}

const { items, total, summary, loading, loaded, error, appliedQuery, query, load, reload } = useListPage(listBills, {
  status: route.query.status || '',
  period: route.query.period || '',
  courtyard_id: queryId(route.query.courtyard_id),
  room_id: queryId(route.query.room_id),
  lease_id: queryId(route.query.lease_id),
  keyword: route.query.keyword || '',
})
function resetFilters() {
  Object.assign(query, { status: '', period: '', courtyard_id: null, room_id: null, lease_id: null, keyword: '' })
  mobileFiltersOpen.value = false
  reload()
}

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
  { label: '待退还', value: 'refund_pending', count: tabCount('refund_pending'), color: SEMANTIC.warning },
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
const billKpis = computed(() => [
  { label: isRefundTab.value ? '应退金额' : '经营应收', value: summary.value[isRefundTab.value ? 'refund_due' : 'income_due'], tone: 'default' },
  { label: isRefundTab.value ? '已退金额' : '经营已收', value: summary.value[isRefundTab.value ? 'refund_received' : 'income_received'], tone: 'default' },
  { label: isRefundTab.value ? '待退金额' : '经营待收', value: summary.value[isRefundTab.value ? 'refund_remaining' : 'income_remaining'], tone: appliedStatus.value === 'overdue' ? 'bad' : 'default' },
  // 押金单列一格，不混进上面三格：它是负债不是经营收入，混在一起会让人把
  // 「本账期收了多少钱」算大（ADR-0005）。tone 用 muted，语义上也别给它上好/坏色。
  { label: '押金结余（不计经营收入）', value: depositNet.value, tone: 'muted' },
])

const depositNet = computed(() => Number(summary.value.deposit_received || 0) - Number(summary.value.refund_received || 0))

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
const pendingKeyword = computed(() => {
  const draft = query.keyword || ''
  const applied = appliedQuery.value?.keyword || ''
  return draft !== applied
})
const pendingKeywordLabel = computed(() => query.keyword ? `待查询：搜索 ${query.keyword}` : '待查询：清除搜索关键词')
const clearPendingKeyword = () => {
  query.keyword = ''
  reload()
}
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
watch(() => route.query.pay_bill_id, (value) => {
  const id = queryId(value)
  if (id) openPay(id)
}, { immediate: true })

const billNoCopying = reactive(new Set())
const receiptLoading = reactive(new Set())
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
const copyBillNo = async (row) => {
  if (!row?.bill_no || billNoCopying.has(row.id)) return
  billNoCopying.add(row.id)
  try {
    if (await copyText(row.bill_no)) notify.success('单据号已复制')
    else notify.warning('复制失败，请手动选择单据号复制')
  } finally {
    billNoCopying.delete(row.id)
  }
}

// 电子收据:已有收款的账单可生成免登录分享链接
const receiptVisible = ref(false)
const receiptCode = ref('')
const receiptCodes = reactive(new Map())
const revokedCodes = reactive(new Map())
const reissueCodeFor = (id) => receiptCodeFor(id) || revokedCodes.get(id)
const receiptAdminLoading = reactive(new Set())
const receiptCodeFor = (id) => receiptCodes.get(id) || ''
const receiptAdminBusy = (id) => receiptAdminLoading.has(id)
const canShare = (row) => row.status !== 'voided' && (row.amount_received > 0 || ['paid', 'partial'].includes(row.status))
const receiptBusy = (id) => receiptLoading.has(id)
const shareReceipt = async (row) => {
  if (!canShare(row) || !pageActive.value || receiptLoading.has(row.id)) return
  receiptLoading.add(row.id)
  try {
    // 先查询已签发状态，刷新页面后可以继续管理旧码；只有用户明确点击分享且没有当前码时才签发。
    const history = await listReceiptStatus(row.id)
    if (!pageActive.value) return
    const whole = history.filter((item) => item.payment_id == null)
    const current = whole.find((item) => item.active)
    if (!current && whole.length) {
      receiptCodes.delete(row.id)
      revokedCodes.set(row.id, whole[0].code)
      notify.warning('这张收据已撤销，请由管理员重签收据')
      return
    }
    const r = current || await createReceipt(row.id)
    if (!pageActive.value) return
    receiptCode.value = r.code
    revokedCodes.delete(row.id)
    receiptCodes.set(row.id, r.code)
    receiptVisible.value = true
  } catch (error) {
    if (pageActive.value && !handledByRequestLayer(error)) notify.error(error?.message || '收据生成失败，请重试')
  } finally {
    receiptLoading.delete(row.id)
  }
}

const revokeReversedReceipt = async (row, link) => {
  if (!isAdmin.value || receiptAdminBusy(row.id)) return
  receiptAdminLoading.add(row.id)
  try {
    const confirmed = await confirmAction(`收款 ${link.voucher_no} 已撤销，确认作废仍有效的单笔收据？这不会再次退款。`, {
      title: '作废单笔收据', confirmLabel: '确认作废', cancelLabel: '取消', tone: 'danger',
    })
    if (!confirmed || !pageActive.value) return
    await revokeReceipt(link.code, { reason: '原收款已撤销，补作废单笔收据' })
    notify.success('单笔收据已作废')
    load()
  } catch (error) {
    if (!handledByRequestLayer(error)) notify.error(error?.message || '收据作废失败，请重试')
  } finally {
    receiptAdminLoading.delete(row.id)
  }
}

const revokeSharedReceipt = async (row) => {
  if (!isAdmin.value || !row?.id || receiptAdminLoading.has(row.id)) return
  const code = receiptCodeFor(row.id)
  if (!code) return notify.warning('请先生成收据链接')
  const confirmed = await confirmAction(`撤销 ${row.bill_no || '这张账单'} 的收据链接？旧链接撤销后立即失效。`, {
    title: '撤销收据', confirmLabel: '确认撤销', cancelLabel: '取消', tone: 'danger',
  })
  if (!confirmed) return
  receiptAdminLoading.add(row.id)
  try {
    await revokeReceipt(code, { reason: '管理员撤销分享链接' })
    receiptCodes.delete(row.id)
    revokedCodes.set(row.id, code)
    if (receiptCode.value === code) {
      receiptCode.value = ''
      receiptVisible.value = false
    }
    notify.success('收据链接已撤销')
  } catch (error) {
    if (!handledByRequestLayer(error)) notify.error(error?.message || '收据撤销失败，请重试')
  } finally {
    receiptAdminLoading.delete(row.id)
  }
}

const reissueSharedReceipt = async (row) => {
  if (!isAdmin.value || !row?.id || receiptAdminLoading.has(row.id)) return
  if (!reissueCodeFor(row.id)) return notify.warning('请先生成收据链接')
  receiptAdminLoading.add(row.id)
  try {
    const result = await reissueReceipt(row.id, { code: reissueCodeFor(row.id), reason: '管理员重新签发收据' })
    revokedCodes.delete(row.id)
    receiptCodes.set(row.id, result.code)
    receiptCode.value = result.code
    receiptVisible.value = true
    notify.success('收据已重新签发，旧链接已失效')
  } catch (error) {
    if (!handledByRequestLayer(error)) notify.error(error?.message || '收据重签失败，请重试')
  } finally {
    receiptAdminLoading.delete(row.id)
  }
}

// 普通账单退款。先取账单详情，再让管理员选择原收款流水与退款效果，避免列表摘要缺字段时误退款。
const ordinaryRefundVisible = ref(false)
const ordinaryRefundLoading = ref(false)
const ordinaryRefunding = ref(false)
const ordinaryRefundTarget = ref(null)
const ordinaryRefundDetail = ref(null)
const ordinaryRefundForm = reactive({
  payment_id: null,
  amount: null,
  pay_method: 'cash',
  effect: 'restore_due',
  idempotency_key: '',
  remark: '',
})
const ordinaryRefundEffectItems = [
  { label: '恢复待收', value: 'restore_due' },
  { label: '同步减免', value: 'discount' },
]
const canOrdinaryRefund = (row) => isAdmin.value && !row?.is_refund && row?.status !== 'voided' && Number(row?.amount_received || 0) > 0
const ordinaryRefundPaymentItems = computed(() => (ordinaryRefundDetail.value?.payments || [])
  .filter((payment) => payment.direction === 'in' && Number(payment.refundable_amount || 0) > 0)
  .map((payment) => ({
    value: payment.id,
    label: `${payment.voucher_no || `流水 #${payment.id}`} · 可退 ${money(payment.refundable_amount)} · ${payment.paid_at || '—'}`,
  })))
const ordinaryRefundPayment = computed(() => (ordinaryRefundDetail.value?.payments || []).find((payment) => payment.id === ordinaryRefundForm.payment_id) || null)
const ordinaryRefundRemaining = computed(() => Number(ordinaryRefundPayment.value?.refundable_amount || 0))
const selectOrdinaryRefundPayment = (paymentId) => {
  const payment = (ordinaryRefundDetail.value?.payments || []).find((item) => item.id === paymentId)
  ordinaryRefundForm.amount = payment ? Number(payment.refundable_amount) : null
  ordinaryRefundForm.idempotency_key = newIdempotencyKey(`ordinary-refund-${ordinaryRefundTarget.value?.id || 'bill'}-${paymentId || 'payment'}`)
}
watch(() => ordinaryRefundForm.payment_id, (paymentId, previous) => {
  if (paymentId !== previous) selectOrdinaryRefundPayment(paymentId)
})
const openOrdinaryRefund = async (row) => {
  if (!canOrdinaryRefund(row) || ordinaryRefundLoading.value || ordinaryRefunding.value) return
  ordinaryRefundTarget.value = { ...row }
  ordinaryRefundDetail.value = null
  ordinaryRefundForm.payment_id = null
  ordinaryRefundForm.amount = null
  ordinaryRefundForm.effect = 'restore_due'
  ordinaryRefundForm.pay_method = 'cash'
  ordinaryRefundForm.remark = ''
  ordinaryRefundLoading.value = true
  ordinaryRefundVisible.value = true
  try {
    ordinaryRefundDetail.value = await getBill(row.id)
    const first = ordinaryRefundPaymentItems.value[0]
    if (first) ordinaryRefundForm.payment_id = first.value
    else notify.warning('没有可退款的原收款')
  } catch (error) {
    ordinaryRefundVisible.value = false
    if (!handledByRequestLayer(error)) notify.error(error?.message || '读取账单收款失败，请重试')
  } finally {
    ordinaryRefundLoading.value = false
  }
}
const submitOrdinaryRefund = async () => {
  if (ordinaryRefunding.value || !isAdmin.value || !ordinaryRefundTarget.value || !ordinaryRefundPayment.value) return
  const amount = Number(ordinaryRefundForm.amount)
  if (!Number.isFinite(amount) || amount <= 0) return notify.warning('请输入退款金额')
  if (Math.round(amount * 100) > Math.round(ordinaryRefundRemaining.value * 100)) return notify.warning(`退款金额不能超过原收款可退余额 ${money(ordinaryRefundRemaining.value)}`)
  ordinaryRefunding.value = true
  try {
    await refundPayment(ordinaryRefundTarget.value.id, ordinaryRefundForm.payment_id, {
      amount,
      pay_method: ordinaryRefundForm.pay_method,
      effect: ordinaryRefundForm.effect,
      idempotency_key: ordinaryRefundForm.idempotency_key || newIdempotencyKey(`ordinary-refund-${ordinaryRefundTarget.value.id}-${ordinaryRefundForm.payment_id}`),
      remark: ordinaryRefundForm.remark || undefined,
    })
    notify.success(ordinaryRefundForm.effect === 'discount' ? '已退款并同步减免应收' : '已退款，账单恢复待收')
    ordinaryRefundVisible.value = false
    load()
  } catch (error) {
    if (!handledByRequestLayer(error)) notify.error(error?.message || '退款失败，请重试')
  } finally {
    ordinaryRefunding.value = false
  }
}

// 押金退还
const refundVisible = ref(false)
const refunding = ref(false)
const refundTarget = ref(null)
const refundForm = reactive({ amount: null, pay_method: 'cash' })
// 已退超过待退（不该出现，出现说明账有问题）时不再返回负数，避免把负值当退款上限
const refundRemaining = computed(() =>
  refundTarget.value ? Math.max(0, +(refundTarget.value.amount_due - refundTarget.value.amount_received).toFixed(2)) : 0
)
const openRefund = (row) => {
  if (!isAdmin.value || refunding.value || !row.is_refund) return
  refundTarget.value = { ...row }
  refundForm.amount = Math.max(0, +(row.amount_due - row.amount_received).toFixed(2))
  refundForm.pay_method = 'cash'
  // 与收款抽屉同防：幂等键在弹窗打开时生成，重复提交只入一笔。
  // 生成器带兜底，纯 HTTP 部署下 crypto.randomUUID 不存在也不会抛——
  // 抛在这里会让 refundVisible 永远置不上，退款弹窗打不开。
  refundForm.idempotency_key = newIdempotencyKey(`refund-${row.id}`)
  refundVisible.value = true
}
const submitRefund = async () => {
  if (refunding.value || !isAdmin.value || !refundTarget.value?.is_refund) return
  if (!refundForm.amount || refundForm.amount <= 0) return notify.warning('请输入退款金额')
  if (Math.round(refundForm.amount * 100) > Math.round(refundRemaining.value * 100)) return notify.warning(`退款金额不能超过待退 ${money(refundRemaining.value)}`)
  refunding.value = true
  try {
    await refundBill(refundTarget.value.id, { ...refundForm })
    notify.success('已登记退款')
    refundVisible.value = false
    load()
  } finally {
    refunding.value = false
  }
}

const genVisible = ref(false)
const genPeriod = ref(periodStr())
const generating = ref(false)
const doGenerate = async () => {
  if (generating.value) return
  const period = normalizePeriod(genPeriod.value)
  if (!period) return notify.warning('请填写正确的账期，格式为 YYYY-MM')
  generating.value = true
  try {
    const r = await generateBills(period)
    notify.success(`生成完成，共 ${r.created_count} 笔账单`)
    const warning = skippedBillsMessage(r)
    if (warning) notify.warning(warning)
    genVisible.value = false
    query.period = period
    reload()
  } finally { generating.value = false }
}

const editVisible = ref(false)
const editSaving = ref(false)
const editTarget = ref(null)
const editForm = reactive({ id: null, amount_due: 0, due_date: '', remark: '' })
const OPEN_STATUSES = ['unpaid', 'partial']
// 能不能打开「调整」：未作废的单都能改应缴日与备注（含已结清的单、房管员改押金单），与后端 edit_bill 一致。
// 以前只对未结清的单放出入口，已结清单补不了一句备注（C-11）
const canEdit = (row) => row.status !== 'voided'
// 能不能改金额：D2 未结清的经营账单（含部分已收）可改；押金类改额只有管理员（ADR-0007）。
// D4：已结清的押金退还单只要挂着追加扣款，管理员仍可改高撤销扣款。能不能撤由后端判断
// （can_raise_settled_refund），前端不重推：以前这里只放 unpaid/partial，「改成 0 全部扣下」成了单向操作
const canEditAmount = (row) => {
  if (!row) return false
  if (row.is_refund && row.status === 'paid') return isAdmin.value && !!row.can_raise_settled_refund
  if (!OPEN_STATUSES.includes(row.status)) return false
  if (row.is_refund || row.type === 'deposit') return isAdmin.value
  return true
}
const editAmountLocked = computed(() => !canEditAmount(editTarget.value))
const editIsRefund = computed(() => !!editTarget.value?.is_refund)
const editReceived = computed(() => Number(editTarget.value?.amount_received || 0))
const editDescription = computed(() => (editIsRefund.value
  ? '调整押金退还单的应退金额、日期和备注。'
  : editReceived.value > 0 ? '已部分收款的账单可调整应收（如抹零）、应缴日和备注。' : '调整尚未收款的账单金额、应缴日期和备注。'))
const openEdit = (row) => {
  if (editSaving.value) return
  editTarget.value = { ...row }
  Object.assign(editForm, { id: row.id, amount_due: row.amount_due, due_date: row.due_date, remark: row.remark })
  editVisible.value = true
}
const toCents = (value) => Math.round(Number(value) * 100)
const saveEdit = async () => {
  if (editSaving.value) return
  const target = editTarget.value
  const { id, ...payload } = editForm
  const amount = Number(payload.amount_due)
  // 押金退还单允许改成 0（= 全部扣下，差额走追加扣款）；其他账单须大于 0
  const belowFloor = editIsRefund.value ? amount < 0 : amount <= 0
  if (payload.amount_due === null || payload.amount_due === undefined || payload.amount_due === '' || !Number.isFinite(amount) || belowFloor) {
    return notify.warning(editIsRefund.value ? '请填写应退金额，不能为负（改成 0 即全部扣下）' : '请填写应收金额，需大于 0')
  }
  const received = editReceived.value
  if (received > 0 && toCents(amount) < toCents(received)) {
    return notify.warning(editIsRefund.value
      ? `应退金额不能低于已退金额 ${money(received)}`
      : `新应收不能低于已收金额 ${money(received)}；等于已收即结清（抹零）`)
  }
  const original = Number(target?.amount_due)
  if (editIsRefund.value && toCents(amount) < toCents(original)) {
    const diff = (toCents(original) - toCents(amount)) / 100
    const confirmed = await confirmAction(
      `应退从 ${money(original)} 改为 ${money(amount)}，差额 ${money(diff)} 将生成一张「退租后追加扣款」从押金中扣除，并计入收入。确定吗？`,
      { title: '改低押金退还', confirmLabel: '确认改低', cancelLabel: '取消', tone: 'danger' },
    )
    if (!confirmed) return
  }
  editSaving.value = true
  try {
    const data = await updateBill(id, payload)
    const deduction = data?.deduction_bill
    // 调高押金退还单时后端按后进先出撤销此前的追加扣款（必要时按差额重开一张），返回撤销的单号
    const undone = Array.isArray(data?.undone_bills) ? data.undone_bills.filter(Boolean) : []
    if (deduction || undone.length) {
      const parts = []
      if (undone.length) parts.push(`已撤销追加扣款 ${undone.join('、')}（冲回收入与押金抵扣）`)
      if (deduction) parts.push(`已生成退租后追加扣款 ${deduction.bill_no || ''}（${money(deduction.amount)}），计入收入`)
      notify.success(`已调整，${parts.join('；')}`)
    } else if (!editIsRefund.value && received > 0 && toCents(amount) === toCents(received)) {
      notify.success('已调整，账单按已收金额结清')
    } else {
      notify.success('已调整')
    }
    editVisible.value = false
    load()
  } finally { editSaving.value = false }
}

const remove = async (row) => {
  const confirmed = await confirmAction(`确定作废账单 ${row.bill_no}（${money(row.amount_due)}）吗？作废后不可恢复。`, {
    title: '作废确认',
    confirmLabel: '确认作废',
    cancelLabel: '取消',
    tone: 'danger',
  })
  if (!confirmed) return
  await voidBill(row.id)
  notify.success('已作废')
  load()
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
// 柱高用对数刻度，不用绝对值。
// 真实数据里 9、10 两个账期是 1.5 亿 / 1.0 亿，前面十个月是 0 ~ 4.8 万——
// 线性刻度下 1.5 亿那根柱占满全高，其余十根全被压成 0.3%，图上只剩两根柱。
// log 刻度下 4.8 万与 1.5 亿都能看出高低，趋势才读得出来。
// 绝对值在 tooltip 里给，柱子只管「这个月比别的月高还是低」。
const summaryMaxDue = computed(() => Math.max(0, ...periodSummary.value.map((item) => Number(item.due) || 0)))
const barHeight = (item) => {
  const due = Number(item.due) || 0
  if (!due || !summaryMaxDue.value) return '0%'
  const scale = Math.log1p(summaryMaxDue.value)
  if (scale <= 0) return '0%'
  return Math.round((Math.log1p(due) / scale) * 100) + '%'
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
function pickPeriod(period) {
  query.period = period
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
  receiptVisible.value = false
  receiptLoading.clear()
  receiptAdminLoading.clear()
  receiptCodes.clear()
  revokedCodes.clear()
  billNoCopying.clear()
})
watch(() => route.query, (params) => {
  query.status = params.status || ''
  query.period = params.period || ''
  query.courtyard_id = queryId(params.courtyard_id)
  query.room_id = queryId(params.room_id)
  query.lease_id = queryId(params.lease_id)
  query.keyword = params.keyword || ''
  reload()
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
.mb-row { display: grid; gap: var(--sp-1); align-items: end; height: 128px; }
.mb-col { display: flex; flex-direction: column; justify-content: flex-end; height: 100%; padding: var(--sp-0); border: 0; border-radius: var(--radius-xs); background: transparent; cursor: pointer; }
.mb-col:hover { background: var(--fill); }
.mb-stack { display: flex; flex-direction: column-reverse; width: 100%; border-radius: var(--radius-xs) var(--radius-xs) 0 0; background: var(--fill-hover); overflow: hidden; }
.mb-fill { display: block; width: 100%; background: var(--success); }
.mb-col.is-active .mb-stack { box-shadow: inset 0 0 0 2px var(--text-title); }
.mb-label { margin-top: var(--sp-05); font-size: var(--fs-2xs); color: var(--text-muted); text-align: center; font-variant-numeric: tabular-nums; }
.mb-col.is-active .mb-label { color: var(--text-title); font-weight: 650; }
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
.active-filter-chip :deep(button), .mobile-pending-filters :deep(button) { flex: 0 0 auto; min-height: max(var(--control-height), 44px); min-width: max(var(--control-height), 44px); padding: var(--sp-05); }
.mobile-pending-filters { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-1); min-width: 0; padding: var(--sp-05) var(--sp-1); border: 1px dashed var(--warning-border); border-radius: var(--radius-sm); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-xs); }
.mobile-pending-filters span { min-width: 0; overflow-wrap: anywhere; }
.edit-hint { margin: 0 0 var(--sp-15); padding: var(--sp-1) var(--sp-15); border: 1px solid var(--info-border); border-radius: var(--radius-control); background: var(--info-soft); color: var(--info); font-size: var(--fs-xs); line-height: 1.6; }
.edit-hint.warning { border-color: var(--warning-border); background: var(--warning-soft); color: var(--warning); }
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
