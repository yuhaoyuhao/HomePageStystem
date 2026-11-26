<template>
  <section v-if="showAlert" class="integrity-alert panel-card" aria-live="polite">
    <div class="integrity-heading">
      <div>
        <span class="eyebrow">数据完整性</span>
        <h2 :title="overviewTitle">{{ overviewTitle }}</h2>
        <p>请先核对以下记录，再处理涉及这些记录的收款、退款或退租。</p>
      </div>
      <span class="issue-mark">!</span>
    </div>
    <div v-for="issue in issues" :key="issue.key" class="integrity-issue">
      <div class="integrity-issue-head">
        <span class="integrity-issue-title">{{ issue.title }}</span>
        <span class="issue-count num">{{ formatCount(issue) }}</span>
        <UButton v-if="isAdmin && canInspect(issue)" color="primary" variant="ghost" size="sm" :disabled="checking" @click="openDetails(issue)">查看异常明细</UButton>
      </div>
      <!-- 样本和建议默认收起：异常多时整块会把工作台的数字挤出首屏，每类的标题和数量已够判断轻重 -->
      <template v-if="expanded">
        <ul v-if="issue.samples.length" class="integrity-samples arrive">
          <li v-for="(sample, index) in issue.samples" :key="`${issue.key}-${index}`">
            <span>{{ sample }}</span>
            <!-- 同一条异常在这里和「数据自检」页是同一个跳转（utils/integrityLinks）；只给「去看」，不给改账入口 -->
            <UButton v-if="issueLink(issue.targets[index])" size="xs" color="neutral" variant="outline" trailing-icon="i-lucide-arrow-right" :to="issueLink(issue.targets[index]).to" data-test="issue-link">{{ issueLink(issue.targets[index]).label }}</UButton>
          </li>
        </ul>
        <div v-if="remainingCount(issue)" class="integrity-more arrive">另外 {{ remainingCount(issue) }} 项异常，{{ isAdmin && canInspect(issue) ? '点击“查看异常明细”查看。' : '请联系管理员查看完整明细。' }}</div>
        <div class="integrity-advice arrive">建议：{{ issue.advice }}</div>
      </template>
    </div>
    <div v-if="!isAdmin && expanded" class="integrity-contact">如需查看完整异常明细，请联系管理员。</div>
    <div class="integrity-actions">
      <UButton v-if="isAdmin" color="primary" :loading="checking" @click="recheck">重新检查</UButton>
      <UButton v-if="isAdmin" color="neutral" variant="outline" trailing-icon="i-lucide-arrow-right" :to="INTEGRITY_PAGE" data-test="integrity-page-link">去数据自检处理</UButton>
      <UButton color="neutral" variant="ghost" :trailing-icon="'i-lucide-chevron-down'" :ui="{ trailingIcon: 'disclosure-chevron' }" :aria-expanded="expanded" @click="expanded = !expanded">{{ expanded ? '收起样本与建议' : '展开样本与建议' }}</UButton>
      <span v-if="checkError" class="integrity-error arrive">{{ checkErrorMessage }}</span>
      <UButton v-if="isAdmin && checkError" color="error" variant="ghost" @click="recheck">重试</UButton>
    </div>
  </section>

  <section v-else-if="recoveredVisible" class="integrity-recovered panel-card" title="数据已恢复">
    <span class="recovered-mark"><span class="draw-check">✓</span></span>
    <div><strong>数据已恢复</strong><p>本次检查未发现数据异常，可以继续正常操作。</p></div>
  </section>

  <DialogPanel v-model="drawerVisible" title="异常明细" description="按类别查看完整异常记录" drawer width="680px">
    <div class="integrity-detail-toolbar">
      <USelect v-model="selectedKey" class="integrity-detail-select" :items="detailCategoryItems" value-key="value" aria-label="选择异常类别" @update:model-value="onCategoryChange" />
      <span v-if="detailCheck?.checked_at || integrityCheckedAt" class="integrity-checked-at">检查时间：{{ detailCheck?.checked_at || integrityCheckedAt }}</span>
    </div>

    <div v-if="detailError" class="detail-error" role="alert">
      <strong>异常明细加载失败</strong><span>{{ detailErrorMessage }}</span><UButton color="primary" variant="ghost" size="sm" @click="retryDetail">重试</UButton>
    </div>
    <div v-else-if="detailLoading && !detailCheck" class="detail-loading arrive" role="status">正在加载异常明细…</div>
    <!-- 换类别、翻页时上一份明细留在原位淡一层，不先塌成一行「正在加载」再撑开（分页也不会从指针底下跳走） -->
    <div v-else-if="detailCheck" class="is-stale-able" :class="{ 'is-stale': detailLoading }" :aria-busy="detailLoading || undefined">
      <h3 class="integrity-detail-title">{{ detailCheck.title }}</h3>
      <section v-if="detailCheck.ok === true" class="detail-recovered" title="该类别已恢复"><strong>该类别已恢复</strong><p>本次检查未发现该类别的数据异常。</p></section>
      <template v-else>
        <ul v-if="detailCheck.samples.length" class="integrity-detail-samples">
          <li v-for="(sample, index) in detailCheck.samples" :key="`${detailCheck.key}-${index}`">
            <span>{{ sample }}</span>
            <UButton v-if="issueLink(detailCheck.targets[index])" size="xs" color="neutral" variant="outline" trailing-icon="i-lucide-arrow-right" :to="issueLink(detailCheck.targets[index]).to" data-test="issue-link" @click="drawerVisible = false">{{ issueLink(detailCheck.targets[index]).label }}</UButton>
          </li>
        </ul>
        <div v-else class="detail-empty">该类别暂无异常明细</div>
        <div class="integrity-detail-advice">建议：{{ detailCheck.advice }}</div>
      </template>
      <div class="integrity-detail-footer">
        <span class="text-muted">共 {{ detailTotal }} 项异常</span>
        <ListPagination v-if="detailTotal > pageSize" v-model:page="detailPage" :page-size="pageSize" :total="detailTotal" @change="onPageChange" />
      </div>
    </div>
  </DialogPanel>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { getSystemInvariants } from '../api'
