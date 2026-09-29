<template>
  <div class="page-card">
    <el-tabs v-model="tab">
      <!-- 用户管理 -->
      <el-tab-pane label="用户管理" name="users">
        <div class="flex-between mb-16">
          <span class="text-13 text-muted">管理员拥有全部权限；房管员可记账收款，不可见用户/日志/作废等敏感操作</span>
          <el-button type="primary" @click="openUserDialog()"><el-icon><Plus /></el-icon>&nbsp;新增用户</el-button>
        </div>
        <el-table :data="users" stripe>
          <el-table-column prop="username" label="登录名" min-width="120" />
          <el-table-column prop="real_name" label="姓名" min-width="140" />
          <el-table-column label="角色" min-width="100">
            <template #default="{ row }">
              <el-tag :type="row.role === 'admin' ? 'warning' : 'info'" effect="light">{{ row.role === 'admin' ? '管理员' : '房管员' }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="phone" label="电话" min-width="150" />
          <el-table-column label="状态" min-width="150">
            <template #default="{ row }">
              <el-tag :type="row.status === 1 ? 'success' : 'danger'" effect="light">{{ row.status === 1 ? '启用' : '停用' }}</el-tag>
              <el-tag v-if="row.locked" type="warning" effect="light" class="inline-sub">已锁定</el-tag>
              <el-tag v-if="row.must_change_password" type="info" effect="light" class="inline-sub">待改密</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="最近登录" min-width="170">
            <template #default="{ row }"><span class="num text-12">{{ (row.last_login_at || '—').replace('T', ' ').slice(0, 16) }}</span></template>
          </el-table-column>
          <el-table-column label="操作" min-width="280" fixed="right">
            <template #default="{ row }">
              <el-button text type="primary" size="small" @click="openUserDialog(row)">编辑</el-button>
              <el-button text size="small" @click="resetPwd(row)">重置密码</el-button>
              <el-button text size="small" :type="row.status === 1 ? 'warning' : 'success'" @click="toggleUser(row)">{{ row.status === 1 ? '停用' : '启用' }}</el-button>
              <el-button v-if="row.locked" text type="warning" size="small" @click="unlock(row)">解除锁定</el-button>
              <el-button text type="danger" size="small" @click="removeUser(row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <!-- 业务参数 -->
      <el-tab-pane label="业务参数" name="config">
        <el-form label-width="140px" style="max-width:520px" v-loading="configLoading">
          <el-form-item label="系统名称"><el-input v-model="configForm.company_name" /></el-form-item>
          <el-form-item label="到期提前提醒(天)">
            <el-input-number v-model="configForm.reminder_days" :min="1" :max="365" />
            <div class="text-12 text-muted">合同剩余天数进入该窗口后标记为「即将到期」，并出现在工作台待办。</div>
          </el-form-item>
          <el-form-item label="逾期宽限(天)">
            <el-input-number v-model="configForm.overdue_grace_days" :min="0" :max="90" />
            <div class="text-12 text-muted">应缴日过后多少天才算逾期；填 0 表示当天未缴即逾期。</div>
          </el-form-item>
          <el-form-item>
            <el-button type="primary" :loading="configSaving" @click="saveConfig">保存参数</el-button>
          </el-form-item>
        </el-form>
      </el-tab-pane>

      <!-- 操作日志 -->
      <el-tab-pane label="操作日志" name="logs">
        <div class="flex gap-12 mb-16">
          <el-select v-model="logQuery.module" placeholder="全部模块" clearable style="width:140px" @change="reloadLogs">
            <el-option v-for="m in logModules" :key="m" :label="m" :value="m" />
          </el-select>
          <el-date-picker v-model="logDate" type="daterange" value-format="YYYY-MM-DD" start-placeholder="开始" end-placeholder="结束" style="width:250px" @change="onLogDateChange" />
        </div>
        <el-empty v-if="logError" description="日志加载失败，请检查网络后重试">
          <el-button type="primary" @click="loadLogs">重新加载</el-button>
        </el-empty>
        <el-table v-else :data="logs" stripe size="small" v-loading="logLoading">
          <el-table-column label="时间" min-width="180">
            <template #default="{ row }"><span class="num">{{ row.created_at.replace('T', ' ').slice(0, 19) }}</span></template>
          </el-table-column>
          <el-table-column prop="user_name" label="操作人" min-width="110" />
          <el-table-column prop="module" label="模块" min-width="100">
            <template #default="{ row }"><el-tag size="small" effect="plain">{{ row.module }}</el-tag></template>
          </el-table-column>
          <el-table-column prop="action" label="动作" min-width="120" />
          <el-table-column label="详情" min-width="260" class-name="wrap">
            <template #default="{ row }">
              <span class="text-12 num" style="word-break:break-all">{{ JSON.stringify(row.detail) }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="ip" label="IP" min-width="130" />
        </el-table>
        <div class="flex-between mt-16">
          <span class="text-12 text-muted">共 {{ logTotal }} 条</span>
          <el-pagination v-model:current-page="logQuery.page" :page-size="logQuery.page_size" :total="logTotal" layout="prev, pager, next" @current-change="loadLogs" />
        </div>
      </el-tab-pane>

      <el-tab-pane label="数据导入" name="imports" v-if="userStore.isAdmin">
        <el-alert type="info" :closable="false" show-icon class="mb-16"
          title="先下载模板填写，按 房源 → 租客 → 合同 顺序导入；预览确认无误后再正式导入，失败行会给出原因" />
        <el-button class="mb-16" @click="downloadTemplate"><el-icon><Download /></el-icon>&nbsp;下载导入模板</el-button>

        <el-row :gutter="14">
          <el-col v-for="cfg in importKinds" :key="cfg.kind" :xs="24" :md="8" style="margin-bottom:14px">
            <div class="page-card">
              <div class="fw-600 mb-8">{{ cfg.title }}</div>
              <div class="text-12 text-muted mb-12">{{ cfg.desc }}</div>
              <input :ref="el => (fileInputs[cfg.kind] = el)" type="file" accept=".xlsx" style="display:none" @change="e => onFilePicked(cfg.kind, e)" />
              <div class="flex gap-8">
                <el-button size="small" @click="fileInputs[cfg.kind].click()">选择文件</el-button>
                <el-button size="small" type="primary" :disabled="!picked[cfg.kind]" :loading="busy[cfg.kind]" @click="doPreview(cfg.kind)">
                  预览校验
                </el-button>
              </div>
              <div v-if="picked[cfg.kind]" class="text-12 mt-8 num">{{ picked[cfg.kind].name }}</div>

              <!-- 预览/结果报告 -->
              <div v-if="reports[cfg.kind]" class="mt-12">
                <div class="mb-8">
                  <el-tag :type="reports[cfg.kind].summary.failed ? 'warning' : 'success'" size="small">
                    {{ reports[cfg.kind].label }}：成功 {{ reports[cfg.kind].summary.imported }} / 失败 {{ reports[cfg.kind].summary.failed }} / 共 {{ reports[cfg.kind].summary.total }}
                  </el-tag>
                </div>
                <el-table v-if="failedRows(cfg.kind).length" :data="failedRows(cfg.kind)" size="small" max-height="260">
                  <el-table-column prop="row" label="行号" width="60" />
                  <el-table-column prop="name" label="内容" min-width="90" />
                  <el-table-column label="原因" min-width="180">
                    <template #default="{ row }">
                      <div v-for="(e, i) in row.errors" :key="i" class="text-12" style="color:var(--danger)">
                        {{ e.field }}：{{ e.message }}
                      </div>
                    </template>
                  </el-table-column>
                </el-table>
                <el-button
                  v-if="reports[cfg.kind].label === '预览校验' && reports[cfg.kind].summary.imported > 0"
                  type="primary" size="small" class="mt-8" :loading="busy[cfg.kind]"
                  @click="doCommit(cfg.kind)"
                >
                  确认导入 {{ reports[cfg.kind].summary.imported }} 行
                </el-button>
              </div>
            </div>
          </el-col>
        </el-row>
      </el-tab-pane>
    </el-tabs>

    <!-- 用户弹窗 -->
    <el-dialog v-model="userVisible" :title="userForm.id ? '编辑用户' : '新增用户'" width="560px">
      <el-form :model="userForm" label-width="90px">
        <el-form-item label="登录名" required><el-input v-model="userForm.username" :disabled="!!userForm.id" /></el-form-item>
        <el-form-item label="姓名" required><el-input v-model="userForm.real_name" /></el-form-item>
        <el-form-item v-if="!userForm.id" label="初始密码" required>
          <el-input v-model="userForm.password" show-password placeholder="至少8位，用户首次登录会被要求改掉" />
        </el-form-item>
        <el-form-item label="电话"><el-input v-model="userForm.phone" /></el-form-item>
        <el-form-item label="角色">
          <el-select v-model="userForm.role" style="width:100%">
            <el-option label="管理员" value="admin" />
            <el-option label="房管员" value="staff" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="userVisible = false">取消</el-button>
        <el-button type="primary" @click="saveUser">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { listUsers, createUser, updateUser, resetUserPassword, unlockUser, deleteUser, listLogs, listLogModules, getConfig, updateConfig, downloadImportTemplate, importPreview, importCommit } from '../api'
import { useListPage } from '../composables/useListPage'
import { useMetaStore } from '../stores/meta'
import { useUserStore } from '../stores/user'

const meta = useMetaStore()
const userStore = useUserStore()
const tab = ref('users')

// ---------------- 数据导入（仅管理员） ----------------
const importKinds = [
  { kind: 'rooms', title: '① 导入房源', desc: '按院落名称匹配，找不到会报错；院内房间号查重' },
  { kind: 'tenants', title: '② 导入租客', desc: '证件号做格式与查重校验，系统内加密存储' },
  { kind: 'leases', title: '③ 导入合同', desc: '需先导入房源与租客；生成押金账单并同步房态' },
]
const fileInputs = reactive({})
const picked = reactive({})
const busy = reactive({})
const reports = reactive({})

const failedRows = (kind) => (reports[kind]?.rows || []).filter((r) => r.status === 'failed')

const downloadTemplate = async () => {
  const blob = await downloadImportTemplate()
  const url = URL.createObjectURL(new Blob([blob], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }))
  const a = document.createElement('a')
  a.href = url
  a.download = '导入模板.xlsx'
  a.click()
  URL.revokeObjectURL(url)
}

const onFilePicked = (kind, e) => {
  const file = e.target.files?.[0]
  picked[kind] = file || null
  reports[kind] = null
  e.target.value = ''
}

const runImport = async (kind, mode) => {
  busy[kind] = true
  try {
    const data = mode === 'preview' ? await importPreview(kind, picked[kind]) : await importCommit(kind, picked[kind])
    reports[kind] = {
      ...data,
      label: mode === 'preview' ? '预览校验' : '导入完成',
    }
    if (mode === 'commit') {
      ElMessage.success(`导入完成：成功 ${data.summary.imported} 行，失败 ${data.summary.failed} 行`)
      picked[kind] = null
    }
  } finally {
    busy[kind] = false
  }
}
const doPreview = (kind) => runImport(kind, 'preview')
const doCommit = (kind) => runImport(kind, 'commit')
const users = ref([])
const userVisible = ref(false)
const userForm = reactive({ id: null, username: '', real_name: '', password: '', phone: '', role: 'staff' })

const configForm = reactive({ company_name: '', reminder_days: 30, overdue_grace_days: 0 })
const configLoading = ref(false)
const configSaving = ref(false)

// 日志页与其它列表页共用同一套形态，不再自己维护一份 logs/logTotal/logLoading/logQuery
const {
  items: logs,
  total: logTotal,
  loading: logLoading,
  error: logError,
  query: logQuery,
  load: loadLogs,
  reload: reloadLogs,
} = useListPage(listLogs, { immediate: false, module: '', start_date: '', end_date: '' })
const logModules = ref([])
const logDate = ref(null)

const loadUsers = async () => { users.value = await listUsers() }

const openUserDialog = (row) => {
  Object.assign(userForm, row ? { id: row.id, username: row.username, real_name: row.real_name, password: '', phone: row.phone, role: row.role } : { id: null, username: '', real_name: '', password: '', phone: '', role: 'staff' })
  userVisible.value = true
}
const saveUser = async () => {
  if (!userForm.username || !userForm.real_name) return ElMessage.warning('请填写登录名和姓名')
  if (!userForm.id && userForm.password.length < 8) return ElMessage.warning('初始密码至少 8 位')
  if (userForm.id) {
    await updateUser(userForm.id, { real_name: userForm.real_name, phone: userForm.phone, role: userForm.role })
  } else {
    await createUser({ ...userForm })
  }
  ElMessage.success('已保存')
  userVisible.value = false
  loadUsers()
}
const resetPwd = (row) => {
  ElMessageBox.prompt(`为「${row.real_name}」设置新密码（至少8位）`, '重置密码', { inputType: 'password' })
    .then(async ({ value }) => {
      if (!value || value.length < 8) return ElMessage.warning('密码至少 8 位')
      await resetUserPassword(row.id, { new_password: value })
      ElMessage.success('已重置，该用户下次登录需自行修改密码')
      loadUsers()
    }).catch(() => {})
}
const toggleUser = async (row) => {
  await updateUser(row.id, { status: row.status === 1 ? 0 : 1 })
  ElMessage.success('已更新')
  loadUsers()
}
const unlock = async (row) => {
  await unlockUser(row.id)
  ElMessage.success('已解除登录锁定')
  loadUsers()
}

const removeUser = (row) => {
  ElMessageBox.confirm(`确定删除用户「${row.real_name}」吗？`, '删除确认', { type: 'warning' })
    .then(async () => {
      await deleteUser(row.id)
      ElMessage.success('已删除')
      loadUsers()
    }).catch(() => {})
}

const loadConfig = async () => {
  configLoading.value = true
  try {
    const cfg = await getConfig()
    configForm.company_name = cfg.company_name?.value || ''
    configForm.reminder_days = Number(cfg.reminder_days?.value || 30)
    configForm.overdue_grace_days = Number(cfg.overdue_grace_days?.value || 0)
  } finally { configLoading.value = false }
}
const saveConfig = async () => {
  configSaving.value = true
  try {
    await updateConfig({
      items: {
        company_name: configForm.company_name,
        reminder_days: String(configForm.reminder_days),
        overdue_grace_days: String(configForm.overdue_grace_days),
      },
    })
    // 同步到 meta store，侧栏标题等处立刻更新，不必刷新页面
    meta.setConfig(await getConfig())
    ElMessage.success('已保存')
  } finally { configSaving.value = false }
}

// 日期区间是个数组控件，拆进查询条件后再查
const onLogDateChange = () => {
  logQuery.start_date = logDate.value?.[0] || ''
  logQuery.end_date = logDate.value?.[1] || ''
  reloadLogs()
}

onMounted(async () => {
  loadUsers()
  loadConfig()
  loadLogs()
  try { logModules.value = await listLogModules() } catch { logModules.value = [] }
})
</script>

<style scoped>
/* 表格单元格一律单行显示,放不下时表格横向滚动,不再折行;详情(JSON)列例外 */
:deep(.el-table .cell) { white-space: nowrap; }
:deep(.el-table .wrap .cell) { white-space: normal; word-break: break-all; }
</style>

<style scoped>
.mb-8 { margin-bottom: 8px; }
</style>
