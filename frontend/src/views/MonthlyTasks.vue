<template>
  <div>
    <PageHeader title="本月要做的事" description="每个月按顺序做三步：先抄表，再出账单，最后收房租。">
      <template #actions><PeriodInput ref="periodInput" v-model="period" aria-label="哪个月" /></template>
    </PageHeader>
    <!-- 换月份时旧月份的内容先撤下：新数据回来前还摆着上个月的待办，会被当成这个月的 -->
    <LoadState v-if="!loaded || switching" :error="loadError" :loading="loading" error-description="数据没取到，请检查网络后点重试" @retry="load" />
    <LoadState v-else-if="!rows.length" empty :empty-description="`${loadedPeriod} 没有在租的房间，这个月不用抄表和收租。`" />
    <template v-else>
    <!-- 流程条：三步的进度一行读完。做完的那一步，通往下一步的连接点变绿；当前步骤垫一层淡底 -->
    <ol class="pipeline" aria-label="本月三步进度" data-test="pipeline">
      <template v-for="(step, index) in steps" :key="step.key">
        <li v-if="index" class="pipe-link" :class="{ 'is-done': steps[index - 1].state === 'done' }" aria-hidden="true" />
        <li class="pipe-step" :class="{ 'is-current': step.key === currentKey, 'is-done': step.state === 'done' }" :data-test="'pipe-' + step.key">
          <div class="pipe-top"><span class="pipe-name">{{ step.title }}</span><span class="pipe-num num"><RollingNumber :text="step.done" /><small>/ {{ step.total }} 户</small></span></div>
          <p class="pipe-note">{{ pipeNote(step) }}</p>
        </li>
      </template>
    </ol>
    <ol class="monthly-steps">
      <li v-for="step in steps" :key="step.key" class="page-card step-card" :class="['step-' + step.state, { 'step-current': step.key === currentKey }]" :data-test="'step-' + step.key">
        <div class="step-head">
          <span class="step-number" aria-hidden="true"><UIcon v-if="step.state === 'done'" name="i-lucide-check" class="draw-check" /><template v-else>{{ step.no }}</template></span>
          <div class="step-title">
            <h2>第 {{ step.no }} 步：{{ step.title }}</h2>
            <p class="step-status" data-test="step-status">{{ step.status }}</p>
          </div>
        </div>
        <p v-for="hint in step.hints" :key="hint" class="step-hint">{{ hint }}</p>

        <!-- 做完的步骤不再摆按钮：账单都出好了还挂着「生成账单」，读起来像还没做 -->
        <div v-if="step.state === 'todo'" class="step-actions">
          <template v-if="step.key === 'meter'">
            <UButton size="xl" :color="step.key === currentKey ? 'primary' : 'neutral'" :variant="step.key === currentKey ? 'solid' : 'outline'" icon="i-lucide-clipboard-check" :to="{ path: '/meters', query: { period: loadedPeriod } }">去抄表</UButton>
          </template>
          <template v-else-if="step.key === 'bill'">
            <UButton v-if="userStore.isAdmin" size="xl" :color="step.key === currentKey ? 'primary' : 'neutral'" :variant="step.key === currentKey ? 'solid' : 'outline'" icon="i-lucide-file-plus" :loading="generating" data-test="generate-bills" @click="generate">生成 {{ loadedPeriod }} 的账单</UButton>
            <p v-else class="step-hint">出账单要管理员来做，请联系管理员。</p>
          </template>
          <template v-else>
            <UButton size="xl" color="neutral" variant="outline" icon="i-lucide-layout-grid" to="/board">在房态看板上按房间收款</UButton>
          </template>
        </div>

        <TransitionGroup v-if="step.pending.length" tag="ul" name="list" class="pending-list list-host" :class="{ 'is-bulk': bulkKey === step.key }" :aria-label="step.title + '还没做的房间'" @before-leave="el => bulkKey !== step.key && pinLeaving(el)">
          <li v-for="row in visiblePending(step)" :key="row.lease_id" class="pending-row">
            <div class="pending-room"><RoomCode :code="row.room_no" /><span class="text-muted">{{ row.courtyard_name }}</span></div>
            <div class="pending-tenant">{{ row.tenant_name || '未填租客' }}</div>
            <div class="pending-detail">
              <template v-if="step.key === 'meter'"><span class="pending-tag">待录 {{ missingUtilityText(row.missing) }}</span></template>
              <template v-else-if="step.key === 'bill'"><span class="pending-tag">未出账单</span></template>
              <template v-else>
                <span class="pending-due">还差 <AmountValue :value="row.bill.remaining" tone="bad" strong /></span>
                <RouterLink v-if="row.missing.length && !row.locked" :to="meterLink(row)" class="pending-warn" data-test="pending-warn"><UIcon name="i-lucide-triangle-alert" />还没抄表，去抄这户</RouterLink>
              </template>
            </div>
            <UButton v-if="step.key === 'meter'" size="lg" color="neutral" variant="outline" class="pending-action" icon="i-lucide-clipboard-check" :to="meterLink(row)" data-test="meter-row-link">去抄这户</UButton>
            <UButton v-else-if="step.key === 'rent'" size="lg" class="pending-action" icon="i-lucide-circle-dollar-sign" @click="collect(row)">收款</UButton>
          </li>
        </TransitionGroup>
        <UButton v-if="step.pending.length > PREVIEW" color="neutral" variant="ghost" class="pending-more" @click="toggleAll(step.key)">{{ expanded[step.key] ? '收起' : `显示全部 ${step.pending.length} 户` }}</UButton>
      </li>
    </ol>
    </template>
    <!-- 收完一户，收据上接着「下一笔待收」：集中收租就在这一页，不必关了再找 -->
    <PaymentDrawer v-model="paymentOpen" :bill-id="paymentBill" :next-bill-id="nextPaymentBill" @success="load" @next="openPayment" @reopen="openPayment" />
  </div>