import { useUserStore } from '../stores/user'
import { INTEGRITY_PAGE, issueLink } from '../utils/integrityLinks'
import DialogPanel from './ui/DialogPanel.vue'
import ListPagination from './ui/ListPagination.vue'

const props = defineProps({ integrity: { type: Object, default: null } })
const emit = defineEmits(['checked'])
const userStore = useUserStore()
const isAdmin = computed(() => userStore.isAdmin)
const pageSize = 20
const fallbackAdvice = '请联系管理员核查后再进行收款、退租等资金操作。'

const normalizeIssue = (issue, index = 0, legacy = false, sampleLimit = null) => {
  const violations = Number(issue?.violations)
  const samples = Array.isArray(issue?.samples) ? issue.samples.map((sample) => String(sample)) : []
  // 处理目标与样本一一对应（后端 invariants 的 targets）；截样本时一起截，对不上的位置当没有目标
  const targets = samples.map((_, i) => (Array.isArray(issue?.targets) ? issue.targets[i] ?? null : null))
  return {
    key: String(issue?.key || `legacy-${index}`), label: String(issue?.label || issue?.title || '数据一致性异常'), title: String(issue?.title || issue?.label || '数据一致性异常'),
    violations: Number.isFinite(violations) ? violations : null, samples: sampleLimit == null ? samples : samples.slice(0, sampleLimit), targets: sampleLimit == null ? targets : targets.slice(0, sampleLimit), advice: String(issue?.advice || fallbackAdvice), has_more: Boolean(issue?.has_more), checked_at: issue?.checked_at || null, legacy, ok: issue?.ok,
  }
}
const rawIssues = (value) => Array.isArray(value?.issues) ? value.issues : Array.isArray(value?.checks) ? value.checks : []
const normalizeIssues = (value) => {
  const normalized = rawIssues(value).map((issue, index) => normalizeIssue(issue, index, false, 3)).filter((issue) => issue.ok === false || (issue.violations != null && issue.violations > 0) || (issue.ok == null && !value?.ok))
  if (normalized.length) return normalized
  if (Array.isArray(value?.broken)) return value.broken.map((label, index) => normalizeIssue({ label }, index, true))
  return []
}
const issues = computed(() => normalizeIssues(props.integrity))
const expanded = ref(false)
const showAlert = computed(() => Boolean(props.integrity && !props.integrity.ok && issues.value.length))
const integrityCheckedAt = computed(() => props.integrity?.checked_at || '')
const totalViolations = computed(() => issues.value.reduce((total, issue) => total + (issue.violations ?? 1), 0))
const overviewTitle = computed(() => `发现${totalViolations.value}项数据异常`)
const canInspect = (issue) => !issue.legacy && Boolean(issue.key)
const formatCount = (issue) => issue.violations == null ? '需核查' : `${issue.violations} 项`
const remainingCount = (issue) => issue.violations == null ? 0 : Math.max(issue.violations - issue.samples.length, 0)
const detailCategoryItems = computed(() => issues.value.map((issue) => ({ label: issue.title, value: issue.key, disabled: !canInspect(issue) })))

