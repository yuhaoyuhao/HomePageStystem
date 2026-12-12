<template>
  <div>
    <PageHeader title="本月要做的事" description="每个月按顺序做三步：先抄表，再出账单，最后收房租。">
      <template #actions><PeriodInput v-model="period" aria-label="哪个月" /></template>
    </PageHeader>
    <LoadState v-if="!loaded" :error="loadError" :loading="loading" error-description="数据没取到，请检查网络后点重试" @retry="load" />
    <LoadState v-else-if="!rows.length" empty :empty-description="`${loadedPeriod} 没有在租的房间，这个月不用抄表和收租。`" />
    <template v-else>
    <!-- 流程条：三步的进度一行读完。做完的那一步，通往下一步的连接点变绿；当前步骤垫一层淡底 -->
    <ol class="pipeline" aria-label="本月三步进度" data-test="pipeline">
      <template v-for="(step, index) in steps" :key="step.key">
        <li v-if="index" class="pipe-link" :class="{ 'is-done': steps[index - 1].state === 'done' }" aria-hidden="true" />
        <li class="pipe-step" :class="{ 'is-current': step.key === currentKey, 'is-done': step.state === 'done' }" :data-test="'pipe-' + step.key">
          <div class="pipe-top"><span class="pipe-name">{{ step.title }}</span><span class="pipe-num num">{{ step.done }}<small>/ {{ step.total }} 户</small></span></div>
          <p class="pipe-note">{{ pipeNote(step) }}</p>
        </li>
      </template>
    </ol>
    <ol class="monthly-steps">
      <li v-for="step in steps" :key="step.key" class="page-card step-card" :class="['step-' + step.state, { 'step-current': step.key === currentKey }]" :data-test="'step-' + step.key">
        <div class="step-head">
          <span class="step-number" aria-hidden="true"><UIcon v-if="step.state === 'done'" name="i-lucide-check" /><template v-else>{{ step.no }}</template></span>
          <div class="step-title">
            <h2>第 {{ step.no }} 步：{{ step.title }}</h2>
            <p class="step-status" data-test="step-status">{{ step.status }}</p>
          </div>
        </div>
        <p v-for="hint in step.hints" :key="hint" class="step-hint">{{ hint }}</p>

        <div class="step-actions">
          <template v-if="step.key === 'meter'">
            <UButton size="xl" :color="step.state === 'done' ? 'neutral' : 'primary'" :variant="step.state === 'done' ? 'outline' : 'solid'" icon="i-lucide-clipboard-check" :to="{ path: '/meters', query: { period: loadedPeriod } }">去抄表</UButton>
          </template>
          <template v-else-if="step.key === 'bill'">
            <UButton v-if="userStore.isAdmin" size="xl" :color="step.state === 'done' ? 'neutral' : 'primary'" :variant="step.state === 'done' ? 'outline' : 'solid'" icon="i-lucide-file-plus" :loading="generating" data-test="generate-bills" @click="generate">生成 {{ loadedPeriod }} 的账单</UButton>
            <p v-else class="step-hint">出账单要管理员来做，请联系管理员。</p>
          </template>
          <template v-else>
            <UButton size="xl" color="neutral" variant="outline" icon="i-lucide-layout-grid" to="/board">按房间收租</UButton>
          </template>
        </div>

        <TransitionGroup v-if="step.pending.length" tag="ul" name="list" class="pending-list list-host" :aria-label="step.title + '还没做的房间'" @before-leave="pinLeaving">
          <li v-for="row in visiblePending(step)" :key="row.lease_id" class="pending-row">
            <div class="pending-room"><RoomCode :code="row.room_no" /><span class="text-muted">{{ row.courtyard_name }}</span></div>
            <div class="pending-tenant">{{ row.tenant_name || '未填租客' }}</div>
            <div class="pending-detail">
              <template v-if="step.key === 'meter'"><span class="pending-tag">待录 {{ missingUtilityText(row.missing) }}</span></template>
              <template v-else-if="step.key === 'bill'"><span class="pending-tag">未出账单</span></template>
              <template v-else>
                <span class="pending-due">还差 <AmountValue :value="row.bill.remaining" tone="bad" strong /></span>
                <span v-if="row.missing.length && !row.locked" class="pending-warn" data-test="pending-warn"><UIcon name="i-lucide-triangle-alert" />还没抄表</span>
              </template>
            </div>
            <UButton v-if="step.key === 'rent'" size="lg" class="pending-action" icon="i-lucide-circle-dollar-sign" @click="paymentBill = row.bill.id">收款</UButton>
          </li>
        </TransitionGroup>
        <UButton v-if="step.pending.length > PREVIEW" color="neutral" variant="ghost" class="pending-more" @click="expanded[step.key] = !expanded[step.key]">{{ expanded[step.key] ? '收起' : `显示全部 ${step.pending.length} 户` }}</UButton>
      </li>
    </ol>
    </template>
    <PaymentDrawer v-model="paymentOpen" :bill-id="paymentBill" @success="load" />
  </div>
