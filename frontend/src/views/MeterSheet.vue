<template>
  <div class="page-card meter-page">
    <PageHeader title="抄表录入" :description="entryMode === 'guided' ? '核对房号和上次读数，录完这一户点「保存并下一户」。' : '水费按大人、小孩数每月计（单价见系统设置），电费按电表读数计；先录本月水电，再出账单、收房租。账单收齐后这户本月的记录就不能再改。'">
      <template #actions>
        <UButton color="neutral" variant="outline" icon="i-lucide-refresh-cw" :loading="loading" :disabled="saving" @click="reloadSheet">重新加载</UButton>
        <!-- 逐户模式只有「保存并下一户」一个保存入口：顶部再叫「保存本页」，读起来像整页都存了 -->
        <UButton v-if="entryMode !== 'guided'" class="meter-header-save" color="primary" icon="i-lucide-save" :loading="saving" :disabled="loading || !saveCount || !contextMatchesLoaded" @click="save">{{ saveCount ? `保存 ${saveCount} 项` : '已全部保存' }}</UButton>
      </template>
    </PageHeader>

    <!-- 只有逐户抄表才把这块收起来；整页录入时它就是普通的一块，不能是没有标题的 <details>（浏览器会自己写一个英文的「Details」） -->
    <component :is="entryMode === 'guided' ? 'details' : 'section'" class="meter-options" :open="entryMode === 'guided' ? false : undefined">
    <summary v-if="entryMode === 'guided'">{{ period }} · {{ courtyardItems.find(item => item.value === courtyardId)?.label || '全部院落' }} · 切换账期或抄表方式</summary>
    <div class="context-panel" role="group" aria-label="抄表筛选与状态">
      <USelect v-model="courtyardId" :items="courtyardItems" value-key="value" placeholder="全部院落" aria-label="院落" :disabled="saving" @update:model-value="onContextChange" />
      <PeriodInput ref="periodInput" v-model="period" aria-label="账期" :disabled="saving" @change="onContextChange" />
      <div class="meter-entry-mode" role="group" aria-label="抄表方式">
        <span class="mode-label">抄表方式</span>
        <button type="button" class="mode-button" :class="{ active: entryMode === 'guided' }" :aria-pressed="entryMode === 'guided'" :disabled="saving" @click="setEntryMode('guided')">逐户抄表</button>
        <button type="button" class="mode-button" :class="{ active: entryMode === 'table' }" :aria-pressed="entryMode === 'table'" :disabled="saving" @click="setEntryMode('table')">整页录入</button>
      </div>
      <!-- 四色计数条：2px 间隙露出底色当分隔线，每格左侧一道语义色标。
           「还没录」能点：点了只看没录完的户，不用在几十行里自己找 -->
      <div class="counters" aria-label="本页各户状态">
        <div class="ct done"><span>已录完</span><b class="num">{{ roomTally.done }}</b><i>户</i></div>
        <div class="ct prefill"><span>水费已算好，待保存</span><b class="num">{{ roomTally.prefill }}</b><i>户</i></div>
        <div class="ct locked" title="本月账单已收齐，读数和水费不能再改；录错了请联系管理员"><span>已收齐，不能改</span><b class="num">{{ roomTally.locked }}</b><i>户</i></div>
        <button type="button" class="ct blank" :class="{ 'is-on': onlyMissing }" :aria-pressed="onlyMissing" :disabled="!roomTally.blank && !onlyMissing" data-test="only-missing" @click="onlyMissing = !onlyMissing">
          <span>{{ onlyMissing ? '只看没录的（点这里看全部）' : '还没录（点这里只看这些）' }}</span><b class="num">{{ roomTally.blank }}</b><i>户</i>
        </button>
      </div>

      <div class="context-status" role="status" aria-label="本页抄表状态">
        <span v-if="dirtyCount" class="status-item status-warn"><StateMarker color="var(--warning)" />{{ dirtyCount }} 项还没保存</span>
        <span v-if="pendingWaterCount" class="status-item status-info"><StateMarker color="var(--info)" />{{ pendingWaterCount }} 户水费按合同人数算好了，保存即可</span>
        <span v-if="!dirtyCount && !pendingWaterCount" class="status-item status-ok"><StateMarker color="var(--success)" />没有要保存的</span>
      </div>
      <span class="meter-prices">水费 大人 {{ priceSummary.water == null ? '—' : money(priceSummary.water) }} · 小孩 {{ priceSummary.waterChild == null ? '—' : money(priceSummary.waterChild) }}/人·月 · 电价 {{ priceSummary.electric == null ? '—' : money(priceSummary.electric) }}/度</span>
      <span class="text-muted meter-enter-help">Enter 跳到下一格</span>
    </div>
    </component>
    <div v-if="roomFilter || leaseFilter" class="active-filter" role="status">
      <span>仅显示房间 <strong class="num">{{ roomFilterLabel }}</strong><template v-if="!loading && !visibleRows.length">：该房间本账期没有在租合同，无需抄表</template><template v-if="hiddenDirtyCount">；其他房间还有 {{ hiddenDirtyCount }} 项未保存</template></span>
      <UButton color="neutral" variant="ghost" size="sm" icon="i-lucide-x" @click="clearRoomFilter">显示全部房间</UButton>
    </div>
    <div v-if="saveResult" class="meter-save-result arrive" :class="{ 'has-issues': saveResult.failed || saveResult.uncertain }" role="status">
      本次保存：{{ saveResult.saved }} 项成功<template v-if="saveResult.failed">，{{ saveResult.failed }} 项失败</template><template v-if="saveResult.uncertain">，{{ saveResult.uncertain }} 项结果未确认</template>。<template v-if="saveResult.failed">失败项已在行内标出，可修正后重试。</template><template v-if="saveResult.uncertain">结果未确认的项目请先核对再重试。</template>
    </div>

    <!-- 全部录完了：告诉人下一步是出账单，别让人自己去找菜单 -->
    <div v-if="allEntered" class="meter-all-done arrive" role="status" data-test="meter-all-done">
      <UIcon name="i-lucide-circle-check" aria-hidden="true" />
      <!-- 账单出没出、钱收没收，这一页不知道；下一步是什么交给「本月要做的事」去说，这里不替它猜 -->
      <span>{{ loadedPeriod }} 这 {{ rows.length }} 户的水电都录完了。</span>
      <UButton color="primary" size="sm" trailing-icon="i-lucide-arrow-right" :to="{ path: '/monthly', query: { period: loadedPeriod } }">看本月下一步</UButton>
    </div>

    <LoadState v-if="loadError" :error="loadError" error-description="抄表数据加载失败，请检查网络后重试" @retry="load" />

    <template v-else>
      <section v-if="entryMode === 'guided'" class="guided-meter" aria-label="逐户抄表">
        <div class="guided-nav">
          <div class="guided-progress">
            <strong>逐户抄表</strong>
            <span v-if="guidedRow">第 <span class="num">{{ guidedIndex + 1 }}</span> / <span class="num">{{ orderedRows.length }}</span> 户<template v-if="roomTally.blank"> · 还差 <span class="num">{{ roomTally.blank }}</span> 户没录</template></span>
            <span v-else>当前账期没有在租房间</span>
          </div>
          <!-- 有没保存的改动时不再整排变灰：点「下一户」先保存这户再前进，点「上一户」说清为什么不能走 -->
          <div class="guided-nav-actions">
            <UButton color="neutral" variant="outline" size="sm" icon="i-lucide-chevron-left" :disabled="saving || guidedIndex <= 0" @click="moveGuided(-1)">上一户</UButton>
            <UButton color="neutral" variant="outline" size="sm" trailing-icon="i-lucide-chevron-right" :disabled="saving || !guidedRow || guidedIndex >= orderedRows.length - 1" @click="nextGuided">下一户</UButton>
          </div>
        </div>
        <!-- 整体顺序：卡片一次只显示一户，看不出这一户排在哪、前后是谁。这里把全部户按走访顺序列出来 -->
        <details v-if="orderedRows.length > 1" class="guided-order-list" open data-test="order-list">
          <summary>全部 {{ orderedRows.length }} 户的走访顺序</summary>
          <p class="text-muted guided-order-hint">按住左边的把手上下拖，调这一户的先后；也可以用右边的箭头。点一户直接跳过去。顺序存在这台电脑上。</p>
          <ol ref="orderListEl">
            <li
              v-for="(row, i) in orderedRows"
              :key="rowKey(row)"
              :class="{
                'is-current': i === guidedIndex,
                'is-dragging': orderDrag.from === i,
              }"
              :data-test="'order-' + i"
            >
              <!-- 拖柄只是鼠标和手指用的；键盘、读屏用右边的上移 / 下移按钮 -->
              <span
                class="order-grip"
                :class="{ 'is-disabled': dirtyCount > 0 || saving }"
                title="按住上下拖动，调整先后"
                data-test="order-grip"
                aria-hidden="true"
                @pointerdown="dragStart($event, i)"
                @pointermove="dragMove"
                @pointerup="dragEnd"
                @pointercancel="dragCancel"
                @lostpointercapture="dragCancel"
              ><UIcon name="i-lucide-grip-vertical" /></span>
              <button type="button" class="order-jump" :aria-current="i === guidedIndex ? 'step' : undefined" @click="jumpGuided(i)">
                <span class="order-no num">{{ i + 1 }}</span>
                <RoomCode :code="row.room_no" />
                <span class="order-tenant">{{ row.tenant_name || '空置' }}</span>
                <span class="order-state" :class="'is-' + orderState(row).key">{{ orderState(row).label }}</span>
              </button>
              <span class="order-move">
                <UButton color="neutral" variant="ghost" size="xs" icon="i-lucide-arrow-up" :aria-label="`${row.room_no}上移`" :disabled="saving || dirtyCount > 0 || i <= 0" @click="moveRowOrderAnimated(i, i - 1)" />
                <UButton color="neutral" variant="ghost" size="xs" icon="i-lucide-arrow-down" :aria-label="`${row.room_no}下移`" :disabled="saving || dirtyCount > 0 || i >= orderedRows.length - 1" @click="moveRowOrderAnimated(i, i + 1)" />
              </span>
            </li>
          </ol>
        </details>
        <!-- 换户：按房间给 key，整张卡朝走的方向滑进来（下一户从右、上一户从左），看得出「已经换到下一户了」 -->
        <article v-if="guidedRow" :key="rowKey(guidedRow)" class="guided-card arrive" :style="{ '--arrive-x': guidedArriveX }">
          <header class="guided-card-head">
            <div class="meter-room-cell"><RoomCode :code="guidedRow.room_no" /><strong>{{ guidedRow.tenant_name || '空置' }}</strong><span v-if="segmentLabel(guidedRow)" class="segment-tag num" :title="segmentHint(guidedRow)">{{ segmentLabel(guidedRow) }}</span></div>
            <MeterRowStatus :row="guidedRow" :check-hint="electricCheckHint(guidedRow.electric)" />
          </header>
          <div class="guided-last-reading" role="status">
            <span>上次电表读数</span>
            <strong class="num">{{ guidedRow.electric.previous_reading ?? '—' }} 度</strong>
            <span class="text-muted">本次读数只能填不小于上次的数字</span>
          </div>
          <section class="guided-section" :aria-label="`${guidedRow.room_no}水费录入`">
            <div class="utility-heading"><h3><UIcon name="i-lucide-droplets" aria-hidden="true" />水费</h3><span>按人数或金额</span></div>
            <MeterWaterInput v-bind="waterBind(guidedRow)" />
            <div class="guided-amount"><span>本月水费</span><AmountValue :value="waterPreview(guidedRow.water)" tone="ok" /></div>
          </section>
          <section class="guided-section" :aria-label="`${guidedRow.room_no}电费录入`">
            <div class="utility-heading"><h3><UIcon name="i-lucide-zap" aria-hidden="true" />电费</h3><span>按电表读数</span></div>
            <div class="guided-electric-line"><MeterReadingInput v-bind="readingBind(guidedRow)" /><span class="guided-usage"><span>用电量</span><strong class="num">{{ calcUsage(guidedRow.electric) ?? '—' }} 度</strong></span><AmountValue :value="calcAmount(guidedRow.electric)" tone="ok" /></div>
            <p v-if="guidedRow.electric.error" class="guided-alert danger" role="alert">{{ guidedRow.electric.error }}</p>
            <p v-else-if="electricCheckHint(guidedRow.electric)" class="guided-alert warning" role="status"><UIcon name="i-lucide-triangle-alert" aria-hidden="true" />{{ electricCheckHint(guidedRow.electric) }}</p>
          </section>
          <div class="guided-card-actions">
            <div class="guided-order-actions" aria-label="调整走访顺序">
              <span class="text-muted">走访顺序</span>
              <UButton color="neutral" variant="ghost" size="sm" icon="i-lucide-arrow-up" :disabled="saving || dirtyCount > 0 || guidedIndex <= 0" @click="moveRowOrder(-1)">上移</UButton>
              <UButton color="neutral" variant="ghost" size="sm" icon="i-lucide-arrow-down" :disabled="saving || dirtyCount > 0 || guidedIndex >= orderedRows.length - 1" @click="moveRowOrder(1)">下移</UButton>
            </div>
            <UButton color="primary" icon="i-lucide-save" :loading="saving" :disabled="loading || !saveCount || !contextMatchesLoaded" @click="saveGuided">{{ guidedIndex < orderedRows.length - 1 ? '保存并下一户' : '保存' }}</UButton>
          </div>
        </article>
        <div v-else-if="!loading" class="empty-state">{{ onlyMissing ? '这一页的户都录完了' : '该账期没有在租房间' }}</div>
      </section>

      <template v-else-if="entryMode === 'table'">
      <div v-if="!simpleMode" class="desktop-only meter-table-wrap">
        <DataTable :rows="visibleRows" :columns="meterColumns" :column-groups="meterColumnGroups" :loading="loading" empty-label="该账期没有在租房间">
          <template #room="{ row }">
            <div class="meter-room-cell"><RoomCode :code="row.room_no" /><span class="text-muted">{{ row.tenant_name || '空置' }}</span><span v-if="segmentLabel(row)" class="segment-tag num" :title="segmentHint(row)">{{ segmentLabel(row) }}</span></div>
          </template>
          <template #waterEdit="{ row }"><MeterWaterInput v-bind="waterBind(row)" /></template>
          <template #waterAmount="{ row }"><span :title="`单价（大人 / 小孩）${waterPriceText(row.water)}`"><AmountValue :value="waterPreview(row.water)" tone="ok" /></span></template>
          <template #electricPrevious="{ row }"><span class="num electric-prev">{{ row.electric.previous_reading ?? '—' }}</span></template>
          <template #electricEdit="{ row }"><MeterReadingInput v-bind="readingBind(row)" /></template>
          <template #electricUsage="{ row }">
            <span class="usage-flow">
              <span class="flow-pair num">{{ row.electric.previous_reading ?? '—' }} → {{ row.electric.edit ?? '—' }}</span>
              <span class="flow-used num">用 {{ calcUsage(row.electric) ?? '—' }} 度</span>
            </span>
          </template>
          <template #electricAmount="{ row }"><AmountValue :value="calcAmount(row.electric)" tone="ok" /></template>
          <template #status="{ row }"><MeterRowStatus :row="row" :check-hint="electricCheckHint(row.electric)" /></template>
        </DataTable>
      </div>

      <div class="mobile-only stack-cards">
        <div v-if="loading" class="stack-card stack-card-loading">正在加载抄表数据…</div>
        <div v-for="row in visibleRows" v-else :key="rowKey(row)" class="stack-card meter-card">
          <div class="flex-between"><div class="meter-room-cell"><RoomCode :code="row.room_no" /><span class="text-muted">{{ row.tenant_name || '空置' }}</span><span v-if="segmentLabel(row)" class="segment-tag num" :title="segmentHint(row)">{{ segmentLabel(row) }}</span></div><MeterRowStatus :row="row" :check-hint="electricCheckHint(row.electric)" /></div>
          <section class="utility-block water-block" :aria-label="`${row.room_no}水费录入`">
            <div class="utility-heading"><h3><UIcon name="i-lucide-droplets" aria-hidden="true" />水费</h3><span>按人数或金额</span></div>
            <div class="meter-row water-row">
              <span class="text-muted num water-price">单价 {{ waterPriceText(row.water) }}</span>
              <MeterWaterInput v-bind="waterBind(row)" />
              <div class="utility-total"><span>水费金额</span><AmountValue :value="waterPreview(row.water)" tone="ok" /></div>
            </div>
          </section>
          <section class="utility-block electric-block" :aria-label="`${row.room_no}电费录入`">
            <div class="utility-heading"><h3><UIcon name="i-lucide-zap" aria-hidden="true" />电费</h3><span>按电表读数</span></div>
            <MeterMobileRow title="本次读数" unit="度" v-bind="readingBind(row)" />
          </section>
        </div>
        <div v-if="!loading && !visibleRows.length" class="empty-state">该账期没有在租房间</div>
      </div>
      </template>

      <!-- 有东西可保存（含算好的水费）、正在保存、或要给「返回账单」入口时才出现；没改动时不占屏 -->
      <!-- 第一次改动时从下面升上来（手机上它贴在屏幕底边） -->
      <div v-if="saveCount || saving || showReturn" class="meter-save-bar arrive" style="--arrive-y: var(--sp-1)">
        <span>
          <strong>改了 {{ dirtyCount }} 项</strong>
          <span v-if="pendingWaterCount" class="pending-note"> · {{ pendingWaterCount }} 户水费按合同人数算好了，保存即可</span>
          <span class="text-muted"> · 保存后同步到还没收齐的账单</span>
        </span>
        <div class="actions">
          <!-- 撤销改动放远一点、样子轻一点：它紧挨着「保存」时，拇指按偏一下整页白录 -->
          <UButton color="neutral" variant="ghost" :disabled="!dirtyCount || saving" @click="askDiscard">撤销改动</UButton>
          <UButton v-if="entryMode !== 'guided'" color="primary" icon="i-lucide-save" :loading="saving" :disabled="loading || !saveCount || !contextMatchesLoaded" @click="save">{{ saveCount ? `保存 ${saveCount} 项` : '已全部保存' }}</UButton>
          <UButton v-if="showReturn" color="neutral" variant="soft" icon="i-lucide-arrow-left" :to="returnLink">返回账单继续核对</UButton>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute } from 'vue-router'
