<template>
  <DialogPanel
    v-model="visible"
    title="退租结算"
    description="退租将按日折算当期租金、结算水电，房屋押金与电费押金一并抵扣欠款后退还，并释放房间"
    width="680px"
    :busy="saving"
    :closable="!saving"
    :dirty="!result && dirty"
  >
    <template v-if="lease && !result">
      <div class="checkout-warning" role="alert">
        <span class="warning-icon" aria-hidden="true">!</span>
        <span>填好退租日期、电表读数、本月水费和赔偿，下面会算出该退多少。这份合同所有没交的钱（含之前手工开的赔偿、报修费）都先从押金里扣。确认后合同结束、房间空出来，不能撤回。</span>
      </div>
      <div class="checkout-summary">
        <div class="summary-person">
          <span class="summary-label">租客 / 房间</span>
          <strong>{{ lease.tenant_name || '—' }}</strong>
          <span class="text-muted">{{ lease.courtyard_name || '—' }} · {{ lease.room_no || '—' }}</span>
        </div>
        <div class="summary-money">
          <span class="summary-label">实收押金合计</span>
          <span class="summary-value"><AmountValue :value="depositTotalPaid" strong /></span>
          <small class="text-muted deposit-split">房屋 {{ money(houseDepositPaid) }} + 电费 {{ money(electricDepositPaid) }}</small>
        </div>
        <!-- 欠款按结算口径：退租账期及之前的欠缴 + 退租前手工单，取自预览。合同上的 unpaid_amount 还含未收押金和
             未来账期的单，它们退租时作废、不从押金扣，放在这里会让人以为租客欠得更多（C-06） -->
        <div class="summary-money" data-test="summary-arrears">
          <span class="summary-label">结算欠缴</span>
          <strong v-if="preview" class="num" :class="{ 'tone-danger': Number(preview.unpaid_total) > 0 }">{{ money(Math.max(Number(preview.unpaid_total) || 0, 0)) }}</strong>
          <span v-else class="text-muted">按退租日计算</span>
        </div>
      </div>

      <div ref="formRoot" class="checkout-form">
        <UFormField label="退租日期" name="checkout_date" data-field="checkout_date" required :error="fieldError('checkout_date')" hint="最早是起租日，最晚是今天">
          <UInput v-model="form.checkout_date" type="date" :min="lease.start_date" :max="todayStr()" />
        </UFormField>
        <UFormField label="电表读数（搬走这天）" name="electric_reading" data-field="electric_reading" :hint="electricHint">
          <UInputNumber v-model="form.electric_reading" aria-label="电表终读" :min="0" :step="0.1" :step-snapping="false" :format-options="{ maximumFractionDigits: 2 }" placeholder="看一眼电表填上" />
        </UFormField>
        <UFormField label="本月水费" name="water" data-field="water" :hint="waterHint" :error="fieldError('water')">
          <div class="water-fields">
            <div class="segmented-control" role="group" aria-label="本月水费录入方式">
              <button v-for="option in waterModes" :key="option.value" type="button" :class="{ active: waterMode === option.value }" :aria-pressed="waterMode === option.value" :disabled="saving" @click="waterMode = option.value; waterTouched = true">{{ option.label }}</button>
            </div>
            <div v-if="waterMode === 'persons'" class="headcount-fields">
              <UFormField label="大人" name="water_adults"><UInputNumber v-model="waterAdults" aria-label="本月水费大人数" :min="hc.adultsMin" :max="hc.adultsMax" :step="1" /></UFormField>
              <UFormField label="小孩" name="water_children"><UInputNumber v-model="waterChildren" aria-label="本月水费小孩数" :min="hc.childrenMin" :max="hc.childrenMax" :step="1" /></UFormField>
            </div>
            <UInputNumber v-else-if="waterMode === 'amount'" v-model="waterAmount" aria-label="本月水费金额（元）" :min="0" :max="limits.moneyMax" :step="1" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" placeholder="本月水费金额" />
          </div>
        </UFormField>
        <UFormField label="赔偿扣款（元）" name="compensation">
          <UInputNumber v-model="form.compensation" :min="0" :step="50" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" />
        </UFormField>
        <UFormField label="备注" name="remark">
          <UTextarea v-model="form.remark" :rows="3" placeholder="如：墙面损坏扣款说明" />
        </UFormField>
      </div>

      <!-- D3：按当前填写调用 dry_run 预览，不落库 -->
      <section class="checkout-preview" aria-live="polite" data-test="checkout-preview">
        <div class="preview-heading">
          <h3>结算预览</h3>
          <span v-if="previewLoading" class="text-muted">正在计算…</span>
        </div>
        <p v-if="previewHint" class="preview-hint arrive" data-test="preview-hint">{{ previewHint }}</p>
        <template v-if="preview">
          <div class="settle-card preview-card" :class="{ stale: previewLoading }">
            <div class="settle-row"><span>实收押金合计</span><b class="num">{{ money(preview.deposit) }}</b></div>
            <div class="settle-row">
              <span>欠缴账单合计</span>
              <b class="num">−{{ money(settlementArrears(preview)) }}</b>
            </div>
            <div class="settle-row"><span>赔偿扣款</span><b class="num">{{ money(-Number(preview.compensation)) }}</b></div>
            <div v-if="settlementOverpaid(preview) > 0" class="settle-row" data-test="preview-overpaid"><span>{{ preview.refund > 0 ? '多缴（并入退还）' : '多缴（抵扣欠款）' }}</span><b class="num tone-ok">+{{ money(settlementOverpaid(preview)) }}</b></div>
            <div class="settle-divider"></div>
            <div class="settle-row total" data-test="preview-refund">
              <span>{{ preview.refund >= 0 ? '应退租客' : '租客需补缴' }}</span>
              <!-- 结论数字：改赔偿、改水费后原地滚到新数，看得出「变了多少」 -->
              <b class="num" :class="preview.refund >= 0 ? 'tone-ok' : 'tone-danger'"><RollingNumber :text="money(Math.abs(preview.refund))" /></b>
            </div>
            <div class="settlement-formula" data-test="settlement-formula">
              <span>实收押金 {{ money(preview.deposit) }}</span>
              <span>＋多缴 {{ money(settlementOverpaid(preview)) }}</span>
              <span>−欠费 {{ money(settlementArrears(preview)) }}</span>
              <span>−赔偿 {{ money(preview.compensation) }}</span>
              <strong v-if="preview.refund >= 0">＝应退 {{ money(preview.refund) }}</strong>
              <strong v-else>结算差额 −{{ money(Math.abs(preview.refund)) }}；需补缴 {{ money(Math.abs(preview.refund)) }}</strong>
            </div>
            <div v-if="preview.water !== undefined && preview.water !== null" class="text-muted result-note" data-test="preview-water">本月水费 {{ money(preview.water) }} · {{ WATER_SOURCE_LABELS[preview.water_source] || '' }}</div>
            <!-- 末月电费单列：读数留空时这笔电费不收，要让人在确认前看见，而不是退完押金才发现少收了 -->
            <div v-if="preview.electric !== undefined && preview.electric !== null" class="result-note" :class="preview.electric_source === 'none' ? 'result-warning' : 'text-muted'" data-test="preview-electric">
              末月电费 {{ money(preview.electric) }} · {{ ELECTRIC_SOURCE_LABELS[preview.electric_source] || '' }}
            </div>
            <div v-if="preview.occupied_days !== undefined && preview.occupied_days !== null" class="text-muted result-note">当期租金按日折算：{{ preview.occupied_days }} 天 = {{ money(preview.prorated_rent) }}</div>
            <div v-if="preview.refund > 0" class="result-note result-action">{{ isAdmin ? '确认后会开一张押金退还单，把钱退给租客后再登记一下。' : '确认后会开一张押金退还单，退钱后请管理员登记。' }}</div>
            <div v-else-if="preview.refund < 0" class="result-note result-action">确认退租后将用押金抵扣，差额仍需收取。</div>
            <div v-if="preview.note" class="result-warning">{{ preview.note }}</div>
          </div>
          <CheckoutOffsetBills :offset-bills="preview.offset_bills || []" :manual-bills="previewManualBills" />
        </template>
      </section>
    </template>

    <div v-else-if="result" class="settlement-result arrive">
      <div class="result-mark" aria-hidden="true"><span class="draw-check">✓</span></div>
      <h2>退租结算完成</h2>
      <p>合同 {{ result.lease_no }} 已终止，房间已释放</p>
      <div class="settle-card">
        <div class="settle-row"><span>实收押金合计</span><b class="num">{{ money(result.deposit) }}</b></div>
        <div class="settle-row sub"><span>其中房屋押金</span><span class="num">{{ money(resultHouseDeposit) }}</span></div>
        <div class="settle-row sub"><span>其中电费押金</span><span class="num">{{ money(result.electric_deposit ?? 0) }}</span></div>
        <div class="settle-row">
          <span>欠缴账单合计</span>
          <b class="num">−{{ money(settlementArrears(result)) }}</b>
        </div>
        <div class="settle-row"><span>赔偿扣款</span><b class="num">{{ money(-Number(result.compensation)) }}</b></div>
        <div v-if="settlementOverpaid(result) > 0" class="settle-row" data-test="result-overpaid"><span>{{ result.refund > 0 ? '多缴（并入退还）' : '多缴（抵扣欠款）' }}</span><b class="num tone-ok">+{{ money(settlementOverpaid(result)) }}</b></div>
        <div class="settle-divider"></div>
        <div class="settle-row total">
          <span>{{ result.refund >= 0 ? '应退租客' : '租客需补缴' }}</span>
          <b class="num" :class="result.refund >= 0 ? 'tone-ok' : 'tone-danger'">{{ money(Math.abs(result.refund)) }}</b>
        </div>
        <div class="settlement-formula" data-test="settlement-formula">
          <span>实收押金 {{ money(result.deposit) }}</span>
          <span>＋多缴 {{ money(settlementOverpaid(result)) }}</span>
          <span>−欠费 {{ money(settlementArrears(result)) }}</span>
          <span>−赔偿 {{ money(result.compensation) }}</span>
          <strong v-if="result.refund >= 0">＝应退 {{ money(result.refund) }}</strong>
          <strong v-else>结算差额 −{{ money(Math.abs(result.refund)) }}；需补缴 {{ money(Math.abs(result.refund)) }}</strong>
        </div>
        <div class="text-muted result-note">
          当期租金按日折算：{{ result.occupied_days }} 天 = {{ money(result.prorated_rent) }}
          <template v-if="result.bills_created?.length">，已生成账单 {{ result.bills_created.length }} 笔</template>
        </div>
        <div class="text-muted result-note">电费押金与房屋押金一并抵扣欠款后退还</div>
        <div v-if="result.refund_bill_pending !== false && result.refund > 0" class="result-note result-action" data-test="refund-status">{{ isAdmin ? '已开押金退还单。把钱退给租客后，点下面「去登记退款」。' : '已开押金退还单。退钱后请管理员登记退款。' }}</div>
        <div v-else-if="result.refund > 0" class="result-note result-action" data-test="refund-status">押金退还单已处理。</div>
        <div v-else-if="result.refund < 0" class="result-note result-action" data-test="refund-status">押金已优先抵扣欠费，仍需向租客收取差额。</div>
        <div v-else class="text-muted result-note">押金与多缴已抵扣欠费，当前无需退款。</div>
        <div v-if="result.note" class="result-warning">{{ result.note }}</div>
      </div>
      <div class="result-offsets">
        <CheckoutOffsetBills :offset-bills="result.offset_bills || []" :manual-bills="result.manual_offset_bills || []" settled />
      </div>
    </div>

    <template #footer>
      <template v-if="lease && !result">
        <UButton color="neutral" variant="outline" :disabled="saving" @click="visible = false">取消</UButton>
        <!-- 预览还在算时不让提交：看到的应退还是旧数，提交的却是新数，而退租撤不回 -->
        <UButton color="error" :loading="saving" :disabled="previewLoading" data-test="checkout-submit" @click="submit">{{ previewLoading ? '正在计算…' : submitLabel }}</UButton>
      </template>
      <template v-else>
        <UButton color="neutral" variant="outline" data-test="checkout-done" @click="visible = false">完成</UButton>
        <UButton v-if="nextStep" color="primary" data-test="checkout-next" @click="goNext">{{ nextStep.label }}</UButton>
      </template>
    </template>
  </DialogPanel>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { checkoutLease, getRoomDetail, listWaterCharges, previewCheckout } from '../api'
