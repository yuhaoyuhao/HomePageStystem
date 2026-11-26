<template>
  <div class="tenant-page">
    <PageHeader title="租客管理" description="维护租客档案，核对联系方式与入住情况">
      <template #actions><UButton color="primary" icon="i-lucide-plus" @click="openDialog()">新增租客</UButton></template>
    </PageHeader>

    <div class="tenant-layout">
      <section class="page-card tenant-list-panel">
        <div class="filter-bar tenant-filters">
          <UFormField label="搜索租客" name="tenant-keyword" class="tenant-search-field">
            <UInput v-model="query.keyword" icon="i-lucide-search" placeholder="姓名或手机号，输入即搜" class="tenant-search" aria-label="搜索租客" @keydown.enter="onPlainEnter($event, searchNow)">
              <template v-if="query.keyword" #trailing><UButton color="neutral" variant="link" size="sm" icon="i-lucide-x" aria-label="清除搜索" @click="clearSearch" /></template>
            </UInput>
          </UFormField>
          <FilterTabs v-model="tenantFilter" :items="filterItems" @update:model-value="applyFilter" />
          <SectionTabs v-model="viewMode" :items="viewTabs" label="视图" variant="pill" />
        </div>

        <!-- 已有数据时搜索 / 筛选不把整块换成骨架（D-17）：旧名单留在原位淡一层，新名单到了再亮回来 -->
        <LoadState :error="error" :loading="loading && !items.length" shape="table" :empty="!loading && !items.length" error-description="租客加载失败，请重试" :empty-description="query.keyword || tenantFilter ? '没有符合条件的租客' : '还没有租客档案。签合同时可以顺手建档，也可以先在这里新增。'" @retry="load">
          <UButton v-if="query.keyword || tenantFilter" color="neutral" variant="outline" icon="i-lucide-x" @click="clearAllFilters">清除搜索和筛选</UButton>
          <UButton v-else color="primary" icon="i-lucide-plus" @click="openDialog()">新增租客</UButton>
        </LoadState>
        <div v-if="!error && items.length" class="is-stale-able" :class="{ 'is-stale': loading }" :aria-busy="loading || undefined">
          <!-- 卡片视图不受 .desktop-only 约束：窄屏表格读不了，卡片才是窄屏该看的样子。
               原来卡片被包在 .desktop-only 里，窄屏切到「卡片」会一屏空白。 -->
          <div v-if="viewMode === 'card'" class="people arrive">
            <button v-for="row in items" :key="row.id" type="button" class="person" @click="openTenantDrawer(row)">
              <span class="person-top">
                <span class="person-avatar" aria-hidden="true">{{ (row.name || '？').slice(0, 1) }}</span>
                <span class="person-id">
                  <span class="person-name">{{ row.name }}</span>
                  <span class="person-room">{{ row.current_lease ? [row.current_lease.courtyard_name, row.current_lease.room_no].filter(Boolean).join(' · ') : '无在租房间' }}</span>
                </span>
                <StatusBadge v-if="row.is_blacklist" :map="BLACKLIST_STATUS" status="blacklist" strong />
              </span>
              <span class="person-facts">
                <span class="person-fact"><b class="num">{{ row.phone || '—' }}</b><span>手机号</span></span>
                <span class="person-fact"><b class="num">{{ row.id_card_masked || '—' }}</b><span>证件号</span></span>
              </span>
            </button>
          </div>

          <div class="desktop-only">
          <DataTable v-if="viewMode === 'list'" :rows="items" :columns="tenantColumns" :loading="loading" :empty-label="query.keyword || tenantFilter ? '没有符合条件的租客' : '暂无租客'" selectable @select="openTenantDrawer">
            <template #name="{ row }">
              <div class="name-cell"><strong>{{ row.name }}</strong><StatusBadge v-if="row.is_blacklist" :map="BLACKLIST_STATUS" status="blacklist" strong /></div>
            </template>
            <template #gender="{ row }">{{ genderLabel(row.gender) }}</template>
            <template #phone="{ row }"><span class="num">{{ row.phone || '—' }}</span></template>
            <template #id_card="{ row }">
              <span class="id-card-cell num" :title="idCardText(row)">{{ idCardText(row) }}</span>
              <UButton v-if="isAdmin && row.has_id_card" color="neutral" variant="ghost" :icon="isShowing(row) ? 'i-lucide-eye-off' : 'i-lucide-eye'" :aria-label="isShowing(row) ? '隐藏身份证号' : '显示身份证号'" :aria-pressed="isShowing(row)" @click.stop="toggleIdCard(row)" />
            </template>
            <template #room="{ row }">
              <template v-if="row.current_lease">
                <RoomCode :code="row.current_lease.room_no" />
                <span class="table-sub" :title="row.current_lease.courtyard_name || '—'">{{ row.current_lease.courtyard_name || '—' }}</span>
              </template>
              <span v-else class="text-muted">—</span>
            </template>
            <template #status="{ row }"><StatusBadge v-bind="tenantBadge(row)" /></template>
            <template #created_at="{ row }"><span class="num">{{ formatDate(row.created_at) }}</span></template>
            <template #actions="{ row }">
              <div class="row-actions" @click.stop>
                <UButton color="neutral" variant="outline" @click="openTenantDrawer(row)">查看档案</UButton>
                <UButton color="neutral" variant="ghost" @click="openDialog(row)">编辑</UButton>
              </div>
            </template>
          </DataTable>
          </div>
          <!-- 手机卡片（D-11）：姓名、状态、电话、在住房间，点卡片看档案 -->
          <div v-if="viewMode === 'list'" class="mobile-only stack-cards">
            <button v-for="row in items" :key="row.id" type="button" class="stack-card tenant-card" @click="openTenantDrawer(row)">
              <span class="flex-between"><strong>{{ row.name }}</strong><StatusBadge v-bind="tenantBadge(row)" /></span>
              <span class="flex-between">
                <span class="num text-muted">{{ row.phone || '—' }}</span>
                <span v-if="row.current_lease" class="tenant-card-room"><RoomCode :code="row.current_lease.room_no" /><span class="text-muted">{{ row.current_lease.courtyard_name || '—' }}</span></span>
              </span>
            </button>
          </div>
        </div>

        <div class="tenant-footer">
          <!-- 页数、每页条数和总量统一由分页组件负责（DESIGN）。以前总数不足一页时换成纯文本，
               每页改成 50 后条数选择器就消失、改不回去（D-17） -->
          <ListPagination v-if="total > 0" v-model:page="query.page" v-model:page-size="query.page_size" :total="total" @change="load" />
        </div>
      </section>

      <DialogPanel v-model="drawerVisible" title="租客档案" description="查看租客资料与当前租约" drawer width="420px">
        <LoadState v-if="tenantDetailLoading && !selectedTenant" loading />
        <template v-if="selectedTenant">
          <div class="tenant-drawer-head">
            <span class="tenant-avatar"><UIcon name="i-lucide-user-round" /></span>
            <div><h2 :title="selectedTenant.name">{{ selectedTenant.name }}</h2><StatusBadge v-bind="tenantBadge(selectedTenant)" /></div>
          </div>
          <section class="drawer-section">
            <div class="panel-header"><h3>基本信息</h3><UButton color="neutral" variant="ghost" icon="i-lucide-pencil" @click="editFromDrawer(selectedTenant)">编辑</UButton></div>
            <dl class="detail-list compact">
              <div class="detail-row"><dt>性别</dt><dd>{{ genderLabel(selectedTenant.gender) }}</dd></div>
              <div class="detail-row"><dt>手机号</dt><dd class="num">{{ selectedTenant.phone || '—' }}</dd></div>
              <div class="detail-row"><dt>身份证号</dt><dd><span class="num">{{ idCardText(selectedTenant) }}</span><UButton v-if="isAdmin && selectedTenant.has_id_card" color="neutral" variant="ghost" size="sm" :icon="isShowing(selectedTenant) ? 'i-lucide-eye-off' : 'i-lucide-eye'" :aria-label="isShowing(selectedTenant) ? '隐藏身份证号' : '显示身份证号'" :aria-pressed="isShowing(selectedTenant)" @click="toggleIdCard(selectedTenant)" /></dd></div>
              <div class="detail-row"><dt>紧急联系人</dt><dd>{{ selectedTenant.emergency_contact || '—' }}</dd></div>
              <div class="detail-row"><dt>职业 / 来源</dt><dd>{{ [selectedTenant.occupation, selectedTenant.source].filter(Boolean).join(' · ') || '—' }}</dd></div>
              <div class="detail-row"><dt>备注</dt><dd>{{ selectedTenant.remark || '—' }}</dd></div>
            </dl>
          </section>
          <section v-if="selectedTenant.current_lease" class="drawer-section">
            <div class="panel-header"><h3>当前租约</h3><UButton color="neutral" variant="outline" @click="router.push(`/leases/${selectedTenant.current_lease.id}`)">打开合同</UButton></div>
            <dl class="detail-list compact">
              <div class="detail-row"><dt>房间</dt><dd><RoomCode :code="selectedTenant.current_lease.room_no" /> {{ selectedTenant.current_lease.courtyard_name || '' }}</dd></div>
              <div class="detail-row"><dt>合同期限</dt><dd class="num">{{ selectedTenant.current_lease.start_date }} 至 {{ selectedTenant.current_lease.end_date }}</dd></div>
            </dl>
          </section>
          <section v-else class="drawer-empty"><UIcon name="i-lucide-house" /><p>当前没有在租合同</p></section>
        </template>
        <template #footer>
          <UButton v-if="selectedTenant" color="neutral" variant="outline" :loading="blacklisting" @click="toggleBlack(selectedTenant)">{{ selectedTenant.is_blacklist ? '解除黑名单' : '加入黑名单' }}</UButton>
          <!-- 签过合同的档案后端不让删（ADR-0006），按钮点了必被拒，就不摆出来，改说能做什么 -->
          <UButton v-if="selectedTenant && isAdmin && selectedTenant.deletable" color="error" variant="ghost" icon="i-lucide-trash-2" class="drawer-danger" @click="remove(selectedTenant)">删除档案</UButton>
          <p v-else-if="selectedTenant && isAdmin && selectedTenant.deletable === false" class="drawer-note">签过合同的档案要留着对账，不能删除；不再往来可以加入黑名单。</p>
        </template>
      </DialogPanel>
    </div>

    <DialogPanel v-model="visible" :title="form.id ? '编辑租客' : '新增租客'" description="身份证号会加密保存，列表默认脱敏" :busy="saving" :dirty="formDirty" width="720px">
      <div class="form-stack">
        <div class="form-grid">
          <UFormField label="姓名" required><UInput v-model="form.name" /></UFormField>
          <UFormField label="性别"><USelect v-model="form.gender" :items="genderItems" value-key="value" :placeholder="GENDER.unknown" /></UFormField>
          <UFormField label="电话" required><UInput v-model="form.phone" /></UFormField>
          <UFormField label="身份证号"><UInput v-model="form.id_card_no" :placeholder="form.id ? '不修改请留空' : '选填'" /></UFormField>
          <UFormField label="职业"><UInput v-model="form.occupation" /></UFormField>
          <UFormField label="来源"><UInput v-model="form.source" placeholder="如：老客介绍" /></UFormField>
        </div>
        <UFormField label="紧急联系人"><UInput v-model="form.emergency_contact" placeholder="姓名 + 电话" /></UFormField>
        <UFormField label="备注"><UTextarea v-model="form.remark" :rows="3" /></UFormField>
      </div>
      <template #footer>
        <UButton color="neutral" variant="outline" :disabled="saving" @click="visible = false">取消</UButton>
        <UButton color="primary" :loading="saving" @click="save">保存</UButton>
      </template>
    </DialogPanel>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { listTenants, getTenant, createTenant, updateTenant, deleteTenant, setBlacklist } from '../api'