import { getMeterSheet, batchMeter, batchWaterCharges, deleteWaterCharge } from '../api'
import { money, normalizePeriod, periodStr } from '../utils/format'
import { meterAmount, meterUsage } from '../utils/meterMoney'
import { isReadingChanged } from '../utils/meterReading'
import { courtyardOptions } from '../utils/options'
import { queryId } from '../utils/routeQuery'
import { useMetaStore } from '../stores/meta'
import { useAppStore } from '../stores/app'
import PageHeader from '../components/ui/PageHeader.vue'
import DataTable from '../components/ui/DataTable.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import StateMarker from '../components/ui/StateMarker.vue'
import RoomCode from '../components/ui/RoomCode.vue'
import LoadState from '../components/ui/LoadState.vue'
import PeriodInput from '../components/ui/PeriodInput.vue'
import MeterMobileRow from '../components/meter/MeterMobileRow.vue'
import MeterReadingInput from '../components/meter/MeterReadingInput.vue'
import MeterRowStatus from '../components/meter/MeterRowStatus.vue'
import MeterWaterInput from '../components/meter/MeterWaterInput.vue'
import { notify, confirmAction } from '../services/feedback'
import { handledByRequestLayer } from '../api/request'
import { registerUnsaved } from '../utils/unsaved'
import { useDragReorder } from '../composables/useDragReorder'
import { flipMove } from '../utils/motion'
import {
  bindWater, isBlankValue, segmentHint as segmentHintIn, segmentLabel as segmentLabelIn, waterHasRecord,
  waterItem as checkWaterItem, waterPreview, waterPriceText, waterState,
} from '../utils/meterWater'