import { notify } from '../services/feedback'
import { money, todayStr } from '../utils/format'
import { useFormSnapshot } from '../utils/formSnapshot'
import { useUserStore } from '../stores/user'
import { sumAmounts } from '../utils/meterMoney'
import { headcountLimits, childrenOrZero, headcountError } from '../utils/headcount'
import { useMetaStore } from '../stores/meta'
import AmountValue from './ui/AmountValue.vue'
import RollingNumber from './ui/RollingNumber.vue'
import CheckoutOffsetBills from './CheckoutOffsetBills.vue'
import DialogPanel from './ui/DialogPanel.vue'

// 入住人数上下限取自后端（GET /config 的 `_limits`，所有者 domain/limits.py）
const hc = computed(headcountLimits)

const props = defineProps({ lease: { type: Object, default: null } })
const emit = defineEmits(['success'])
const visible = defineModel({ type: Boolean, default: false })
const saving = ref(false)
const result = ref(null)
const meta = useMetaStore()
const limits = computed(() => meta.limits || {})
const form = reactive({ checkout_date: todayStr(), compensation: 0, electric_reading: null, remark: '' })
const router = useRouter()
const userStore = useUserStore()
// 登记退款只有管理员能做（ADR-0007）：房管员只告诉他该找谁，不摆一个点了会被拒的按钮
const isAdmin = computed(() => Boolean(userStore.isAdmin))
const problem = ref(null)
const formRoot = ref(null)
const fieldError = (field) => (problem.value?.field === field ? problem.value.message : undefined)
const showProblem = async (field, message) => {
  problem.value = { field, message }
  await nextTick()
  formRoot.value?.querySelector(`[data-field="${field}"] input, [data-field="${field}"] button`)?.focus()
}