const hadBroken = ref(false)
const previousBroken = ref(null)
const recoveredVisible = ref(false)
watch(() => props.integrity, (value) => {
  const broken = Boolean(value && !value.ok)
  if (broken) { hadBroken.value = true; recoveredVisible.value = false }
  else if (hadBroken.value && previousBroken.value === true) recoveredVisible.value = true
  previousBroken.value = broken
}, { immediate: true, deep: true })

const checking = ref(false)
const checkError = ref(null)
const checkErrorMessage = computed(() => checkError.value?.message || '重新检查失败，请稍后重试')
let checkVersion = 0
const toDashboardIntegrity = (value) => {
  const normalized = normalizeIssues(value)
  return { ok: Boolean(value?.ok), checked_at: value?.checked_at || '', broken: normalized.map((issue) => issue.label), issues: normalized }
}
const recheck = async () => {
  if (!isAdmin.value || checking.value) return
  const version = ++checkVersion
  checking.value = true
  checkError.value = null
  try {
    const result = await getSystemInvariants()
    if (version !== checkVersion) return
    emit('checked', toDashboardIntegrity(result))
  } catch (error) {
    if (version === checkVersion) checkError.value = error
  } finally {
    if (version === checkVersion) checking.value = false
  }
}

const drawerVisible = ref(false)
const selectedKey = ref('')
const detailPage = ref(1)
const detailLoading = ref(false)
const detailError = ref(null)
const detailCheck = ref(null)
let detailVersion = 0
const selectedIssue = computed(() => issues.value.find((issue) => issue.key === selectedKey.value) || null)
const detailTotal = computed(() => detailCheck.value?.violations ?? selectedIssue.value?.violations ?? 0)
const detailErrorMessage = computed(() => detailError.value?.message || '异常明细加载失败，请重试')
const loadDetail = async (key = selectedKey.value, page = detailPage.value) => {
  if (!isAdmin.value || !key) return
  const version = ++detailVersion
  selectedKey.value = key
  detailPage.value = page
  detailLoading.value = true
  detailError.value = null
  try {
    const result = await getSystemInvariants({ check_key: key, page, page_size: pageSize })
    if (version !== detailVersion || !drawerVisible.value) return
    const check = Array.isArray(result?.checks) ? result.checks.find((item) => String(item.key) === String(key)) : null
    if (!check) throw new Error('该异常类别的明细未返回，请重新检查')
    detailCheck.value = normalizeIssue({ ...check, checked_at: result.checked_at })
  } catch (error) {
    if (version === detailVersion && drawerVisible.value) detailError.value = error
  } finally {
    if (version === detailVersion) detailLoading.value = false
  }
}
const openDetails = (issue) => {
  if (!isAdmin.value || !canInspect(issue)) return
  drawerVisible.value = true
  selectedKey.value = issue.key
  detailPage.value = 1
  loadDetail(issue.key, 1)
}
const onCategoryChange = (key) => { if (key && drawerVisible.value) loadDetail(key, 1) }
const onPageChange = (page) => { if (drawerVisible.value && page) loadDetail(selectedKey.value, page) }
const retryDetail = () => loadDetail(selectedKey.value, detailPage.value)
const clearDetail = () => { detailVersion += 1; detailLoading.value = false; detailError.value = null; detailCheck.value = null }
const onDrawerClosed = () => { if (!drawerVisible.value) clearDetail() }
watch(drawerVisible, (visible) => { if (!visible) clearDetail() }, { flush: 'sync' })
onBeforeUnmount(() => { checkVersion += 1; detailVersion += 1 })