import { useListPage } from '../composables/useListPage'
import { GENDER, LEASE_STATUS, formatDate, genderLabel, genderOptions } from '../utils/format'
import { onPlainEnter } from '../utils/keyboard'
import { notify, confirmAction, promptAction } from '../services/feedback'
import { useUserStore } from '../stores/user'
import PageHeader from '../components/ui/PageHeader.vue'
import DataTable from '../components/ui/DataTable.vue'
import DialogPanel from '../components/ui/DialogPanel.vue'
import FilterTabs from '../components/ui/FilterTabs.vue'
import ListPagination from '../components/ui/ListPagination.vue'
import LoadState from '../components/ui/LoadState.vue'
import StatusBadge from '../components/ui/StatusBadge.vue'
import RoomCode from '../components/ui/RoomCode.vue'
import SectionTabs from '../components/ui/SectionTabs.vue'
import { useFormSnapshot } from '../utils/formSnapshot'

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()
const isAdmin = computed(() => userStore.isAdmin)
const saving = ref(false)
const { items, total, loading, error, query, load, reload } = useListPage(listTenants, { keyword: '', in_rent: '', is_blacklist: '' })
const tenantFilter = ref('')
const filterItems = [
  { label: '全部', value: '' },
  { label: '在住', value: 'in_rent' },
  { label: '黑名单', value: 'blacklist', color: 'var(--danger)' },
]
// 性别标签来自后端 /meta/enums（D-22）；不选 = 未填（C-26）
const genderItems = computed(() => genderOptions())
const BLACKLIST_STATUS = { blacklist: { label: '黑名单', type: 'danger' } }
// 没有占用合同、也没真正退租过（新建档或只有被取消的合同）：不借用合同状态的「已退租」（D-04）
const NO_LEASE_STATUS = { none: { label: '未入住', type: 'neutral' } }
const tenantBadge = (t) => {
  if (t.is_blacklist) return { map: BLACKLIST_STATUS, status: 'blacklist', strong: true }
  if (t.current_lease) return { map: LEASE_STATUS, status: t.current_lease.status }
  if (t.moved_out) return { map: LEASE_STATUS, status: 'terminated' }
  return { map: NO_LEASE_STATUS, status: 'none' }
}
const viewMode = ref('list')
const viewTabs = [{ label: '列表', value: 'list' }, { label: '卡片', value: 'card' }]