// 预览与结果都沿用后端退租公式：实收押金 − 欠缴 − 赔偿 + 多缴。
const settlementArrears = (settlement) => Math.max(Number(settlement?.unpaid_total) || 0, 0)
const settlementOverpaid = (settlement) => Math.max(Number(settlement?.overpaid) || 0, 0)

// 押金两笔：deposit_paid 房屋押金实收、electric_deposit_paid 电费押金实收、deposit_total_paid 合计
const houseDepositPaid = computed(() => props.lease?.deposit_paid ?? props.lease?.deposit ?? 0)
const electricDepositPaid = computed(() => props.lease?.electric_deposit_paid ?? 0)
const depositTotalPaid = computed(() => props.lease?.deposit_total_paid ?? sumAmounts(houseDepositPaid.value, electricDepositPaid.value))
// 结算结果的 deposit 已是合计，房屋部分 = 合计 - 电费押金
const resultHouseDeposit = computed(() => (result.value ? sumAmounts(result.value.deposit, -Number(result.value.electric_deposit ?? 0)) : null))

// 本月水费：按人数（默认合同大人/小孩数）/ 按金额 / 不另录 三选一
const waterModes = [
  { value: 'persons', label: '按人数' },
  { value: 'amount', label: '按金额' },
  { value: 'none', label: '不另录' },
]
const waterMode = ref('persons')
// 用户自己点过录入方式之后，换退租日期不再按「当月已录没录」改默认
const waterTouched = ref(false)
const WATER_SOURCE_LABELS = { input: '按本次填写', recorded: '抄表页已录', none: '本月未录水费' }
const ELECTRIC_SOURCE_LABELS = { input: '按这次填的读数', recorded: '抄表页已录', none: '没算：上次抄表之后用的电不收电费' }
// 上次抄表的读数（后端 room.last_electric_reading）：告诉人留空的后果是哪一段电不收
const lastReading = ref(null)
const electricHint = computed(() => {
  const last = lastReading.value
  if (last) return `上次抄表 ${Number(last.reading)} 度（${last.reading_date}）。留空的话，这之后用的电不收电费`
  return '留空的话，本月抄表页没录到的电费不收'
})
const waterAdults = ref(null)
const waterChildren = ref(0)
const waterAmount = ref(null)
const waterHint = computed(() => (waterMode.value === 'none'
  ? '本月不另录水费；抄表页已录的本月水费仍计入结算'
  : '按人数 = 大人数 × 大人单价 + 小孩数 × 小孩单价；不满一个月可改按金额。填写会覆盖抄表页已录的本月水费'))