defineExpose({ issues, expanded, showAlert, overviewTitle, isAdmin, checking, checkError, recheck, drawerVisible, selectedKey, detailPage, detailLoading, detailError, detailCheck, detailTotal, openDetails, onCategoryChange, onPageChange, retryDetail, onDrawerClosed, normalizeIssues })
</script>

<style scoped>
/* 自己留底边距：它下面紧跟数据条，不留就和下一块粘成一张卡 */
.integrity-alert { margin-bottom: var(--sp-2); padding: var(--sp-2); border-color: var(--danger-border); }
.integrity-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--sp-2); }
.eyebrow { color: var(--danger); font-size: var(--fs-xs); font-weight: 600; }
.integrity-heading h2 { margin: var(--sp-05) 0; color: var(--text-title); font-size: var(--fs-md); }
.integrity-heading p { margin: 0; color: var(--text-secondary); font-size: var(--fs-sm); }
.issue-mark, .recovered-mark { display: grid; place-items: center; flex: 0 0 var(--sp-3); width: var(--sp-3); height: var(--sp-3); border-radius: 50%; font-weight: 700; }
.issue-mark { background: var(--danger-soft); color: var(--danger); }
.integrity-issue { padding: var(--sp-15) 0; border-top: 1px solid var(--line-soft); }
.integrity-issue-head { display: flex; align-items: center; gap: var(--sp-1); flex-wrap: wrap; }
.integrity-issue-title, .integrity-detail-title { color: var(--text-title); font-size: var(--fs-sm); font-weight: 600; }
.issue-count { padding: var(--sp-05) var(--sp-1); border-radius: 999px; background: var(--danger-soft); color: var(--danger); font-size: var(--fs-xs); }
.integrity-samples, .integrity-detail-samples { margin: var(--sp-05) 0; padding-left: var(--sp-3); color: var(--text-secondary); font-size: var(--fs-sm); }
.integrity-samples li, .integrity-detail-samples li { white-space: pre-wrap; overflow-wrap: anywhere; }
/* 有跳转按钮的样本：说明在左、按钮在右，说明太长时换行，按钮不被挤走 */
.integrity-samples li:has(> span), .integrity-detail-samples li:has(> span) { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-1); }
.integrity-samples li > span, .integrity-detail-samples li > span { min-width: 0; }
.integrity-samples li > :not(span), .integrity-detail-samples li > :not(span) { flex-shrink: 0; }
.integrity-more, .integrity-advice, .integrity-detail-advice, .integrity-contact { color: var(--text-secondary); font-size: var(--fs-sm); line-height: 1.6; }
.integrity-actions, .integrity-detail-toolbar, .integrity-detail-footer { display: flex; align-items: center; gap: var(--sp-1); flex-wrap: wrap; }
.integrity-actions { margin-top: var(--sp-1); }
.integrity-error, .detail-error { color: var(--danger); font-size: var(--fs-sm); }
.integrity-recovered { display: flex; align-items: center; gap: var(--sp-1); margin-bottom: var(--sp-3); padding: var(--sp-2); border-color: var(--success); }
.recovered-mark { background: var(--success); color: var(--on-primary); }
.integrity-recovered strong { color: var(--text-title); }
.integrity-recovered p { margin: var(--sp-05) 0 0; color: var(--text-secondary); font-size: var(--fs-sm); }
.integrity-detail-toolbar { margin-bottom: var(--sp-2); }
.integrity-detail-select { min-width: 240px; flex: 1; }
.integrity-checked-at { color: var(--text-muted); font-size: var(--fs-xs); }
.detail-error { display: flex; flex-direction: column; gap: var(--sp-1); padding: var(--sp-15); border: 1px solid var(--danger-border); border-radius: var(--radius-control); background: var(--danger-soft); }
.detail-loading, .detail-empty { padding: var(--sp-3) 0; color: var(--text-muted); text-align: center; }
.detail-recovered { padding: var(--sp-15); border: 1px solid var(--success); border-radius: var(--radius-control); background: var(--success-soft); color: var(--success); }
.detail-recovered p { margin: var(--sp-05) 0 0; color: var(--text-secondary); font-size: var(--fs-sm); }
.integrity-detail-footer { justify-content: space-between; margin-top: var(--sp-2); }
@media (max-width: 767px) { .integrity-detail-select { min-width: 100%; } }
</style>