</template>
<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { generateBills, getMonthlyTasks } from '../api'
import { periodStr, skippedBillsMessage } from '../utils/format'
import { missingUtilityText } from '../utils/collect'
import { currentStep, monthlySteps } from '../utils/monthlyTasks'
import { pinLeaving } from '../utils/motion'
import { useUserStore } from '../stores/user'
import { confirmAction, notify } from '../services/feedback'
import PageHeader from '../components/ui/PageHeader.vue'
import LoadState from '../components/ui/LoadState.vue'
import PeriodInput from '../components/ui/PeriodInput.vue'
import RoomCode from '../components/ui/RoomCode.vue'
import AmountValue from '../components/ui/AmountValue.vue'
import PaymentDrawer from '../components/PaymentDrawer.vue'

const PREVIEW = 5
const userStore = useUserStore()
const route = useRoute()
const period = ref(/^20\d{2}-(0[1-9]|1[0-2])$/.test(route.query.period || '') ? route.query.period : periodStr())
const loadedPeriod = ref('')
const rows = ref([])
const loaded = ref(false), loading = ref(false), loadError = ref(null), generating = ref(false)
const expanded = reactive({})
const paymentBill = ref(null)
const paymentOpen = computed({ get: () => paymentBill.value != null, set: (value) => { if (!value) paymentBill.value = null } })

const steps = computed(() => monthlySteps(rows.value))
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

async function generate() {
  if (generating.value) return
  const target = loadedPeriod.value
  const ok = await confirmAction(`给 ${target} 在租的房间生成账单。已经生成过的不会重复生成。`, { title: '生成账单', confirmLabel: '生成' })
  if (!ok) return
  generating.value = true
  try {
    const result = await generateBills(target)
    if (result.created_count) notify.success(`已生成 ${result.created_count} 张账单`)
    const warning = skippedBillsMessage(result)
    if (warning) notify.warning(warning)
    else if (!result.created_count) notify.info(`${target} 的账单之前都生成过了`)
    await load()
  } finally {
    generating.value = false
  }
}

watch(period, load, { immediate: true })
onBeforeUnmount(() => { ++loadVersion })
</script>
<style scoped>
/* 流程条：三步并排，中间用一条发丝线加一个连接点隔开。进度数字在这里，
   所以下面的步骤卡不再各画一条进度条（同一个进度画两遍）。 */
.pipeline { display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr) auto minmax(0, 1fr); margin: var(--sp-0) var(--sp-0) var(--sp-2); padding: var(--sp-0); list-style: none; border: 1px solid var(--border); border-radius: var(--radius); background: var(--card); overflow: clip; }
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
.pending-warn { display: inline-flex; align-items: center; gap: var(--sp-05); padding: 0 var(--sp-1); border-radius: var(--radius-sm); background: var(--warning-soft); color: var(--warning); font-size: var(--fs-sm); }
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