const dirtySource = () => ({ ...form, a: waterAdults.value, c: waterChildren.value, m: waterAmount.value, t: waterTouched.value })
const { take: snapshot, dirty } = useFormSnapshot(dirtySource)
watch(() => JSON.stringify(dirtySource()), () => { problem.value = null }, { flush: 'sync' })

watch(visible, (open) => {
  if (!open) return
  problem.value = null
  lastReading.value = null
  if (props.lease?.room_id) {
    const roomId = props.lease.room_id
    getRoomDetail(roomId).then((data) => {
      if (visible.value && props.lease?.room_id === roomId) lastReading.value = data?.room?.last_electric_reading || null
    }).catch(() => {})
  }
  result.value = null
  preview.value = null
  previewError.value = ''
  previewInvalid.value = ''
  form.checkout_date = todayStr()
  form.compensation = 0
  form.electric_reading = null
  form.remark = ''
  // 合同带大人数时默认按人数；老数据缺这个字段就默认不另录，避免凭空编一个人数
  waterAdults.value = props.lease?.adults ?? null
  waterChildren.value = props.lease?.children ?? 0
  waterMode.value = waterAdults.value ? 'persons' : 'none'
  waterAmount.value = null
  waterTouched.value = false
  snapshot()
  applyRecordedWaterDefault()
})