</template>
<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { generateBills, getMonthlyTasks } from '../api'
import { periodStr } from '../utils/format'
import { missingUtilityText } from '../utils/collect'
import { currentStep, monthlySteps } from '../utils/monthlyTasks'
import { pinLeaving } from '../utils/motion'
import { useUserStore } from '../stores/user'
import { notify } from '../services/feedback'
import PageHeader from '../components/ui/PageHeader.vue'
import LoadState from '../components/ui/LoadState.vue'
import PeriodInput from '../components/ui/PeriodInput.vue'
import RoomCode from '../components/ui/RoomCode.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import RollingNumber from '../components/ui/RollingNumber.vue'
import PaymentDrawer from '../components/PaymentDrawer.vue'

const PREVIEW = 5
const userStore = useUserStore()
const route = useRoute()
const period = ref(/^20\d{2}-(0[1-9]|1[0-2])$/.test(route.query.period || '') ? route.query.period : periodStr())
const periodInput = ref(null)
const loadedPeriod = ref('')
const rows = ref([])
const loaded = ref(false), loading = ref(false), loadError = ref(null), generating = ref(false)
const expanded = reactive({})
// 「显示全部 / 收起」一下进出几十户：不逐行滑（几十行同时横移读不出任何东西，收起时还要逐行量位置），
// 只有收完一户那一下才滑。is-bulk 挂到这批行播完为止
const bulkKey = ref(null)
let bulkTimer
function toggleAll(key) {
  bulkKey.value = key
  expanded[key] = !expanded[key]
  clearTimeout(bulkTimer)
  bulkTimer = setTimeout(() => { bulkKey.value = null }, 400)
}
// 「开着」和「收哪张」分开：收完款弹窗关了，收据上的「下一笔待收」还要知道刚收的是哪一张
const paymentBill = ref(null)
const paymentOpen = ref(false)
const openPayment = (id) => { paymentBill.value = id; paymentOpen.value = true }