const meta = useMetaStore()
const route = useRoute()
const courtyards = computed(() => meta.courtyards)
const courtyardItems = computed(() => courtyardOptions(courtyards.value, { all: true }))
const courtyardId = ref(queryId(route?.query?.courtyard_id))
// 从「本月要做的事」或收款提醒跳来时带着账期
const period = ref(normalizePeriod(Array.isArray(route?.query?.period) ? route.query.period[0] : route?.query?.period) || periodStr())
const periodInput = ref(null)
const rows = ref([])
// 抄表接口按院落取整页，没有房间参数；筛选房间后只保存可见项目，避免写入隐藏房间的预填水费。
const roomFilter = ref(queryId(route?.query?.room_id))
const leaseFilter = ref(queryId(route?.query?.lease_id))
// 简洁模式的唯一来源是 app store（它负责写 localStorage 与 <html> 上的 class），这里不自己读 DOM
const appStore = useAppStore()
const simpleMode = computed(() => appStore.simpleHome)
const readLocal = (key) => {
  try { return localStorage.getItem(key) } catch { return null }
}
const entryMode = ref(simpleMode.value ? 'guided' : (readLocal('meter-entry-mode') || 'table'))
if (!['guided', 'table'].includes(entryMode.value)) entryMode.value = 'table'
const setEntryMode = (mode) => {
  if (!['guided', 'table'].includes(mode)) return
  entryMode.value = mode
  try { localStorage.setItem('meter-entry-mode', mode) } catch { /* 本机存储不可用时仍可使用当前页 */ }
}
const orderKey = 'meter-room-order:v1'
const readOrder = () => {
  try {
    const value = JSON.parse(localStorage.getItem(orderKey) || '[]')
    return Array.isArray(value) ? value.filter((item) => typeof item === 'string') : []
  } catch { return [] }
}
const roomOrder = ref(readOrder())
const rowOrderValue = (row) => `${row.room_id}:${row.lease_id ?? 'none'}`
// 「还没录」那格的开关：只看后端说还缺项、又没锁定的户（口径归 utility_billing.missing_entries）
const onlyMissing = ref(false)
const rowMissing = (row) => Boolean(row.missing?.length) && !row.locked && ![row.water, row.electric].some((cell) => cell?.locked)
const visibleRows = computed(() => {
  let list = rows.value
  if (roomFilter.value) list = list.filter((row) => row.room_id === roomFilter.value)
  if (leaseFilter.value) list = list.filter((row) => row.lease_id === leaseFilter.value)
  if (onlyMissing.value) list = list.filter((row) => rowMissing(row) || rowHasEdits(row))
  if (!roomOrder.value.length) return list
  const positions = new Map(roomOrder.value.map((key, index) => [key, index]))
  return [...list].sort((a, b) => (positions.get(rowOrderValue(a)) ?? Number.MAX_SAFE_INTEGER) - (positions.get(rowOrderValue(b)) ?? Number.MAX_SAFE_INTEGER))
})
const roomFilterLabel = computed(() => {
  const match = rows.value.find((row) => (!roomFilter.value || row.room_id === roomFilter.value) && (!leaseFilter.value || row.lease_id === leaseFilter.value))
  return match?.room_no || `编号 ${roomFilter.value || leaseFilter.value}`
})
const clearRoomFilter = () => { roomFilter.value = null; leaseFilter.value = null; returnReady.value = false; saveResult.value = null }
const returnBillId = computed(() => queryId(route?.query?.return_bill_id))
const returnReady = ref(false)
const returnLink = computed(() => ({ path: '/bills', query: { period: loadedPeriod.value, room_id: roomFilter.value || guidedRow.value?.room_id, pay_bill_id: returnBillId.value } }))

// 每行是一份合同在本月的「段」：月中换租时同一房间同月有两行。区间规则在 utils/meterWater（D-24）
const rowKey = (row) => `${row.room_id}:${row.lease_id ?? 'none'}`
const segmentLabel = (row) => segmentLabelIn(rows.value, row)
const segmentHint = (row) => segmentHintIn(rows.value, row)
const guidedIndex = ref(0)
const orderedRows = computed(() => visibleRows.value)
const guidedRow = computed(() => orderedRows.value[guidedIndex.value] || null)
const persistRoomOrder = () => {
  try { localStorage.setItem(orderKey, JSON.stringify(roomOrder.value)) } catch { /* 本机存储不可用时顺序只在本次页面有效 */ }
}
// 把第 from 户移到第 to 户的位置（清单里拖动、每行的箭头、卡片上的「上移 / 下移」共用这一个；
// 箭头只是相邻的那一种：from 与 to 差一）
const moveRowOrderTo = (from, to) => {
  const count = orderedRows.value.length
  if (dirtyCount.value > 0 || from === to || from < 0 || from >= count || to < 0 || to >= count) return
  const viewing = guidedRow.value ? rowKey(guidedRow.value) : null
  const keys = orderedRows.value.map(rowOrderValue)
  // 先用当前可见列表补齐所有房间，再把这一户抽出来插到新位置；不能只把当前/目标两项
  // 追加到空数组，否则第一户下移会跳到整张表最前面。
  const next = [...keys]
  next.splice(to, 0, next.splice(from, 1)[0])
  const hidden = roomOrder.value.filter((key) => !keys.includes(key))
  roomOrder.value = [...next, ...hidden]
  persistRoomOrder()
  // 顺序变了仍停在刚才看的那一户（不管挪的是它还是别的户），不把当前内容悄悄换成邻户。
  const at = orderedRows.value.findIndex((row) => rowKey(row) === viewing)
  if (at >= 0) guidedIndex.value = at
}
const moveRowOrderAt = (index, delta) => moveRowOrderAnimated(index, index + delta)
// 箭头、卡片上的上移 / 下移：清单里那一行滑到新位置（utils/motion 的 flipMove），不是整列一下子换了顺序
const moveRowOrderAnimated = (from, to) => flipMove(orderListEl.value, () => moveRowOrderTo(from, to))
const moveRowOrder = (delta) => moveRowOrderAt(guidedIndex.value, delta)
const UNSAVED_HINT = '这户改过还没保存：先点「保存并下一户」，或者点「撤销改动」'
// 按住每行左边的把手上下拖，松手就把这一户放到落点那一行（鼠标、手指都行，见 useDragReorder）
const orderListEl = ref(null)
const { drag: orderDrag, start: dragStart, move: dragMove, end: dragEnd, cancel: dragCancel } = useDragReorder({
  listEl: orderListEl,
  canDrag: () => dirtyCount.value === 0 && !saving.value,
  onBlocked: () => { if (dirtyCount.value > 0) notify.warning(UNSAVED_HINT) },
  onMove: moveRowOrderTo,
})
// 整体顺序清单里每户的状态：没录 / 已收齐（锁定）/ 已录
const orderState = (row) => {
  if (rowMissing(row)) return { key: 'blank', label: '没录' }
  if (row.locked || [row.water, row.electric].some((cell) => cell?.locked)) return { key: 'locked', label: '已收齐' }
  return { key: 'done', label: '已录' }
}
// 点清单里的一户直接跳过去；这户改过没保存时同「上一户」一样先说清楚
const jumpGuided = (index) => {
  if (index === guidedIndex.value) return
  if (dirtyCount.value > 0) {
    notify.warning(UNSAVED_HINT)
    return
  }
  guidedIndex.value = index
}
const moveGuided = (delta) => {
  if (dirtyCount.value > 0) {
    notify.warning('这户改过还没保存：先点「保存并下一户」，或者点「撤销改动」')
    return
  }
  const next = guidedIndex.value + delta
  if (next >= 0 && next < orderedRows.value.length) guidedIndex.value = next
}
// 「下一户」：这户改过就替人先保存（保存成功后 save 自己会前进），没改过直接走
const nextGuided = () => (saveCount.value ? saveGuided() : moveGuided(1))
// 换户的方向：往后走从右边进，往回走从左边进；同一户（只是清单顺序变了）不动
const guidedArriveX = ref('0')
watch(() => [guidedRow.value && rowKey(guidedRow.value), guidedIndex.value], ([key, index], [oldKey, oldIndex] = []) => {
  if (!oldKey || key === oldKey) return
  guidedArriveX.value = index >= oldIndex ? 'var(--sp-3)' : 'calc(var(--sp-3) * -1)'
  // 清单只有 16rem 高：当前这户滚到看得见的地方。只滚清单自己，不带着整页跳
  nextTick(() => {
    const list = orderListEl.value
    const item = list?.children?.[index]
    if (!list || !item?.getBoundingClientRect) return
    const top = item.getBoundingClientRect().top - list.getBoundingClientRect().top + list.scrollTop
    const target = top < list.scrollTop ? top : top + item.offsetHeight > list.scrollTop + list.clientHeight ? top + item.offsetHeight - list.clientHeight : null
    if (target == null) return
    const quiet = document.documentElement.classList.contains('simple-mode') || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    list.scrollTo?.({ top: target, behavior: quiet ? 'auto' : 'smooth' })
  })
})
// 逐户保存前多看一眼：这户电表还空着，只存水费的话账单上就没有电费
const saveGuided = async () => {
  const row = guidedRow.value
  if (row && row.missing?.includes('electric') && !row.electric.locked && isBlankValue(row.electric.edit) && saveCount.value) {
    const go = await confirmAction(`${row.room_no} 的电表还没填。先只保存水费吗？`, {
      title: '电表还没填', confirmLabel: '先存水费', cancelLabel: '回去填电表', tone: 'warning',
    })
    if (!go) return
  }
  return save()
}
const electricCheckHint = (cell) => {
  if (!cell || cell.error || isBlankValue(cell.edit) || cell.previous_reading == null) return ''
  const usage = calcUsage(cell)
  const context = cell.usage_warning_context
  if (usage != null && usage > 0 && context) {
    // 阈值与文案都取后端给的参考（所有者 utility_billing）：这里只把还没保存的本次用量代进去，
    // 让用户边输边看到与保存后一致的提示。`{usage}` 是后端文案模板里的占位符
    const over = context.zero_reference || (context.threshold != null && usage > Number(context.threshold))
    return over ? String(context.message_template || '请再核对一次表盘。').replace('{usage}', usage) : ''
  }
  // 没有可比较的上下文时，已保存的服务端提示仍可回显；一旦用户改动读数，
  // 上面的当前 edit 值优先，避免旧 warning 粘在新输入上。
  if (!isCellChanged(cell) && cell.usage_warning?.message) return cell.usage_warning.message
  return ''
}
watch(orderedRows, (list) => {
  if (!list.length) guidedIndex.value = 0
  else if (guidedIndex.value >= list.length) guidedIndex.value = list.length - 1
}, { immediate: true })
// 逐户模式进来就停在第一户还没录完的，不让人从第 1 户一路点「下一户」
const landOnFirstMissing = () => {
  const at = orderedRows.value.findIndex(rowMissing)
  guidedIndex.value = at >= 0 ? at : 0
}
const loading = ref(false)
const loadError = ref(null)
const saving = ref(false)
const saveResult = ref(null)
const loadedPeriod = ref(null)
const loadedCourtyardId = ref(null)
let loadVersion = 0
let mounted = false