// 输入即搜：停手 300ms 再查，不必找回车或「查询」按钮；回车仍然立刻查
let searchTimer = null
const searchNow = () => { clearTimeout(searchTimer); return reload() }
watch(() => query.keyword, () => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(reload, 300)
})
onBeforeUnmount(() => clearTimeout(searchTimer))
const clearSearch = () => { query.keyword = ''; searchNow() }
const clearAllFilters = () => {
  query.keyword = ''
  tenantFilter.value = ''
  query.in_rent = ''
  query.is_blacklist = ''
  searchNow()
}

const tenantColumns = [
  { key: 'name', label: '姓名', width: '124px' },
  { key: 'gender', label: '性别', width: '72px' },
  { key: 'phone', label: '手机号', width: '148px' },
  { key: 'id_card', label: '身份证号', width: '220px' },
  { key: 'room', label: '当前房间', width: '164px' },
  { key: 'status', label: '档案状态', width: '124px' },
  { key: 'created_at', label: '创建日期', width: '124px' },
  { key: 'actions', label: '操作', align: 'right', width: '168px' },
]

const applyFilter = (value) => {
  query.in_rent = value === 'in_rent' ? 1 : ''
  query.is_blacklist = value === 'blacklist' ? 1 : ''
  reload()
}

// 证件号原文：第一次点眼睛才向后端取（取的时候记一条操作日志），之后只切换显示和隐藏，不再重复取
const revealed = reactive({})
const showingIdCard = reactive({})
watch(items, () => {
  Object.keys(revealed).forEach((key) => delete revealed[key])
  Object.keys(showingIdCard).forEach((key) => delete showingIdCard[key])
})
const isShowing = (row) => Boolean(showingIdCard[row.id] && revealed[row.id])
const idCardText = (row) => (isShowing(row) ? revealed[row.id] : row.id_card_masked) || '—'
const fetchIdCard = async (row) => {
  const data = await getTenant(row.id, true)
  if (!data.id_card_no) {
    notify.info('该租客未登记身份证号')
    return false
  }
  revealed[row.id] = data.id_card_no
  if (selectedTenant.value?.id === row.id) selectedTenant.value = { ...selectedTenant.value, ...data }
  return true
}
const toggleIdCard = async (row) => {
  if (isShowing(row)) {
    showingIdCard[row.id] = false
    return
  }
  if (!revealed[row.id] && !(await fetchIdCard(row))) return
  showingIdCard[row.id] = true
}