// 退租当月抄表页已经录过水费（常见的是月中退租按金额录的半个月）：默认「不另录」沿用它。
// 以前一律默认按合同人数 × 整月单价，用户不碰这一栏也会把已录的金额覆盖掉（C-03）
let waterLookup = 0
const applyRecordedWaterDefault = async () => {
  const period = (form.checkout_date || '').slice(0, 7)
  const leaseId = props.lease?.id
  if (!period || !leaseId) return
  const version = ++waterLookup
  try {
    const rows = await listWaterCharges({ lease_id: leaseId, period })
    if (version !== waterLookup || waterTouched.value || !visible.value) return
    const recorded = Array.isArray(rows) && rows.some((row) => row.billing_month === period)
    waterMode.value = recorded ? 'none' : (waterAdults.value ? 'persons' : 'none')
  } catch {
    // 查不到就保持原默认；预览里会列出本月水费金额与来源
  }
}
watch(() => (form.checkout_date || '').slice(0, 7), (month, previous) => {
  if (visible.value && month !== previous && !waterTouched.value) applyRecordedWaterDefault()
})

const isBlank = (value) => value === null || value === undefined || value === '' || !Number.isFinite(Number(value))

/** 本月水费字段：返回要合并进 payload 的对象，或 { error } */
const waterPayload = () => {
  if (waterMode.value === 'persons') {
    const invalid = headcountError(waterAdults.value, waterChildren.value, '本月水费')
    if (invalid) return { error: `${invalid}；不另录请选「不另录」` }
    return { water_adults: Number(waterAdults.value), water_children: childrenOrZero(waterChildren.value) }
  }
  if (waterMode.value === 'amount') {
    const max = Number(limits.value.moneyMax ?? 99999999.99)
    if (isBlank(waterAmount.value)) return { error: '请填写本月水费金额；不另录请选「不另录」' }
    if (Number(waterAmount.value) < 0 || Number(waterAmount.value) > max) return { error: `本月水费金额需在 0 到 ${max} 元之间` }
    return { water_amount: Number(waterAmount.value) }
  }
  return {}
}

// ---------- 退租预览（D3） ----------
// 用户改退租日期、终读、水费、赔偿后防抖请求 dry_run；只认最后一次输入的响应（版本号），
// 失败只给中文提示，不阻止提交。
const PREVIEW_DELAY_MS = 400
const preview = ref(null)
const previewLoading = ref(false)
const previewError = ref('')
const previewInvalid = ref('')
let previewTimer = null
let previewVersion = 0

const buildPayload = () => {
  const water = waterPayload()
  if (water.error) return { error: water.error }
  return { payload: { ...form, ...water } }
}
// silent 请求失败：业务错误 reject 的是 { code, message }，HTTP 错误是 axios error（中文在 response.data.message）
const errorMessageOf = (error) => {
  const message = error?.response?.data?.message || error?.message
  return typeof message === 'string' && /[\u4e00-\u9fa5]/.test(message) ? message : ''
}