const calcUsage = (cell) => meterUsage(cell.edit, cell.previous_reading)
const calcAmount = (cell) => meterAmount(cell.edit, cell.previous_reading, cell.unit_price)

const meterColumnGroups = [
  { key: 'water', label: '水费 · 按人数或金额', columns: ['waterEdit', 'waterAmount'], class: 'meter-water-group' },
  { key: 'electric', label: '电费 · 按电表读数', columns: ['electricPrevious', 'electricEdit', 'electricUsage', 'electricAmount'], class: 'meter-electric-group' },
]
// 分组只组织表头；叶子列顺序保持不变，Enter 继续按当前行的水费、电表顺序跳格。
const meterColumns = [
  { key: 'room', label: '房间 / 租客', width: '8.5rem' },
  { key: 'waterEdit', label: '人数 / 金额录入', width: '25rem', class: 'meter-water-column meter-water-start' },
  { key: 'waterAmount', label: '水费（元）', align: 'right', width: '4.5rem', class: 'meter-water-column' },
  { key: 'electricPrevious', label: '上次读数', align: 'right', width: '4rem', class: 'meter-electric-column meter-electric-start' },
  { key: 'electricEdit', label: '本次读数（度）', width: '8rem', class: 'meter-electric-column meter-electric-edit' },
  { key: 'electricUsage', label: '用电量（度）', align: 'right', width: '8.5rem', class: 'meter-electric-column meter-electric-usage' },
  { key: 'electricAmount', label: '电费（元）', align: 'right', width: '4.5rem', class: 'meter-electric-column' },
  { key: 'status', label: '状态', width: '8rem' },
]

const priceFor = (type, key = 'unit_price') => {
  const price = rows.value.flatMap((row) => row[type]?.[key]).find((value) => value !== null && value !== undefined)
  return price === undefined ? null : Number(price)
}
// 水费单价展示的是当前配置（新录按它算）；已录记录各自保留快照单价
const priceSummary = computed(() => ({
  water: priceFor('water', 'default_adult_price'),
  waterChild: priceFor('water', 'default_child_price'),
  electric: priceFor('electric'),
}))

// ---------- 水费（按大人、小孩数每月计）：格子状态与金额预览的规则在 utils/meterWater ----------
const updateWater = (cell, patch) => {
  if (cell.locked || loading.value || saving.value) return
  Object.assign(cell, patch)
  cell.error = null
  saveResult.value = null
}

const waterItem = (row) => checkWaterItem(row, meta.limits?.moneyMax)

// 水费格 / 电表格是独立组件（components/meter）：它们只渲染与发事件，改值、删除、Enter 跳格
// 都回到这里处理，因为保存状态（loading / saving / saveResult）在页面上。
// 下面两个函数给出一格要的全部 props 与事件，模板里 v-bind 一次。
const inputLabel = (row) => `${row.room_no}${segmentLabel(row) ? `（${segmentLabel(row)}）` : ''}`
const waterBind = (row) => ({
  row,
  label: inputLabel(row),
  disabled: cellDisabled(row.water),
  moneyMax: meta.limits?.moneyMax,
  onUpdate: (patch) => updateWater(row.water, patch),
  onRemove: () => removeWater(row),
  onEnter: onMeterEnter,
})
const readingBind = (row) => ({
  cell: row.electric,
  label: `${inputLabel(row)}本次度读数`,
  disabled: cellDisabled(row.electric),
  max: meta.limits?.readingMax,
  onChange: (value) => updateCell(row.electric, value),
  onEnter: onMeterEnter,
})

const removeWater = async (row) => {
  const cell = row.water
  if (!waterHasRecord(cell) || cell.locked || saving.value || loading.value) return
  const confirmed = await confirmAction(`删除 ${row.room_no} 本月的水费记录（${money(cell.amount)}）？删除后不能恢复；已出账的会同步从账单里扣掉。`, {
    title: '删除水费记录',
    tone: 'danger',
    confirmLabel: '删除',
    cancelLabel: '不删了',
  })
  if (!confirmed || !mounted) return
  const id = cell.charge_id
  const version = loadVersion
  saving.value = true
  try {
    await deleteWaterCharge(id)
    if (!mounted || version !== loadVersion || cell.charge_id !== id) return
    Object.assign(cell, { charge_id: null, adults: null, children: null, adult_price: null, child_price: null, amount: null, mode: null })
    // 删除后不再自动预填，留空即「本月不录」；需要时可重新填写
    Object.assign(cell, { editMode: 'persons', editAdults: null, editChildren: 0, editAmount: null, error: null })
    cell.__baseline = { mode: 'persons', adults: null, children: 0, amount: null }
    saveResult.value = null
    notify.success('水费记录已删除')
  } catch (e) {
    if (!handledByRequestLayer(e)) notify.error('删除失败，请稍后重试')
  } finally {
    saving.value = false
  }
}

const isCellChanged = isReadingChanged

const cellDisabled = (cell) => Boolean(cell.locked || loading.value || saving.value)
const contextMatchesLoaded = computed(() =>
  loadedPeriod.value === period.value && loadedCourtyardId.value === (courtyardId.value || null)
)

// 逐户模式只提交当前这户，保存成功后自动进入下一户；整页模式沿用原来的批量提交。
const saveRows = computed(() => entryMode.value === 'guided' ? (guidedRow.value ? [guidedRow.value] : []) : visibleRows.value)
const discardRows = computed(() => entryMode.value === 'guided' ? saveRows.value : rows.value)
const allDirtyCount = computed(() =>
  rows.value.reduce((acc, row) => acc + (waterState(row.water) === 'dirty' ? 1 : 0) + (isCellChanged(row.electric) ? 1 : 0), 0)
)
// 筛选房间后仅保存可见项目；离开页面仍检查整页的未保存输入。
// 抄表页顶部：四格把「这一页有多少间处于哪种状态」一次说清。
// 与下面的 status chip 语义不同 —— 那几个讲的是「我改了什么、还没保存什么」，
// 这四个讲的是整页快照。判定优先级与表格里的 renderStatus 保持一致（锁定 > 预填 > 未填 > 已录入）。
// 「录完没有」以后端的 row.missing 为准；以前这里从格子推断，水费预填一保存，没抄电表的户也算「已录入」
const roomTally = computed(() => {
  const list = rows.value || []
  const tally = { total: list.length, done: 0, prefill: 0, locked: 0, blank: 0 }
  for (const row of list) {
    if ([row.water, row.electric].some((cell) => cell?.locked)) { tally.locked++; continue }
    if (waterState(row.water) === 'prefill') { tally.prefill++; continue }
    if (rowMissing(row)) { tally.blank++; continue }
    tally.done++
  }
  return tally
})
function rowHasEdits(row) {
  return isCellChanged(row.electric) || ['dirty', 'prefill'].includes(waterState(row.water))
}
const allEntered = computed(() => Boolean(
  !loading.value && !loadError.value && rows.value.length && !roomFilter.value && !leaseFilter.value
  && loadedPeriod.value === period.value && rows.value.every((row) => !rowMissing(row)) && !allDirtyCount.value,
))

const dirtyCount = computed(() =>
  saveRows.value.reduce((acc, row) => acc + (waterState(row.water) === 'dirty' ? 1 : 0) + (isCellChanged(row.electric) ? 1 : 0), 0)
)
const hiddenDirtyCount = computed(() => allDirtyCount.value - dirtyCount.value)
const pendingWaterCount = computed(() => saveRows.value.filter((row) => waterState(row.water) === 'prefill').length)
const lockedCount = computed(() => saveRows.value.reduce((acc, row) => acc + Number(Boolean(row.water.locked)) + Number(Boolean(row.electric.locked)), 0))
const saveCount = computed(() => dirtyCount.value + pendingWaterCount.value)
const showReturn = computed(() => Boolean(returnReady.value && returnBillId.value && !allDirtyCount.value))