const drawerVisible = ref(false)
const selectedTenant = ref(null)
const tenantDetailLoading = ref(false)
let tenantDetailVersion = 0
const openTenantDrawer = async (row) => {
  const version = ++tenantDetailVersion
  // 重开同一个人（编辑、拉黑之后）时先留着旧内容，换成新数据时不闪一下骨架
  const keep = selectedTenant.value?.id === row.id ? selectedTenant.value : null
  selectedTenant.value = row.name ? row : keep
  drawerVisible.value = true
  tenantDetailLoading.value = true
  try {
    const detail = await getTenant(row.id)
    if (version === tenantDetailVersion) selectedTenant.value = { ...row, ...detail }
  } catch {
    // 列表行已经可以展示基础档案，详情请求失败时保留它并交给请求层提示。
    if (version === tenantDetailVersion && !selectedTenant.value) drawerVisible.value = false
  } finally {
    if (version === tenantDetailVersion) tenantDetailLoading.value = false
  }
}
watch(() => route.query?.tenant_id, value => {
  const id = Number(Array.isArray(value) ? value[0] : value)
  if (!Number.isSafeInteger(id) || id <= 0) return
  openTenantDrawer(items.value.find(tenant => tenant.id === id) || { id })
}, { immediate: true })

const visible = ref(false)
const emptyForm = () => ({ id: null, name: '', gender: null, phone: '', id_card_no: '', occupation: '', source: '', emergency_contact: '', remark: '' })
const form = reactive(emptyForm())
const { take: snapshotForm, dirty: formDirty } = useFormSnapshot(form)
// 从档案抽屉点「编辑」：先收起抽屉（两个浮层不叠），编辑框关掉后再把抽屉开回来、内容是新的
let returnToTenant = null
const openDialog = (row) => {
  if (saving.value) return
  Object.assign(form, row ? { id: row.id, name: row.name, gender: row.gender, phone: row.phone, id_card_no: '', occupation: row.occupation || '', source: row.source || '', emergency_contact: row.emergency_contact || '', remark: row.remark || '' } : emptyForm())
  snapshotForm()
  visible.value = true
}
const editFromDrawer = (row) => {
  returnToTenant = row.id
  drawerVisible.value = false
  openDialog(row)
}
watch(visible, (open) => {
  if (open || !returnToTenant) return
  const id = returnToTenant
  returnToTenant = null
  openTenantDrawer({ id })
})
const save = async () => {
  if (saving.value) return
  if (!form.name || !form.phone) return notify.warning('请填写姓名和电话')
  saving.value = true
  try {
    const payload = { ...form }
    if (form.id && !payload.id_card_no) delete payload.id_card_no
    if (form.id) await updateTenant(form.id, payload)
    else await createTenant(payload)
    notify.success(form.id ? `已保存 ${form.name} 的档案` : `已新增租客 ${form.name}`)
    visible.value = false
    await load()
  } finally {
    saving.value = false
  }
}