const runPreview = async () => {
  previewTimer = null
  const version = ++previewVersion
  if (!visible.value || result.value || !props.lease?.id) return
  if (!form.checkout_date) {
    previewInvalid.value = '请先选择退租日期，再查看结算预览'
    preview.value = null
    previewLoading.value = false
    return
  }
  const built = buildPayload()
  if (built.error) {
    previewInvalid.value = `${built.error}，填好后自动更新预览`
    // 旧预览按上一次的输入算出来，留着会让人照着一个已经不对的应退金额签字（C-07）
    preview.value = null
    previewLoading.value = false
    return
  }
  previewInvalid.value = ''
  previewLoading.value = true
  try {
    const data = await previewCheckout(props.lease.id, built.payload)
    if (version !== previewVersion) return
    preview.value = data || null
    previewError.value = ''
  } catch (error) {
    if (version !== previewVersion) return
    const message = errorMessageOf(error)
    preview.value = null
    previewError.value = `结算预览暂时算不出来${message ? `（${message}）` : ''}，仍可直接提交，结果以提交后为准`
  } finally {
    if (version === previewVersion) previewLoading.value = false
  }
}
const schedulePreview = () => {
  clearTimeout(previewTimer)
  // 作废在途请求：新的输入出来之前，旧响应不能再写回
  ++previewVersion
  if (!visible.value || result.value || !props.lease?.id) {
    previewLoading.value = false
    return
  }
  previewLoading.value = true
  previewTimer = setTimeout(runPreview, PREVIEW_DELAY_MS)
}
const cancelPreview = () => {
  clearTimeout(previewTimer)
  previewTimer = null
  ++previewVersion
  previewLoading.value = false
}
watch(
  () => [form.checkout_date, form.electric_reading, form.compensation, waterMode.value, waterAdults.value, waterChildren.value, waterAmount.value],
  () => { if (visible.value && !result.value) schedulePreview() },
)
watch(visible, (open) => {
  if (open) schedulePreview()
  else cancelPreview()
})
onBeforeUnmount(cancelPreview)

const previewManualBills = computed(() => preview.value?.manual_offset_bills || [])
const previewHint = computed(() => previewInvalid.value || previewError.value)
const submitLabel = computed(() => (previewManualBills.value.length
  ? `确认退租（押金扣除 ${previewManualBills.value.length} 张手工账单）`
  : '确认退租结算'))

const submit = async () => {
  if (saving.value || previewLoading.value || !props.lease?.id) return
  if (!form.checkout_date) return showProblem('checkout_date', '请选择退租日期')
  const built = buildPayload()
  if (built.error) return showProblem('water', built.error)
  cancelPreview()
  saving.value = true
  try {
    result.value = await checkoutLease(props.lease.id, built.payload)
    resultLeaseId.value = props.lease.id
    notify.success('退租结算完成')
    emit('success')
  } finally {
    saving.value = false
  }
}

// 退完租的下一步：要退钱的去登记退款（管理员），要补钱的去收款；什么都不欠就只有「完成」
const resultLeaseId = ref(null)
const nextStep = computed(() => {
  const done = result.value
  if (!done || !resultLeaseId.value) return null
  if (done.refund > 0 && done.refund_bill_pending !== false && isAdmin.value) {
    return { label: '去登记退款', to: { path: '/bills', query: { status: 'refund_pending', lease_id: resultLeaseId.value } } }
  }
  if (done.refund < 0) return { label: '去收款', to: { path: `/leases/${resultLeaseId.value}`, query: { tab: 'bills' } } }
  return null
})
const goNext = () => {
  const target = nextStep.value?.to
  visible.value = false
  if (target) router.push(target)
}

defineExpose({ visible, saving, result, form, submit, problem, dirty, nextStep, goNext, lastReading, electricHint, preview, previewLoading, previewHint, submitLabel, schedulePreview, waterMode, waterAdults, waterChildren, waterAmount, houseDepositPaid, electricDepositPaid, depositTotalPaid, resultHouseDeposit })
</script>