// 编辑值与原值对比，标记 changed
const bindEdit = (cell) => {
  cell.edit = cell.reading
  cell.__original = cell.reading
  cell.warning = cell.usage_warning || null
  cell.error = null
}

const updateCell = (cell, value) => {
  if (cell.locked || loading.value || saving.value) return
  cell.edit = value
  cell.error = null
  saveResult.value = null
}

// Enter 跳到下一个可编辑的抄表输入框（像 Excel 一样连续录入），最后一格则失焦。
// 过滤 offsetParent 为 null 的节点：隐藏的移动端卡片输入框不能进入焦点链，否则跳格中断
const onMeterEnter = (e) => {
  const inputs = [...new Set([
    ...document.querySelectorAll('input[data-meter-input]:not([disabled])'),
    ...document.querySelectorAll('.meter-input input:not([disabled])'),
  ])].filter((i) => i.offsetParent !== null)
  const idx = inputs.indexOf(e.target)
  if (idx === -1) return
  const next = inputs[idx + 1]
  if (next) next.focus()
  else e.target.blur()
}

const requestParams = () => ({
  period: period.value,
  courtyard_id: courtyardId.value || undefined,
})

const normalizeRows = (data) => (Array.isArray(data) ? data : []).map((row) => {
  row.water = row.water || {}
  bindWater(row.water)
  bindEdit(row.electric)
  return row
})