const blacklisting = ref(false)
const toggleBlack = async (row) => {
  if (blacklisting.value) return
  let payload
  if (row.is_blacklist) {
    payload = { is_blacklist: false }
  } else {
    const reason = await promptAction(`以后给 ${row.name} 签约时，系统会先拦下来提醒。`, { title: `把 ${row.name} 加入黑名单`, inputType: 'text', inputLabel: '拉黑原因（选填）', placeholder: '例如：欠租三个月', confirmLabel: '加入黑名单' })
    if (reason === null) return
    payload = { is_blacklist: true, remark: reason || undefined }
  }
  blacklisting.value = true
  try {
    await setBlacklist(row.id, payload)
  } finally {
    blacklisting.value = false
  }
  // 解除黑名单不再先问一遍：它随时能再加回去，提示上直接给「撤销」
  const refresh = () => {
    if (drawerVisible.value && selectedTenant.value?.id === row.id) openTenantDrawer({ id: row.id })
    return load()
  }
  const undo = async () => {
    // 撤销拉黑时把那次写进备注的原因一起收回，备注回到拉黑前的样子
    await setBlacklist(row.id, payload.is_blacklist && payload.remark
      ? { is_blacklist: false, retract_remark: payload.remark }
      : { is_blacklist: !payload.is_blacklist })
    notify.info(payload.is_blacklist ? `已撤销，${row.name} 不在黑名单了` : `已撤销，${row.name} 回到黑名单`)
    await refresh()
  }
  notify.success(payload.is_blacklist ? `已把 ${row.name} 加入黑名单` : `已解除 ${row.name} 的黑名单`, { undo })
  await refresh()
}

const remove = async (row) => {
  if (!await confirmAction(`删除「${row.name}」的档案后不能恢复。确定删除吗？`, { title: '删除租客档案', tone: 'danger', confirmLabel: '删除', cancelLabel: '不删了' })) return
  await deleteTenant(row.id)
  notify.success(`已删除 ${row.name} 的档案`)
  drawerVisible.value = false
  await load()
}
</script>

<style scoped>
.drawer-danger { margin-left: auto; }
.drawer-note { flex: 1 1 12rem; margin: 0; color: var(--text-muted); font-size: var(--fs-xs); line-height: 1.5; }

