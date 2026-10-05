<template>
  <div class="tenant-page">
    <PageHeader title="租客管理" description="维护租客档案，核对联系方式与入住情况">
      <template #actions><UButton color="primary" icon="i-lucide-plus" @click="openDialog()">新增租客</UButton></template>
    </PageHeader>

    <div class="tenant-layout">
      <section class="page-card tenant-list-panel">
        <div class="filter-bar tenant-filters">
          <UFormField label="搜索租客" name="tenant-keyword" class="tenant-search-field">
            <UInput v-model="query.keyword" icon="i-lucide-search" placeholder="姓名或手机号" class="tenant-search" @keyup.enter="reload" />
          </UFormField>
          <FilterTabs v-model="tenantFilter" :items="filterItems" @update:model-value="applyFilter" />
        </div>

        <LoadState :error="error" :loading="loading" :empty="!items.length" error-description="租客加载失败，请重试" :empty-description="query.keyword || tenantFilter ? '没有符合条件的租客' : '暂无租客'" @retry="load" />
        <template v-if="!loading && !error && items.length">
          <DataTable :rows="items" :columns="tenantColumns" :loading="loading" :empty-label="query.keyword || tenantFilter ? '没有符合条件的租客' : '暂无租客'" selectable @select="openTenantDrawer">
            <template #name="{ row }">
              <div class="name-cell"><strong>{{ row.name }}</strong><StatusBadge v-if="row.is_blacklist" :map="BLACKLIST_STATUS" status="blacklist" strong /></div>
            </template>
            <template #gender="{ row }">{{ row.gender === 2 ? '女' : '男' }}</template>
            <template #phone="{ row }"><span class="num">{{ row.phone || '—' }}</span></template>
            <template #id_card="{ row }">
              <span class="id-card-cell num" :title="revealed[row.id] || row.id_card_masked || '—'">{{ revealed[row.id] || row.id_card_masked || '—' }}</span>
              <UButton v-if="isAdmin && row.has_id_card && !revealed[row.id]" color="primary" variant="ghost" @click.stop="reveal(row)">查看原文</UButton>
            </template>
            <template #room="{ row }">
              <template v-if="row.current_lease">
                <RoomCode :code="row.current_lease.room_no" size="sm" />
                <span class="table-sub" :title="row.current_lease.courtyard_name || '—'">{{ row.current_lease.courtyard_name || '—' }}</span>
              </template>
              <span v-else class="text-muted">—</span>
            </template>
            <template #status="{ row }">
              <StatusBadge v-if="row.is_blacklist" :map="BLACKLIST_STATUS" status="blacklist" strong />
              <StatusBadge v-else-if="row.current_lease" :map="LEASE_STATUS" :status="row.current_lease.status" />
              <span v-else class="text-muted">已退租</span>
            </template>
            <template #created_at="{ row }"><span class="num">{{ formatDate(row.created_at) }}</span></template>
            <template #actions="{ row }">
              <div class="row-actions" @click.stop>
                <UButton color="primary" variant="ghost" @click="openTenantDrawer(row)">查看档案</UButton>
                <UButton color="neutral" variant="ghost" @click="openDialog(row)">编辑</UButton>
              </div>
            </template>
          </DataTable>
        </template>

        <div class="tenant-footer">
          <span v-if="total <= query.page_size" class="text-muted">共 {{ total }} 条</span>
          <ListPagination v-if="total > query.page_size" v-model:page="query.page" v-model:page-size="query.page_size" :total="total" @change="load" />
        </div>
      </section>

      <DialogPanel v-model="drawerVisible" title="租客档案" description="查看租客资料与当前租约" drawer width="420px">
        <template v-if="selectedTenant">
          <div class="tenant-drawer-head">
            <span class="tenant-avatar"><UIcon name="i-lucide-user-round" /></span>
            <div><h2 :title="selectedTenant.name">{{ selectedTenant.name }}</h2><StatusBadge v-if="selectedTenant.is_blacklist" :map="BLACKLIST_STATUS" status="blacklist" strong /><StatusBadge v-else-if="selectedTenant.current_lease" :map="LEASE_STATUS" :status="selectedTenant.current_lease.status" /></div>
          </div>
          <section class="drawer-section">
            <div class="panel-header"><h3>基本信息</h3><UButton color="primary" variant="ghost" icon="i-lucide-pencil" @click="openDialog(selectedTenant)">编辑</UButton></div>
            <dl class="detail-list">
              <div class="detail-row"><dt>性别</dt><dd>{{ selectedTenant.gender === 2 ? '女' : '男' }}</dd></div>
              <div class="detail-row"><dt>手机号</dt><dd class="num">{{ selectedTenant.phone || '—' }}</dd></div>
              <div class="detail-row"><dt>身份证号</dt><dd><span class="num">{{ revealed[selectedTenant.id] || selectedTenant.id_card_masked || '—' }}</span><UButton v-if="isAdmin && selectedTenant.has_id_card && !revealed[selectedTenant.id]" color="primary" variant="outline" size="sm" @click="reveal(selectedTenant)">查看原文</UButton></dd></div>
              <div class="detail-row"><dt>紧急联系人</dt><dd>{{ selectedTenant.emergency_contact || '—' }}</dd></div>
              <div class="detail-row"><dt>职业 / 来源</dt><dd>{{ [selectedTenant.occupation, selectedTenant.source].filter(Boolean).join(' · ') || '—' }}</dd></div>
              <div class="detail-row"><dt>备注</dt><dd>{{ selectedTenant.remark || '—' }}</dd></div>
            </dl>
          </section>
          <section v-if="selectedTenant.current_lease" class="drawer-section">
            <div class="panel-header"><h3>当前租约</h3><UButton color="primary" variant="outline" @click="router.push(`/leases/${selectedTenant.current_lease.id}`)">查看合同</UButton></div>
            <dl class="detail-list">
              <div class="detail-row"><dt>房间</dt><dd><RoomCode :code="selectedTenant.current_lease.room_no" size="sm" /> {{ selectedTenant.current_lease.courtyard_name || '' }}</dd></div>
              <div class="detail-row"><dt>合同期限</dt><dd class="num">{{ selectedTenant.current_lease.start_date }} 至 {{ selectedTenant.current_lease.end_date }}</dd></div>
            </dl>
          </section>
          <section v-else class="drawer-empty"><UIcon name="i-lucide-house" /><p>当前没有在租合同</p></section>
        </template>
        <template #footer>
          <UButton v-if="selectedTenant" color="neutral" variant="outline" @click="toggleBlack(selectedTenant)">{{ selectedTenant.is_blacklist ? '解除黑名单' : '加入黑名单' }}</UButton>
          <UButton v-if="selectedTenant && isAdmin" color="error" variant="outline" icon="i-lucide-trash-2" @click="remove(selectedTenant)">删除档案</UButton>
        </template>
      </DialogPanel>
    </div>

    <DialogPanel v-model="visible" :title="form.id ? '编辑租客' : '新增租客'" description="身份证号会加密保存，列表默认脱敏" :busy="saving" width="720px">
      <div class="form-stack">
        <div class="form-grid">
          <UFormField label="姓名" required><UInput v-model="form.name" /></UFormField>
          <UFormField label="性别"><USelect v-model="form.gender" :items="genderOptions" value-key="value" /></UFormField>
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
import { computed, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { listTenants, getTenant, createTenant, updateTenant, deleteTenant, setBlacklist } from '../api'
import { useListPage } from '../composables/useListPage'
import { LEASE_STATUS, formatDate } from '../utils/format'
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

const router = useRouter()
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
const genderOptions = [{ label: '男', value: 1 }, { label: '女', value: 2 }]
const BLACKLIST_STATUS = { blacklist: { label: '黑名单', type: 'danger' } }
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

const revealed = reactive({})
watch(items, () => Object.keys(revealed).forEach((key) => delete revealed[key]))
const reveal = async (row) => {
  const data = await getTenant(row.id, true)
  if (data.id_card_no) {
    revealed[row.id] = data.id_card_no
    if (selectedTenant.value?.id === row.id) selectedTenant.value = { ...selectedTenant.value, ...data }
  } else notify.info('该租客未登记身份证号')
}

const drawerVisible = ref(false)
const selectedTenant = ref(null)
let tenantDetailVersion = 0
const openTenantDrawer = async (row) => {
  const version = ++tenantDetailVersion
  selectedTenant.value = row
  drawerVisible.value = true
  try {
    const detail = await getTenant(row.id)
    if (version === tenantDetailVersion && selectedTenant.value?.id === row.id) selectedTenant.value = { ...row, ...detail }
  } catch {
    // 列表行已经可以展示基础档案，详情请求失败时保留它并交给请求层提示。
  }
}

const visible = ref(false)
const emptyForm = () => ({ id: null, name: '', gender: 1, phone: '', id_card_no: '', occupation: '', source: '', emergency_contact: '', remark: '' })
const form = reactive(emptyForm())
const openDialog = (row) => {
  if (saving.value) return
  Object.assign(form, row ? { id: row.id, name: row.name, gender: row.gender, phone: row.phone, id_card_no: '', occupation: row.occupation || '', source: row.source || '', emergency_contact: row.emergency_contact || '', remark: row.remark || '' } : emptyForm())
  visible.value = true
}
const save = async () => {
  if (saving.value) return
  if (!form.name || !form.phone) return notify.warning('请填写姓名和电话')
  saving.value = true
  try {
    const payload = { ...form }
    if (form.id && !payload.id_card_no) delete payload.id_card_no
    if (form.id) await updateTenant(form.id, payload)
    else await createTenant(payload)
    notify.success('已保存')
    visible.value = false
    await load()
  } finally {
    saving.value = false
  }
}

const toggleBlack = async (row) => {
  if (row.is_blacklist) {
    if (!await confirmAction(`确定解除 ${row.name} 的黑名单吗？`, { title: '解除黑名单', tone: 'info', confirmLabel: '解除' })) return
    await setBlacklist(row.id, { is_blacklist: false })
  } else {
    const reason = await promptAction('拉黑原因（可选）', { title: '加入黑名单', inputType: 'text' })
    if (reason === null) return
    await setBlacklist(row.id, { is_blacklist: true, remark: reason || undefined })
  }
  notify.success('已更新')
  drawerVisible.value = false
  await load()
}

const remove = async (row) => {
  if (!await confirmAction(`确定删除租客「${row.name}」吗？`, { title: '删除确认', tone: 'warning', confirmLabel: '删除' })) return
  await deleteTenant(row.id)
  notify.success('已删除')
  drawerVisible.value = false
  await load()
}
</script>

<style scoped>
.tenant-layout { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--sp-2); }
.tenant-list-panel { min-width: 0; }
.tenant-filters { display: flex; min-width: 0; align-items: center; gap: var(--sp-2); margin-bottom: var(--sp-2); }
.tenant-filters :deep(.filter-tabs) { min-width: 0; flex: 1 1 auto; margin-bottom: 0; }
.tenant-search-field { width: min(240px, 100%); min-width: 180px; flex: 1 1 240px; }
.tenant-search { width: 100%; }
.name-cell { display: flex; min-width: 0; align-items: center; gap: var(--sp-1); flex-wrap: wrap; }
.name-cell strong { min-width: 0; overflow-wrap: anywhere; }
.id-card-cell { display: inline-block; min-width: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.table-sub { display: block; margin-top: var(--sp-05); color: var(--text-muted); font-size: var(--fs-xs); }
.row-actions { display: inline-flex; min-width: 0; align-items: center; gap: var(--sp-05); flex-wrap: wrap; }
.tenant-footer { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); margin-top: var(--sp-2); flex-wrap: wrap; }
.tenant-drawer-head { display: flex; min-width: 0; align-items: center; gap: var(--sp-1); border-bottom: 1px solid var(--line-soft); padding-bottom: var(--sp-2); }
.tenant-drawer-head > div { display: flex; min-width: 0; align-items: center; gap: var(--sp-1); flex-wrap: wrap; }
.tenant-drawer-head h2 { min-width: 0; margin: 0; color: var(--text-title); font-size: var(--fs-section, var(--fs-md)); overflow-wrap: anywhere; }
.tenant-avatar { display: inline-flex; width: 48px; height: 48px; align-items: center; justify-content: center; border-radius: 50%; background: var(--primary-light); color: var(--primary); }
.drawer-section { margin-top: var(--sp-2); border: 1px solid var(--line-soft); border-radius: var(--radius-control, 8px); padding: var(--sp-15); }
.drawer-section .panel-header { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-1); margin-bottom: var(--sp-1); }
.drawer-section h3 { margin: 0; color: var(--text-title); font-size: var(--fs-md); text-wrap: balance; }
.detail-list { margin: 0; }
.detail-row { display: grid; grid-template-columns: 88px minmax(0, 1fr); gap: var(--sp-1); border-top: 1px solid var(--line-soft); padding: var(--sp-1) 0; }
.detail-row dt { color: var(--text-muted); font-size: var(--fs-sm); }
.detail-row dd { display: flex; min-width: 0; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: var(--sp-1); margin: 0; color: var(--text-body); font-size: var(--fs-sm); text-align: right; overflow-wrap: anywhere; }
.drawer-empty { display: grid; place-items: center; padding: var(--sp-5) 0; color: var(--text-muted); text-align: center; }
.drawer-empty p { margin: var(--sp-1) 0 0; }
.form-stack { display: grid; gap: var(--sp-2); }
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--sp-2); }

@media (max-width: 720px) {
  .tenant-filters { align-items: stretch; flex-direction: column; }
  .tenant-search-field { width: 100%; min-width: 0; }
  .tenant-filters :deep(.filter-tabs) { width: 100%; flex-basis: auto; }
  .form-grid { grid-template-columns: 1fr; }
}
</style>