const load = async () => {
  const version = ++loadVersion
  const snapshot = requestParams()
  loading.value = true
  loadError.value = null
  saveResult.value = null
  // 旧账期的数据不能在新请求完成前继续留在输入框里，避免误把旧 rows 写入新账期。
  rows.value = []
  try {
    const data = await getMeterSheet(snapshot)
    if (!mounted || version !== loadVersion) return
    rows.value = normalizeRows(data)
    loadedPeriod.value = snapshot.period
    loadedCourtyardId.value = snapshot.courtyard_id || null
    if (entryMode.value === 'guided') landOnFirstMissing()
  } catch (e) {
    // 抄表是现场作业，网络抖动后必须能就地重试，不能让整个表空掉
    if (mounted && version === loadVersion) loadError.value = e
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

// 「重新加载」会清掉页面上的输入：有没保存的改动时先问，和切换账期同一个确认
const reloadSheet = async () => {
  if (saving.value) return
  if (periodInput.value?.commit && !periodInput.value.commit()) return
  if (await confirmDiscard()) load()
}

// 保存后只把「还缺什么、锁没锁」重新问一遍后端，不动正在填的格子
const refreshMissing = async () => {
  const snapshot = { period: loadedPeriod.value, courtyard_id: loadedCourtyardId.value || undefined }
  const version = loadVersion
  try {
    const data = await getMeterSheet(snapshot)
    if (!mounted || version !== loadVersion) return
    const fresh = new Map((Array.isArray(data) ? data : []).map((row) => [rowKey(row), row]))
    rows.value.forEach((row) => {
      const next = fresh.get(rowKey(row))
      if (next) { row.missing = next.missing || []; row.locked = Boolean(next.locked) }
    })
  } catch { /* 只是刷新状态，失败不打扰；下次加载会再取 */ }
}

const errorKey = (error) => (error?.lease_id != null ? `${error.room_id}:${error.meter_type}:${error.lease_id}` : `${error?.room_id}:${error?.meter_type}`)
const errorMessage = (error) => {
  if (typeof error?.error === 'string') return error.error
  if (error?.error?.message) return error.error.message
  if (error?.message) return error.message
  return '保存失败'
}

const applyElectric = (items, result) => {
  const errors = new Map((result?.errors || []).map((error) => [errorKey(error), errorMessage(error)]))
  const warnings = new Map((result?.warnings || []).map((warning) => [errorKey(warning), warning]))
  const reportedSaved = Number(result?.created || 0) + Number(result?.updated || 0)
  const complete = reportedSaved === items.length - errors.size
  let failed = 0
  let uncertain = 0
  for (const item of items) {
    const row = rows.value.find((candidate) => candidate.room_id === item.room_id && (candidate.lease_id ?? undefined) === item.lease_id)
    const cell = row?.[item.meter_type]
    if (!cell) continue
    // 错误带 lease_id 时精确到段；没带时按房间+表归属——同房同表两段都改了又分不清是哪段失败，
    // 就两段都保留为未保存（重提同一读数是幂等更新），宁可多提交一次也不把失败项标成已保存
    const error = errors.get(errorKey({ ...item, lease_id: item.lease_id })) ?? errors.get(errorKey({ room_id: item.room_id, meter_type: item.meter_type }))
    if (error) {
      failed += 1
      // 失败输入与原值都保留，下一次保存只会重试这一项。
      cell.error = error
    } else if (!complete) {
      uncertain += 1
      cell.error = '保存结果不完整，请重新加载后核对'
    } else {
      cell.reading = item.reading
      cell.__original = item.reading
      cell.warning = warnings.get(errorKey({ ...item, lease_id: item.lease_id })) || null
      cell.error = null
    }
  }
  return { saved: complete ? reportedSaved : 0, failed: Math.max(failed, errors.size), uncertain }
}

const applyWater = (items, result) => {
  const saved = new Map((result?.saved || []).map((charge) => [charge.lease_id, charge]))
  // 水费错误按 lease_id 定位（每行就是一份合同）
  const errors = new Map((result?.errors || []).map((error) => [error.lease_id, errorMessage(error)]))
  let failed = 0
  for (const item of items) {
    const row = rows.value.find((candidate) => candidate.lease_id === item.lease_id)
    if (!row) continue
    const cell = row.water
    const error = errors.get(item.lease_id)
    const charge = saved.get(item.lease_id)
    if (error || !charge) {
      failed += 1
      cell.error = error || '保存结果未返回，请重新加载后核对'
      continue
    }
    Object.assign(cell, {
      charge_id: charge.id,
      adults: charge.adults ?? null,
      children: charge.children ?? null,
      adult_price: charge.adult_price ?? null,
      child_price: charge.child_price ?? null,
      amount: charge.amount ?? null,
      mode: charge.mode,
      locked: Boolean(charge.locked),
    })
    bindWater(cell)
  }
  return { saved: saved.size, failed: Math.max(failed, errors.size) }
}

const save = async () => {
  // PeriodInput 的草稿可能尚未触发 blur。先提交一次，避免无效草稿仍把旧账期的数据保存出去。
  if (periodInput.value?.commit && !periodInput.value.commit()) return
  if (saving.value || loading.value) return
  if (!contextMatchesLoaded.value) {
    notify.warning('抄表数据正在切换，请等待新账期加载完成')
    return
  }

  const electricItems = []
  const waterItems = []
  let invalid = 0
  saveRows.value.forEach((row) => {
    // 按行带上本段的 lease_id：同月两段时后端据此写到正确的那一段，不靠读数日期猜
    if (isCellChanged(row.electric)) electricItems.push({ room_id: row.room_id, lease_id: row.lease_id ?? undefined, meter_type: 'electric', reading: row.electric.edit, billing_month: loadedPeriod.value })
    if (['dirty', 'prefill'].includes(waterState(row.water))) {
      const { item, error } = waterItem(row)
      if (error) {
        invalid += 1
        row.water.error = error
      } else {
        waterItems.push(item)
      }
    }
  })
  if (!electricItems.length && !waterItems.length) {
    if (invalid) {
      saveResult.value = { saved: 0, failed: invalid, uncertain: 0 }
      notify.warning(`${invalid} 项水费填写有误，请按提示修正后重试`)
    }
    return
  }

  const saveContext = { period: loadedPeriod.value, courtyardId: loadedCourtyardId.value }
  const stale = () => !mounted || !contextMatchesLoaded.value || saveContext.period !== loadedPeriod.value || saveContext.courtyardId !== loadedCourtyardId.value
  saving.value = true
  saveResult.value = null
  try {
    // 电费与水费是两个接口，各自的错误分别标到对应格子；一个失败不影响另一个的结果落地
    const [electric, water] = await Promise.allSettled([
      electricItems.length ? batchMeter({ period: saveContext.period, items: electricItems }) : null,
      waterItems.length ? batchWaterCharges({ period: saveContext.period, items: waterItems }) : null,
    ])
    // 保存期间即使用户通过其它方式改变了筛选条件，也不把旧结果落到新上下文。
    if (stale()) return

    let savedCount = 0
    let failedCount = invalid
    let uncertainCount = 0
    const requestErrors = []
    if (electricItems.length) {
      if (electric.status === 'fulfilled') {
        const outcome = applyElectric(electricItems, electric.value)
        savedCount += outcome.saved
        failedCount += outcome.failed
        uncertainCount += outcome.uncertain
      } else {
        requestErrors.push(electric.reason)
        uncertainCount += electricItems.length
        for (const item of electricItems) {
          const row = rows.value.find((candidate) => candidate.room_id === item.room_id && (candidate.lease_id ?? undefined) === item.lease_id)
          if (row) row.electric.error = '保存请求失败，结果未确认；请核对后重试'
        }
      }
    }
    if (waterItems.length) {
      if (water.status === 'fulfilled') {
        const outcome = applyWater(waterItems, water.value)
        savedCount += outcome.saved
        failedCount += outcome.failed
      } else {
        requestErrors.push(water.reason)
        uncertainCount += waterItems.length
        for (const item of waterItems) {
          const row = rows.value.find((candidate) => candidate.lease_id === item.lease_id)
          if (row) row.water.error = '保存请求失败，结果未确认；请核对后重试'
        }
      }
    }

    saveResult.value = { saved: savedCount, failed: failedCount, uncertain: uncertainCount }
    // 网络失败时保持所有未保存输入，避免一次刷新让现场录入丢失。
    // 请求错误已由请求层提示过，这里只兜底非请求异常，避免同一错误弹两条。
    if (requestErrors.some((error) => !handledByRequestLayer(error))) notify.error('抄表保存失败，请稍后重试')
    if (requestErrors.length) return
    if (failedCount || uncertainCount) {
      const issues = [failedCount ? `${failedCount} 项失败` : null, uncertainCount ? `${uncertainCount} 项结果未确认` : null].filter(Boolean).join('，')
      notify.warning(`已保存 ${savedCount} 项，${issues}，请按提示${uncertainCount ? '核对' : '修正'}后重试`)
    } else {
      if (returnBillId.value && (roomFilter.value || leaseFilter.value) && (electricItems.length || waterItems.length)) returnReady.value = true
      notify.success(`已保存 ${savedCount} 项`)
      // 逐户抄表：先记下「下一户」是谁再刷新。开着「只看没录的」时，刚存好的这户会从列表里消失，
      // 序号原地不动就已经指着下一户了，再往前走一格就漏掉一户
      const following = entryMode.value === 'guided' ? orderedRows.value[guidedIndex.value + 1] : null
      const followingKey = following ? rowKey(following) : null
      await refreshMissing()
      if (followingKey) {
        const at = orderedRows.value.findIndex((row) => rowKey(row) === followingKey)
        if (at >= 0) guidedIndex.value = at
      }
    }
  } finally {
    saving.value = false
  }
}

const confirmDiscard = async () => {
  if (!allDirtyCount.value) return true
  return confirmAction('当前抄表有未保存修改，切换后这些修改会被丢弃。', {
    title: '未保存修改',
    confirmLabel: '丢弃修改',
    cancelLabel: '继续编辑',
    tone: 'warning',
  })
}

// 撤销一两处改动不必问；撤销一大片（现场录了十几户）先确认，这一下误触最心疼
const askDiscard = async () => {
  if (dirtyCount.value > 1) {
    const sure = await confirmAction(`撤销这 ${dirtyCount.value} 项改动？撤销后要重新录。`, {
      title: '撤销改动', confirmLabel: '撤销改动', cancelLabel: '留着', tone: 'warning',
    })
    if (!sure) return
  }
  discardChanges()
}

const discardChanges = () => {
  saveResult.value = null
  // 逐户模式只撤销当前提交范围；整页模式恢复整页，包含房间筛选时暂时隐藏的输入。
  discardRows.value.forEach((row) => {
    row.electric.edit = row.electric.__original
    row.electric.error = null
    const base = row.water.__baseline || {}
    Object.assign(row.water, { editMode: base.mode || 'persons', editAdults: base.adults ?? null, editChildren: base.children ?? 0, editAmount: base.amount ?? null, error: null })
  })
}

const onContextChange = async () => {
  if (saving.value) return
  if (!(await confirmDiscard())) {
    // v-model 已先更新，取消时恢复到最近一次成功加载的上下文。
    if (loadedPeriod.value !== null) period.value = loadedPeriod.value
    courtyardId.value = loadedCourtyardId.value
    return
  }
  returnReady.value = false
  await load()
}

onBeforeRouteLeave(async () => {
  if (saving.value) {
    notify.warning('抄表正在保存，请完成后再离开')
    return false
  }
  return confirmDiscard()
})

watch(() => [route?.query?.room_id, route?.query?.lease_id, route?.query?.courtyard_id, route?.query?.return_bill_id], async ([roomId, leaseId, nextCourtyard]) => {
  roomFilter.value = queryId(roomId)
  leaseFilter.value = queryId(leaseId)
  returnReady.value = false
  saveResult.value = null
  const target = queryId(nextCourtyard)
  if (target && target !== courtyardId.value) {
    courtyardId.value = target
    await onContextChange()
  }
})

// 页面开着时切到简洁模式：跟着换成逐户抄表
watch(simpleMode, (on) => {
  if (on && entryMode.value !== 'guided') setEntryMode('guided')
})
onMounted(async () => {
  mounted = true
  await meta.ensure()
  if (mounted) await load()
})

// 刷新、关标签页、接受版本更新也要拦：抄表是现场批量录入，一页几十格，最容易丢的就是这种场景（C-09）
const hasUnsaved = () => saving.value || allDirtyCount.value > 0
const beforeUnload = (event) => {
  if (!hasUnsaved()) return
  event.preventDefault()
  event.returnValue = ''
}
window.addEventListener('beforeunload', beforeUnload)
const unregisterUnsaved = registerUnsaved(hasUnsaved)

onBeforeUnmount(() => {
  mounted = false
  loadVersion += 1
  window.removeEventListener('beforeunload', beforeUnload)
  unregisterUnsaved()
})
</script>

<style scoped>
/* 用电量：上次读数 → 本次读数，下面一行写用了几度。读数不换行（3268 拆成 326 / 8 就看不懂了） */
.usage-flow { display: grid; justify-items: end; gap: var(--sp-05); }
.flow-pair { white-space: nowrap; color: var(--text-title); font-weight: 600; }
.flow-used { white-space: nowrap; color: var(--text-secondary); font-size: var(--fs-xs); }
.electric-prev { flex: none; white-space: nowrap; }

/* 改动过的读数格：琥珀描边 + 左上角角标。
   原来只有顶部「N 项未保存」的总数 —— 在十几行的抄表表里，房东改完根本看不出
   是哪几格改了，只能自己逐行对照。角标是形状，不只靠颜色，灰度截图也读得出。

   注意：UInputNumber 的 class 落在 data-slot="root" 的外层容器上（内部 input 是
   data-slot="base"），所以描边要加在 .meter-input 上，不能去 :deep() 找内部元素 ——
   项目里根本没有 .app-input 这个类，之前那版规则匹配不到任何东西。 */
.meter-input-wrap { position: relative; }
/* 双保险：既走 Nuxt UI 自己的变量通道（--ui-*，项目就是用它统一控件外观的），
   也直接压 border/background，防止组件用的是 ring 而不是 border。 */
.meter-input.is-dirty {
  --ui-border: var(--primary); --ui-border-muted: var(--primary); --ui-bg: var(--primary-light);
  border-color: var(--primary); background-color: var(--primary-light); font-weight: 650;
}
.meter-input.is-dirty :deep(input) { color: var(--text-title); font-weight: 650; }
.meter-input-wrap.is-dirty::before {
  content: ''; position: absolute; top: 0; left: 0; z-index: 1;
  width: var(--sp-05); height: var(--sp-05);
  border-radius: 0 0 var(--radius-xs) 0; background: var(--primary);
}


/* 四色计数条：格与格之间露出 2px 底色当分隔线（不画边框），每格左侧一道语义色标。
   零值也占位 —— 这四格是快照不是操作入口，「0 间未录入」本身就是该知道的信息。 */
.counters { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--sp-05);
  flex: 1 1 100%; background: var(--line-soft); border-radius: var(--radius-sm); overflow: hidden; }
.ct { background: var(--card); padding: var(--sp-15) var(--sp-2); position: relative; min-width: 0; align-self: start; }
.ct::before { content: ''; position: absolute; inset-block: 0; inset-inline-start: 0; width: var(--sp-05);
  background: var(--line); }
.ct.done::before { background: var(--success); }
.ct.prefill::before { background: var(--info); }
.ct.locked::before { background: var(--neutral); }
.ct span { display: block; font-size: var(--fs-xs); line-height: 1.3; color: var(--text-muted); font-weight: 500; }
/* 数字与单位要同一行：b 用 inline-block，后面的「间」才不会掉到下一行 */
.ct b { display: inline-block; margin-top: var(--sp-05); font-size: var(--fs-kpi); font-weight: 700; letter-spacing: -.03em; line-height: 1.15; color: var(--text-title); }
.ct i { font-style: normal; font-size: var(--fs-xs); color: var(--text-muted); margin-left: var(--sp-05); line-height: 1.15; }
.ct.done b { color: var(--success); }
/* 「还没录」是开关：点了只看没录完的户 */
.ct.blank { border: 0; color: inherit; font: inherit; text-align: start; cursor: pointer; transition: background-color var(--dur-fast) var(--ease-out); }
.ct.blank::before { background: var(--warning); }
.ct.blank:hover:not(:disabled) { background: var(--fill-hover); }
.ct.blank.is-on { background: var(--warning-soft); }
.ct.blank:disabled { cursor: default; }
.ct.blank:disabled::before { background: var(--line); }
.meter-all-done { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-1); margin-bottom: var(--sp-15); padding: var(--sp-15) var(--sp-2); border: 1px solid var(--success-border); border-radius: var(--radius-control); background: var(--success-soft); color: var(--success); font-size: var(--fs-sm); font-weight: 600; }
.meter-all-done span { flex: 1 1 14rem; min-width: 0; }
.ct.prefill b { color: var(--info); }
@media (max-width: 767px) { .counters { grid-template-columns: repeat(2, minmax(0, 1fr)); } .ct { padding: var(--sp-1) var(--sp-15); } }
@media (prefers-reduced-motion: reduce) { .counters { box-shadow: var(--shadow-card); } }

:deep(.meter-table-wrap) { min-width: 0; border: 1px solid var(--line); border-radius: var(--radius-control); }
:deep(.usage) { font-size:var(--fs-xs); color: var(--success); font-weight: 600; }
:deep(.segment-tag) { padding: var(--sp-0) var(--sp-05); border-radius: var(--radius-control); background: var(--info-soft); color: var(--info); font-size: var(--fs-xs); white-space: nowrap; }
:deep(.meter-error) { flex-basis: 100%; color: var(--danger); font-size: var(--fs-xs); text-align: left; }
:deep(.meter-input-wrap) { display: flex; flex-direction: column; align-items: stretch; gap: var(--sp-05); }
:deep(.meter-input-wrap .meter-error) { display: block; }
:deep(.meter-input) {
  width: 100%;
  min-width: 7rem;
}
/* 桌面表格里的电表读数框不必撑满整列（列宽随屏幕变宽时框会拉成一长条），固定一个够输入 7 位读数的宽度 */
:deep(.meter-table-wrap .meter-input) { width: 8rem; }
/* 桌面表格行内的输入框收到 36px，一行才不会被撑高；手机（触屏）保持 44px，见文件末尾的媒体查询 */
:deep(.meter-input input) { min-height: 2.25rem; font-size: var(--fs-md); font-weight: 600; }