.people { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--sp-15); padding: var(--sp-2); }
.person { display: flex; flex-direction: column; gap: var(--sp-15); padding: var(--sp-2); border: 1px solid var(--line); border-radius: var(--radius-control); background: var(--card); text-align: start; cursor: pointer; transition: border-color var(--dur-fast) var(--ease-out), box-shadow var(--dur-fast) var(--ease-out), transform var(--dur-fast) var(--ease-out); }
.person:hover { border-color: var(--border); box-shadow: var(--shadow-hover); transform: translateY(-1px); }
.person-top { display: flex; align-items: center; gap: var(--sp-1); }
.person-avatar { display: grid; place-items: center; width: 38px; height: 38px; flex: none; border-radius: 50%; background: var(--success-soft); color: var(--primary-ink); font-size: var(--fs-md); font-weight: 650; }
.person-id { flex: 1; min-width: 0; }
.person-name { display: block; font-size: var(--fs-md); font-weight: 650; color: var(--text-title); }
.person-room { display: block; font-size: var(--fs-2xs); color: var(--text-muted); }
.person-facts { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--sp-1); }
.person-fact b { display: block; font-size: var(--fs-xs); font-weight: 600; color: var(--text-title); font-variant-numeric: tabular-nums; overflow: hidden; text-overflow: ellipsis; }
.person-fact span { display: block; font-size: var(--fs-2xs); color: var(--text-muted); margin-top: var(--sp-0); }
@media (max-width: 1180px) { .people { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 767px) { .people { grid-template-columns: minmax(0, 1fr); } }
</style>
<style scoped>
.tenant-layout { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--sp-2); }
.tenant-list-panel { min-width: 0; }
.tenant-filters { display: flex; min-width: 0; align-items: flex-end; gap: var(--sp-2); margin-bottom: var(--sp-2); }
.tenant-filters :deep(.filter-tabs) { min-width: 0; flex: 1 1 auto; margin-bottom: 0; }
.tenant-search-field { width: min(240px, 100%); min-width: 180px; flex: 1 1 240px; }
.tenant-search { width: 100%; }
.name-cell { display: flex; min-width: 0; align-items: center; gap: var(--sp-1); flex-wrap: wrap; }
.name-cell strong { min-width: 0; overflow-wrap: anywhere; }
.id-card-cell { display: inline-block; min-width: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.table-sub { display: block; margin-top: var(--sp-05); color: var(--text-muted); font-size: var(--fs-xs); }
.row-actions { display: inline-flex; min-width: 0; align-items: center; gap: var(--sp-05); flex-wrap: wrap; }
.tenant-card { display: grid; gap: var(--sp-1); width: 100%; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.tenant-card-room { display: inline-flex; min-width: 0; align-items: baseline; gap: var(--sp-1); }
.tenant-footer { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); margin-top: var(--sp-2); flex-wrap: wrap; }
.tenant-drawer-head { display: flex; min-width: 0; align-items: center; gap: var(--sp-1); border-bottom: 1px solid var(--line-soft); padding-bottom: var(--sp-2); }
.tenant-drawer-head > div { display: flex; min-width: 0; align-items: center; gap: var(--sp-1); flex-wrap: wrap; }
.tenant-drawer-head h2 { min-width: 0; margin: 0; color: var(--text-title); font-size: var(--fs-section); overflow-wrap: anywhere; }
.tenant-avatar { display: inline-flex; width: 48px; height: 48px; align-items: center; justify-content: center; border-radius: 50%; background: var(--primary-light); color: var(--primary-ink); }
.drawer-section { margin-top: var(--sp-2); border: 1px solid var(--line-soft); border-radius: var(--radius-control); padding: var(--sp-15); }
.drawer-section .panel-header { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-1); margin-bottom: var(--sp-1); }
.drawer-section h3 { margin: 0; color: var(--text-title); font-size: var(--fs-md); text-wrap: balance; }
/* 明细行样式在全局 .detail-list.compact；这里只让值一栏能放下「证件号 + 眼睛按钮」 */
.detail-row dd { display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: var(--sp-1); }
.drawer-empty { display: grid; place-items: center; padding: var(--sp-5) 0; color: var(--text-muted); text-align: center; }
.drawer-empty p { margin: var(--sp-1) 0 0; }

@media (max-width: 767px) {
  .tenant-filters { align-items: stretch; flex-direction: column; gap: var(--sp-1); }
  /* 列方向下 flex-basis 作用于高度：不清掉会让搜索框被撑成 240px 高，
     搜索框与筛选条之间出现一大片空白 */
  .tenant-search-field { width: 100%; min-width: 0; flex: 0 0 auto; }
  .tenant-filters :deep(.filter-tabs) { width: 100%; flex: 0 0 auto; }
}
</style>