const steps = computed(() => monthlySteps(rows.value))
// 新月份还没取回来：先撤下旧月份的待办（收款后刷新同一个月不算，不闪骨架）
const switching = computed(() => loading.value && Boolean(loadedPeriod.value) && loadedPeriod.value !== (period.value || periodStr()))
const meterLink = (row) => ({ path: '/meters', query: { period: loadedPeriod.value, courtyard_id: row.courtyard_id, room_id: row.room_id, lease_id: row.lease_id } })
// 收款的顺序就是列表的顺序；收的那张单之后还没收齐的下一张交给收据弹窗的「下一笔待收」
const rentQueue = ref([])
const collect = (row) => {
  rentQueue.value = (steps.value.find((step) => step.key === 'rent')?.pending || []).map((item) => item.bill.id)
  openPayment(row.bill.id)
}
const nextPaymentBill = computed(() => {
  const at = rentQueue.value.indexOf(paymentBill.value)
  return at >= 0 ? rentQueue.value[at + 1] ?? null : null
})
const currentKey = computed(() => currentStep(steps.value)?.key)
const visiblePending = (step) => (expanded[step.key] ? step.pending : step.pending.slice(0, PREVIEW))
// 流程条上只写一个词的进度；完整的那句话（含金额）留在下面对应的步骤卡里，不写两遍
const pipeNote = (step) => step.state === 'done' ? '已完成' : step.state === 'todo' ? `还差 ${step.pending.length} 户` : '还不能做'