:deep(.water-cell) { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-05) var(--sp-1); min-width: 0; }
:deep(.water-cell.locked) { flex-wrap: nowrap; gap: var(--sp-1); }
:deep(.water-mode-group) { display: inline-flex; flex-shrink: 0; overflow: hidden; border: 1px solid var(--border); border-radius: var(--radius-control); }
:deep(.water-mode) { min-height: 2.25rem; padding: 0 var(--sp-1); white-space: nowrap; border: 0; border-right: 1px solid var(--border); background: var(--card); color: var(--text-secondary); font-size: var(--fs-xs); cursor: pointer; }
:deep(.water-mode:last-child) { border-right: 0; }
:deep(.water-mode.active) { background: var(--primary); color: var(--on-primary); }
:deep(.water-mode:disabled), :deep(.water-delete:disabled) { cursor: not-allowed; opacity: .6; }
:deep(.water-input-line) { display: flex; flex-wrap: nowrap; align-items: center; gap: var(--sp-1); min-width: 0; }
:deep(.water-input-line .water-input) { width: 10rem; min-width: 8rem; }
:deep(.headcount-input) { display: inline-flex; align-items: center; gap: var(--sp-05); min-width: 0; }
:deep(.headcount-label) { flex-shrink: 0; color: var(--text-secondary); font-size: var(--fs-xs); white-space: nowrap; }
:deep(.water-input-line .water-count) { width: 6.75rem; min-width: 6rem; }
/* 步进按钮默认把输入框左右各占 48px，6rem 宽的框里数字被挤没了；这里把按钮收到 28px */
:deep(.water-count input), :deep(.meter-table-wrap .meter-input input) { padding-inline: 1.75rem; text-align: center; } /* token-ok: 内边距必须等于下一行压缩后的步进按钮宽 1.75rem */
:deep(.water-count [data-slot="increment"] .app-button), :deep(.water-count [data-slot="decrement"] .app-button),
:deep(.meter-table-wrap .meter-input [data-slot="increment"] .app-button), :deep(.meter-table-wrap .meter-input [data-slot="decrement"] .app-button) { width: 1.75rem; min-width: 1.75rem; }
/* 表格行更紧凑：一条记录一行，行高从 73px 收到 ~56px，水平内边距 16 → 8px 让整张表放进卡片 */
:deep(.meter-table-wrap th), :deep(.meter-table-wrap td) { padding-inline: var(--sp-1); }
:deep(.meter-table-wrap td) { padding-block: var(--sp-1); }
:deep(.meter-table-wrap .meter-water-group) { color: var(--info); background: var(--info-soft); font-weight: 650; }
:deep(.meter-table-wrap .meter-electric-group) { color: var(--primary-ink); background: var(--primary-light); font-weight: 650; }
:deep(.meter-table-wrap th.meter-water-column), :deep(.meter-table-wrap td.meter-water-column) { background: color-mix(in srgb, var(--info-soft) 35%, var(--card)); }
:deep(.meter-table-wrap th.meter-electric-column), :deep(.meter-table-wrap td.meter-electric-column) { background: color-mix(in srgb, var(--primary-light) 35%, var(--card)); }
:deep(.meter-table-wrap .meter-water-group), :deep(.meter-table-wrap .meter-water-start), :deep(.meter-table-wrap .meter-electric-group), :deep(.meter-table-wrap .meter-electric-start) { border-inline-start: 1px solid var(--border); padding-inline-start: var(--sp-2); }
:deep(.meter-table-wrap .meter-electric-start) { padding-inline-end: var(--sp-2); }
:deep(.meter-table-wrap .meter-electric-edit) { padding-inline: var(--sp-2); }
:deep(.meter-table-wrap .meter-electric-usage) { padding-inline: var(--sp-2) var(--sp-1); }
:deep(.meter-table-wrap tbody tr:hover .meter-water-column), :deep(.meter-table-wrap tbody tr:focus-within .meter-water-column) { background: var(--info-soft); }
:deep(.meter-table-wrap tbody tr:hover .meter-electric-column), :deep(.meter-table-wrap tbody tr:focus-within .meter-electric-column) { background: var(--primary-light); }
:deep(.meter-table-wrap tbody tr:focus-within td) { border-bottom-color: var(--primary-soft); box-shadow: inset 0 1px 0 var(--primary-soft); }
:deep(.meter-table-wrap tbody tr:focus-within td:first-child) { background: var(--primary-light); box-shadow: inset 3px 0 0 var(--primary), inset 0 1px 0 var(--primary-soft); }
:deep(.headcount-input.muted .headcount-label), :deep(.headcount-input.muted input) { color: var(--text-muted); font-weight: 400; }
:deep(.water-delete) { flex-shrink: 0; min-height: 2.25rem; white-space: nowrap; padding: 0 var(--sp-1); border: 0; border-radius: var(--radius-control); background: transparent; color: var(--danger); font-size: var(--fs-xs); cursor: pointer; }
:deep(.water-delete:hover:not(:disabled)) { background: var(--danger-soft); }
/* 触屏上步进按钮、水费模式切换、删除都恢复 44px 点击目标（D-18）；压缩到 1.75rem / 2.25rem 只给鼠标用 */
@media (pointer: coarse) {
  :deep(.water-mode), :deep(.water-delete) { min-height: 44px; }
  :deep(.water-count input), :deep(.meter-table-wrap .meter-input input) { padding-inline: 44px; } /* token-ok: 与触屏下的步进按钮同宽 */
  :deep(.water-count [data-slot="increment"] .app-button), :deep(.water-count [data-slot="decrement"] .app-button),
  :deep(.meter-table-wrap .meter-input [data-slot="increment"] .app-button), :deep(.meter-table-wrap .meter-input [data-slot="decrement"] .app-button) { width: 44px; min-width: 44px; min-height: 44px; }
}
:deep(.water-flag) { font-size: var(--fs-xs); text-align: left; }
:deep(.water-flag.pending), .pending-note { color: var(--warning); font-weight: 600; }
.water-row { grid-template-columns: minmax(0, 1fr) auto; }
.water-price { grid-column: 1 / -1; font-size: var(--fs-xs); }
:deep(.water-row .water-cell) { grid-column: 1 / -1; }
.utility-block { min-width: 0; margin-top: var(--sp-2); padding: var(--sp-15); border: 1px solid var(--border); border-radius: var(--radius-control); }
.water-block { background: color-mix(in srgb, var(--info-soft) 35%, var(--card)); }
.electric-block { background: color-mix(in srgb, var(--primary-light) 35%, var(--card)); }
.utility-heading { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--sp-05) var(--sp-1); }
.utility-heading h3 { display: inline-flex; align-items: center; gap: var(--sp-05); font-size: var(--fs-sm); }
.water-block .utility-heading h3 { color: var(--info); }
.electric-block .utility-heading h3 { color: var(--primary-ink); }
.utility-heading > span { color: var(--text-secondary); font-size: var(--fs-xs); }
.utility-total { grid-column: 1 / -1; display: flex; justify-content: space-between; align-items: baseline; gap: var(--sp-1); padding-top: var(--sp-1); border-top: 1px solid var(--line); font-size: var(--fs-xs); color: var(--text-secondary); }
.meter-card:focus-within { border-color: var(--primary-ink); box-shadow: var(--shadow-hover); }
.meter-row {
  display: grid;
  grid-template-columns: minmax(5rem, 1fr) minmax(5rem, auto) minmax(8.5rem, 1.15fr);
  align-items: center;
  gap: var(--sp-1);
  margin-top: var(--sp-1);
}
:deep(.meter-row .meter-input-wrap) { grid-column: 3; min-width: 0; }
:deep(.meter-row .meter-input) { width: 100%; min-width: 0; }
:deep(.meter-name) { font-size:var(--fs-sm); font-weight: 600; }
.meter-room-cell { display: flex; align-items: center; gap: var(--sp-1); min-width: 0; }
.meter-room-cell .text-muted { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
/* 抄表页的状态条：这页的主体是「现在有哪些项还没弄」，所以状态要一眼可分。
   每项一个语义底色 chip + StateMarker 圆点，颜色和形状双编码，色觉障碍/灰度截图都能读。
   仍只显示需要注意的项——不画「0 项未录入」那种死像素。 */
.context-status { display: flex; flex-wrap: wrap; gap: var(--sp-1); margin-bottom: var(--sp-2); }
.context-status .status-item {
  display: inline-flex; align-items: center; gap: var(--sp-05);
  padding: var(--sp-05) var(--sp-15); border-radius: var(--radius-control);
  font-size: var(--fs-sm); font-weight: 620; white-space: nowrap;
}
.status-warn { background: var(--warning-soft); color: var(--warning); }
.status-info { background: var(--info-soft); color: var(--info); }
.status-neutral { background: var(--fill); color: var(--text-secondary); }
.status-ok { background: var(--success-soft); color: var(--success); }
/* 表格单元格里的状态条仍要横向排布（一条格里可能有多个状态），所以保留 inline-flex + gap */
.meter-status { display: inline-flex; flex-wrap: wrap; align-items: center; gap: var(--sp-05) var(--sp-1); color: var(--text-secondary); font-size: var(--fs-xs); }
.status-item { display: inline-flex; align-items: center; gap: var(--sp-05); white-space: nowrap; }
.meter-save-result { margin-top: var(--sp-2); padding: var(--sp-1) var(--sp-15); color: var(--success); background: var(--success-soft); border: 1px solid var(--line); border-radius: var(--radius-control); font-size: var(--fs-sm); }
.meter-save-result.has-issues { color: var(--warning); background: var(--warning-soft); }
.meter-prices { margin-inline-start: auto; color: var(--text-secondary); font-size: var(--fs-xs); white-space: nowrap; }
.meter-enter-help { white-space: nowrap; }
.meter-entry-mode { display: inline-flex; align-items: center; flex-wrap: wrap; gap: var(--sp-05); min-height: 2.5rem; }
.mode-label { color: var(--text-secondary); font-size: var(--fs-sm); }
.mode-button { min-height: 2.5rem; padding: 0 var(--sp-1); border: 1px solid var(--line); border-radius: var(--radius-control); background: var(--card); color: var(--text-body); font-size: var(--fs-sm); cursor: pointer; }
.mode-button:hover { border-color: var(--primary); color: var(--text-title); }
.mode-button.active { border-color: var(--primary); background: var(--primary-light); color: var(--primary-ink); font-weight: 650; }
.mode-button:focus-visible { outline: 2px solid var(--primary-ink); outline-offset: -2px; }
.guided-meter { display: grid; gap: var(--sp-2); min-width: 0; }
.meter-options { margin-bottom: var(--sp-2); }
.meter-options > summary { padding-block: var(--sp-15); color: var(--primary-ink); font-size: var(--fs-md); cursor: pointer; }
.guided-nav { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); padding: var(--sp-15) var(--sp-2); border: 1px solid var(--line); border-radius: var(--radius-control); background: var(--fill); }
.guided-progress { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--sp-1); min-width: 0; font-size: var(--fs-md); }
.guided-progress strong { font-size: var(--fs-section); }
.guided-progress > span { color: var(--text-secondary); }
.guided-nav-actions { display: flex; flex-wrap: wrap; gap: var(--sp-05); }
.guided-card { display: grid; gap: var(--sp-2); padding: var(--sp-25); border: 2px solid var(--primary); border-radius: var(--radius); background: var(--card); box-shadow: var(--shadow-card); }
.guided-card-head { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); min-width: 0; }
.guided-card-head .meter-room-cell { font-size: var(--fs-section); }
.guided-last-reading { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--sp-1) var(--sp-2); padding: var(--sp-15) var(--sp-2); border-radius: var(--radius-control); background: var(--fill); }
.guided-last-reading > span:first-child { color: var(--text-secondary); font-size: var(--fs-sm); }
.guided-last-reading strong { font-size: var(--fs-hero); line-height: 1.1; }
.guided-last-reading > span:last-child { flex: 1 1 100%; font-size: var(--fs-sm); }
.guided-section { display: grid; gap: var(--sp-1); padding-top: var(--sp-15); border-top: 1px solid var(--line-soft); }
.guided-section :deep(.water-cell) { align-items: flex-start; }
.guided-amount, .guided-electric-line { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); min-width: 0; }
.guided-amount { padding-top: var(--sp-1); color: var(--text-secondary); }
.guided-electric-line :deep(.meter-input-wrap) { flex: 1 1 15rem; max-width: 22rem; }
.guided-electric-line :deep(.amount-value) { margin-inline-start: auto; }
.guided-usage { display: grid; gap: var(--sp-05); color: var(--text-secondary); font-size: var(--fs-sm); }
.guided-usage strong { color: var(--success); font-size: var(--fs-md); }
.guided-alert { display: flex; align-items: flex-start; gap: var(--sp-05); margin: 0; padding: var(--sp-1) var(--sp-15); border-radius: var(--radius-control); font-size: var(--fs-sm); line-height: 1.5; }
.guided-alert.danger { border: 1px solid var(--danger-border); background: var(--danger-soft); color: var(--danger); }
.guided-alert.warning { border: 1px solid var(--warning-border); background: var(--warning-soft); color: var(--warning); }
.guided-card-actions { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); padding-top: var(--sp-1); border-top: 1px solid var(--line-soft); }
.guided-order-list { border: 1px solid var(--line); border-radius: var(--radius-control); background: var(--card); }
.guided-order-list > summary { padding: var(--sp-15) var(--sp-2); color: var(--primary-ink); font-size: var(--fs-md); font-weight: 600; cursor: pointer; }
.guided-order-hint { margin: var(--sp-0) var(--sp-2) var(--sp-1); font-size: var(--fs-xs); }
.guided-order-list ol { max-height: 16rem; margin: var(--sp-0); padding: var(--sp-0); overflow-y: auto; list-style: none; border-top: 1px solid var(--line-soft); }
.guided-order-list li { display: flex; align-items: center; gap: var(--sp-05); padding-inline-end: var(--sp-1); border-bottom: 1px solid var(--line-soft); }
/* 拖动时：被拖的那行变淡，落点那行的上边（往上拖）或下边（往下拖）画一条主色线 */
/* 拖动：按住的这一行浮起来跟着手走（位移由 useDragReorder 直接写，不带过渡），
   别的行滑开让出落点——空出来的那一格就是落点，不再另画插入线 */