<style scoped>
.checkout-warning { display: flex; align-items: flex-start; gap: var(--sp-1); margin-bottom: var(--sp-2); padding: var(--sp-15); border: 1px solid var(--warning-border); border-radius: var(--radius-control); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-sm); line-height: 1.6; }
.warning-icon { display: grid; place-items: center; flex: 0 0 var(--sp-2); width: var(--sp-2); height: var(--sp-2); border: 1px solid currentColor; border-radius: 50%; font-weight: 700; }
.checkout-summary { display: grid; grid-template-columns: 1.4fr 1fr 1fr; gap: var(--sp-2); margin-bottom: var(--sp-2); padding: var(--sp-15) var(--sp-2); border: 1px solid var(--line); border-radius: var(--radius-control); background: var(--fill); }
.checkout-summary > div + div { padding-left: var(--sp-2); border-left: 1px solid var(--line-soft); }
.summary-person, .summary-money { display: flex; flex-direction: column; gap: var(--sp-05); }
.summary-label { color: var(--text-muted); font-size: var(--fs-xs); }
.summary-value { color: var(--text-title); font-size: var(--fs-md); }
.summary-person strong, .summary-money strong { font-size: var(--fs-md); }
:where(.summary-person strong, .summary-money strong) { color: var(--text-title); }
.summary-money strong { font-size: var(--fs-title); }
.checkout-form { display: flex; flex-direction: column; gap: var(--sp-15); }
.water-fields { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-1); }
.headcount-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(10rem, 100%), 1fr)); gap: var(--sp-1); }
.deposit-split { white-space: nowrap; }
.settle-row.sub { padding-left: var(--sp-15); color: var(--text-muted); font-size: var(--fs-xs); }
.settlement-result { display: flex; flex-direction: column; align-items: center; text-align: center; }
.result-mark { display: grid; place-items: center; width: var(--sp-5); height: var(--sp-5); border-radius: 50%; background: var(--success); color: var(--on-primary); font-size: var(--fs-title); font-weight: 700; }
.settlement-result h2 { margin: var(--sp-1) 0 0; color: var(--text-title); font-size: var(--fs-title); }
.settlement-result > p { margin: var(--sp-05) 0 var(--sp-2); color: var(--text-muted); }
.settle-card { width: min(100%, 420px); padding: var(--sp-2) var(--sp-3); border: 1px solid var(--line); border-radius: var(--radius); background: var(--fill); text-align: left; }
.settle-row { display: flex; justify-content: space-between; gap: var(--sp-2); padding: var(--sp-05) 0; color: var(--text-secondary); font-size: var(--fs-sm); }
:where(.settle-row b) { color: var(--text-title); }
.settle-row.total { color: var(--text-title); font-size: var(--fs-md); font-weight: 600; }
.settle-divider { margin: var(--sp-1) 0; border-top: 1px dashed var(--border); }
.settlement-formula { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-05) var(--sp-1); margin-top: var(--sp-1); padding-top: var(--sp-1); border-top: 1px solid var(--line-soft); color: var(--text-muted); font-size: var(--fs-xs); line-height: 1.5; }
.settlement-formula strong { color: var(--text-title); font-size: var(--fs-sm); }
.result-note, .result-warning { margin-top: var(--sp-1); font-size: var(--fs-xs); line-height: 1.6; }
.result-action { color: var(--primary-ink); }
.checkout-preview { display: flex; flex-direction: column; gap: var(--sp-1); margin-top: var(--sp-2); padding-top: var(--sp-2); border-top: 1px solid var(--line-soft); }
.preview-heading { display: flex; align-items: baseline; justify-content: space-between; gap: var(--sp-1); }
.preview-heading h3 { margin: 0; color: var(--text-title); font-size: var(--fs-md); }
.preview-heading span { font-size: var(--fs-xs); }
.preview-hint { margin: 0; padding: var(--sp-1) var(--sp-15); border: 1px solid var(--warning-border); border-radius: var(--radius-control); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-xs); line-height: 1.6; }
.preview-card { width: 100%; padding: var(--sp-15) var(--sp-2); }
/* 重算时旧预览淡一层：晚一拍才淡（快的请求看不出），回来时同一拍亮回去 */
.preview-card { transition: opacity var(--dur-base) var(--ease-out); }
.preview-card.stale { opacity: var(--stale-opacity); transition-delay: var(--dur-fast); }
.result-offsets { display: flex; flex-direction: column; gap: var(--sp-1); width: min(100%, 520px); margin-top: var(--sp-15); }
.result-warning { color: var(--warning); }

@media (max-width: 600px) {
  .checkout-summary { grid-template-columns: 1fr; }
  .checkout-summary > div + div { padding-top: var(--sp-1); padding-left: 0; border-top: 1px solid var(--line-soft); border-left: 0; }
}
</style>