let loadVersion = 0
async function load() {
  const version = ++loadVersion
  const target = period.value || periodStr()
  loading.value = true
  loadError.value = null
  try {
    const data = await getMonthlyTasks({ period: target })
    if (version !== loadVersion) return
    rows.value = data?.rows || []
    loadedPeriod.value = data?.period || target
    loaded.value = true
  } catch (error) {
    if (version === loadVersion) { loadError.value = error; loaded.value = false }
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

// 出账是幂等的（已出过的不会重出），按钮上又写明了是哪个月：点了就做，不再问一遍「确定吗」
async function generate() {
  if (generating.value) return
  // 输入框里的无效草稿不会更新 period，但仍可能让人误以为按钮会按它出账。
  if (periodInput.value?.commit && !periodInput.value.commit()) return
  if (!loaded.value || loading.value || loadedPeriod.value !== period.value) {
    notify.warning('账期数据正在加载，请稍候再操作')
    return
  }
  const target = loadedPeriod.value
  generating.value = true
  try {
    const result = await generateBills(target)
    if (result.created_count) notify.success(`${target} 已生成 ${result.created_count} 张账单`)
    else notify.info(`${target} 的账单之前都出好了，这次没有新生成的`)
    // 被跳过的合同要长留在屏上：5 秒自动消失的提示，人还没看清就没了
    if (result.skipped_count) {
      const names = (result.skipped || []).map((item) => item.room_no || item.lease_no).filter(Boolean).join('、')
      notify.error(`有 ${result.skipped_count} 户应收超过单张账单上限，没有生成${names ? `：${names}` : ''}。请核对这几户的租金和读数。`)
    }
    await load()
  } finally {
    generating.value = false
  }
}

watch(period, load, { immediate: true })
onBeforeUnmount(() => { ++loadVersion; clearTimeout(bulkTimer) })
</script>
<style scoped>
/* 流程条：三步并排，中间用一条发丝线加一个连接点隔开。进度数字在这里，
   所以下面的步骤卡不再各画一条进度条（同一个进度画两遍）。 */
.pipeline { display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr) auto minmax(0, 1fr); margin: var(--sp-0) var(--sp-0) var(--sp-2); padding: var(--sp-0); list-style: none; border: 1px solid var(--border); border-radius: var(--radius); background: var(--card); overflow: clip; }
/* 一步做完：底色、圈、连接点慢一拍转过去（slow），和「这一行滑走」是同一个结论的两半 */
.pipe-step, .step-card, .step-number, .pipe-link::after { transition: opacity var(--dur-base) var(--ease-out), background-color var(--dur-slow) var(--ease-out), border-color var(--dur-slow) var(--ease-out), color var(--dur-slow) var(--ease-out); }
.pipe-step { min-width: 0; padding: var(--sp-2) var(--sp-25); }
.pipe-step.is-current { background: var(--primary-light); }
.pipe-top { display: flex; align-items: baseline; justify-content: space-between; gap: var(--sp-1); }
.pipe-name { color: var(--text-title); font-size: var(--fs-md); font-weight: 600; white-space: nowrap; }
.pipe-num { color: var(--text-title); font-size: var(--fs-kpi); font-weight: 650; letter-spacing: -.03em; line-height: 1.15; white-space: nowrap; }
.pipe-num small { margin-left: var(--sp-05); color: var(--text-muted); font-size: var(--fs-xs); font-weight: 400; letter-spacing: 0; }
.pipe-note { margin-top: var(--sp-05); color: var(--text-secondary); font-size: var(--fs-xs); }
.pipe-step.is-done .pipe-note { color: var(--success); }
.pipe-link { position: relative; width: 1px; background: var(--line); }
.pipe-link::after { content: ''; position: absolute; top: 50%; left: 50%; width: var(--sp-1); height: var(--sp-1); border: 2px solid var(--border); border-radius: 50%; background: var(--card); transform: translate(-50%, -50%); }
.pipe-link.is-done::after { border-color: var(--success); background: var(--success); }
.monthly-steps { display: grid; gap: var(--sp-2); margin: 0; padding: 0; list-style: none; }
.step-card { display: grid; gap: var(--sp-15); }
/* 当前步骤：靠主色边框与淡底区分，不给投影。
   投影是给「浮起来的东西」用的，卡片静止时挂着阴影只会让整页发灰。 */
.step-current { border-color: var(--primary-ink); background: var(--primary-light); }
.step-head { display: flex; align-items: center; gap: var(--sp-15); }
.step-number { display: grid; place-items: center; width: 44px; height: 44px; flex-shrink: 0; border-radius: 50%; background: var(--primary-light); color: var(--primary-ink); font-size: var(--fs-section); font-weight: 700; }
.step-done .step-number { background: var(--success-soft); color: var(--success); }
.step-current .step-number { background: var(--primary); color: var(--on-primary); }
.step-title { min-width: 0; }
.step-title h2 { color: var(--text-title); font-size: var(--fs-section); }
.step-status { margin-top: var(--sp-05); color: var(--text-body); font-size: var(--fs-md); }
.step-done .step-status { color: var(--success); }
.step-hint { color: var(--text-secondary); font-size: var(--fs-sm); line-height: 1.6; }
.step-actions { display: flex; flex-wrap: wrap; gap: var(--sp-15); }
.pending-list { display: grid; margin: 0; padding: 0; list-style: none; border-top: 1px solid var(--line-soft); }
/* 待办行：三列各按内容收口，剩余宽度给前两列。
   右列原来占 2fr，内容却只有几个字，31 行下来整列都是空白。 */
.pending-row { display: grid; grid-template-columns: minmax(6rem, 1fr) minmax(6rem, 1fr) max-content auto; align-items: center; gap: var(--sp-15); padding: var(--sp-1) 0; border-bottom: 1px solid var(--line-soft); font-size: var(--fs-md); }
.pending-room { display: grid; min-width: 0; }
.pending-room :deep(.room-code) { font-size: var(--fs-lg); font-weight: 650; color: var(--text-title); }
.pending-room .text-muted { font-size: var(--fs-xs); }
.pending-tenant { min-width: 0; overflow-wrap: anywhere; }
.pending-detail { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-1); min-width: 0; color: var(--text-secondary); }
/* 待办状态做成徽标而不是整句话：同一列重复 31 遍的「还没录：电表读数」读起来像一句废话，
   做成徽标后这一列就是一列整齐的状态。 */
.pending-tag { display: inline-flex; align-items: center; gap: var(--sp-05); padding: 0 var(--sp-1); border-radius: var(--radius-sm); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-xs); font-weight: 600; white-space: nowrap; }
.pending-due :deep(.amount-value) { font-size: var(--fs-section); }
.pending-warn { display: inline-flex; align-items: center; gap: var(--sp-05); padding: 0 var(--sp-1); border-radius: var(--radius-sm); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-sm); text-decoration: underline; text-underline-offset: 2px; }
.pending-more { justify-self: start; }
@media (max-width: 767px) {
  /* 手机上三步竖排：连接线横过来，连接点仍在线的正中 */
  .pipeline { grid-template-columns: minmax(0, 1fr); }
  .pipe-link { width: auto; height: 1px; }
  .pending-row { grid-template-columns: minmax(0, 1fr) auto; }
  .pending-tenant { grid-column: 1; }
  .pending-detail { grid-column: 1 / -1; }
  .pending-action { grid-column: 2; grid-row: 1 / 3; align-self: center; }
}
</style>