.guided-order-list li { position: relative; background: var(--card); transition: transform var(--dur-base) var(--ease-out), box-shadow var(--dur-fast) var(--ease-out); }
.guided-order-list li.is-dragging { z-index: 2; transition: box-shadow var(--dur-fast) var(--ease-out); box-shadow: var(--shadow-overlay); }
.order-grip { display: grid; flex: none; place-items: center; width: var(--control-height); min-height: var(--control-height); color: var(--text-muted); cursor: grab; touch-action: none; user-select: none; }
.order-grip:active { cursor: grabbing; }
.order-grip.is-disabled { opacity: .35; cursor: not-allowed; }
.guided-order-list li:last-child { border-bottom: 0; }
.guided-order-list li.is-current { background: linear-gradient(var(--primary-light), var(--primary-light)), var(--card); }
.order-jump { display: flex; flex: 1; min-width: 0; align-items: center; gap: var(--sp-15); min-height: var(--control-height); padding: var(--sp-05) var(--sp-2); text-align: start; cursor: pointer; }
.order-no { flex: none; min-width: 1.5rem; color: var(--text-muted); font-size: var(--fs-sm); text-align: end; }
.order-tenant { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text-body); }
.guided-order-list li.is-current .order-tenant, .guided-order-list li.is-current .order-no { color: var(--text-title); font-weight: 650; }
.order-state { flex: none; padding: var(--sp-0) var(--sp-1); border-radius: var(--radius-sm); font-size: var(--fs-xs); white-space: nowrap; }
.order-state.is-blank { background: var(--warning-soft); color: var(--warning); }
.order-state.is-done { background: var(--success-soft); color: var(--success); }
.order-state.is-locked { background: var(--fill); color: var(--text-secondary); }
.order-move { display: inline-flex; flex: none; gap: var(--sp-0); }
.guided-order-actions { display: flex; align-items: center; flex-wrap: wrap; gap: var(--sp-05); }
.guided-order-actions > span { margin-inline-end: var(--sp-05); font-size: var(--fs-sm); }
.context-panel { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-1) var(--sp-2); padding: var(--sp-15); background: var(--fill); border: 1px solid var(--border); border-radius: var(--radius-control); }
.context-panel > * { min-width: 0; }
.context-panel > :nth-child(1) { flex: 0 0 13rem; }
.context-panel > :nth-child(2) { flex: 0 1 var(--period-control-width); }
.context-panel > .context-status { flex: 1 1 100%; }
.meter-save-bar { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); margin-top: var(--sp-2); padding: var(--sp-15) var(--sp-2); background: var(--card); border: 1px solid var(--line); border-radius: var(--radius); box-shadow: var(--shadow-card); }
@media (max-width: 767px) {
  :deep(.meter-input input) { min-height: 2.75rem; font-size: max(var(--fs-input-mobile), var(--fs-md)); }
  :deep(.water-mode), :deep(.water-delete) { min-height: 2.75rem; }
  :deep(.water-input-line) { flex-wrap: wrap; gap: var(--sp-1); }
  .context-panel > :nth-child(1), .context-panel > :nth-child(2) { flex: 1 1 8rem; }
  .meter-row { grid-template-columns: minmax(5rem, 1fr) minmax(0, 1fr); }
  :deep(.meter-row .meter-input-wrap) { grid-column: 2; }
  :deep(.meter-row .usage) { grid-column: 1; }
  :deep(.meter-row .amount-value) { grid-column: 2; justify-self: end; }
  .meter-save-bar { position: sticky; bottom: var(--sp-1); flex-wrap: wrap; }
  /* 手机上保存只走底部吸附条，顶部不再放一个重复的按钮 */
  .meter-header-save { display: none; }
  .meter-prices, .meter-enter-help { display: none; }
  .meter-entry-mode { flex: 1 1 100%; }
  .guided-nav, .guided-card-head, .guided-card-actions { align-items: stretch; flex-direction: column; }
  .guided-nav-actions { justify-content: stretch; }
  .guided-nav-actions :deep(button) { flex: 1 1 0; }
  .guided-card { padding: var(--sp-2); }
  .guided-electric-line { align-items: stretch; flex-wrap: wrap; }
  .guided-electric-line :deep(.meter-input-wrap) { flex-basis: 100%; max-width: none; }
  .guided-electric-line :deep(.amount-value) { margin-inline-start: 0; }
}
@media (max-width: 430px) {
  .context-panel > :nth-child(1), .context-panel > :nth-child(2) { flex: 1 1 100%; }
  .meter-row { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  :deep(.meter-row .meter-input-wrap) { grid-column: 1 / -1; grid-row: 2; }
  :deep(.meter-row .usage) { grid-column: 1; grid-row: 3; }
  :deep(.meter-row .amount-value) { grid-column: 2; grid-row: 3; }
}
</style>
