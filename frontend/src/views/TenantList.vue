<template>
  <div class="page-card">
    <div class="page-header">
      <div>
        <div class="title">租客管理</div>
        <div class="sub">共 {{ total }} 位租客</div>
      </div>
      <div class="flex gap-12">
        <el-input v-model="query.keyword" placeholder="姓名 / 电话" clearable style="width: 220px" @keyup.enter="reload" @clear="reload">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-select v-model="query.in_rent" style="width: 130px" @change="reload">
          <el-option label="全部租客" value="" />
          <el-option label="在住租客" :value="1" />
        </el-select>
        <el-button type="primary" @click="openDialog()"><el-icon><Plus /></el-icon>&nbsp;新增租客</el-button>
      </div>
    </div>

    <LoadFailed :error="error" description="租客列表加载失败，请检查网络后重试" @retry="load" />

    <el-table v-if="!error" :data="items" v-loading="loading" stripe
      :empty-text="query.keyword || query.in_rent ? '没有符合条件的租客' : '暂无租客'">
      <el-table-column label="姓名" width="100">
        <template #default="{ row }">
          <span class="fw-600">{{ row.name }}</span>
          <el-tag v-if="row.is_blacklist" type="danger" size="small" effect="dark" class="inline-sub">黑名单</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="性别" width="60">
        <template #default="{ row }">{{ row.gender === 2 ? '女' : '男' }}</template>
      </el-table-column>
      <el-table-column prop="phone" label="电话" min-width="125" />
      <el-table-column label="身份证号" min-width="215">
        <template #default="{ row }">
          <span class="num">{{ revealed[row.id] || row.id_card_masked || '—' }}</span>
          <el-button
            v-if="isAdmin && row.has_id_card && !revealed[row.id]"
            text
            type="primary"
            size="small"
            @click="reveal(row)"
          >
            查看
          </el-button>
        </template>
      </el-table-column>
      <el-table-column prop="occupation" label="职业" min-width="100">
        <template #default="{ row }">{{ row.occupation || '—' }}</template>
      </el-table-column>
      <el-table-column prop="source" label="来源" min-width="100">
        <template #default="{ row }">{{ row.source || '—' }}</template>
      </el-table-column>
      <el-table-column label="当前租约" min-width="190">
        <template #default="{ row }">
          <template v-if="row.current_lease">
            <span class="fw-600">{{ row.current_lease.room_no }}</span>
            <span class="text-12 text-muted">（{{ row.current_lease.courtyard_name }} · {{ row.current_lease.end_date }} 到期）</span>
          </template>
          <span v-else class="text-muted">—</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="210" fixed="right">
        <template #default="{ row }">
          <el-button text type="primary" size="small" @click="openDialog(row)">编辑</el-button>
          <el-button text size="small" :type="row.is_blacklist ? 'success' : 'warning'" @click="toggleBlack(row)">
            {{ row.is_blacklist ? '解除黑名单' : '拉黑' }}
          </el-button>
          <el-button v-if="isAdmin" text type="danger" size="small" @click="remove(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <div class="flex-between mt-16">
      <span class="text-12 text-muted">共 {{ total }} 条</span>
      <el-pagination v-model:current-page="query.page" :page-size="query.page_size" :total="total" layout="prev, pager, next" @current-change="load" />
    </div>

    <!-- 弹窗 -->
    <el-dialog v-model="visible" :title="form.id ? '编辑租客' : '新增租客'" width="760px">
      <el-form :model="form" label-width="90px">
        <el-row>
          <el-col :span="12"><el-form-item label="姓名" required><el-input v-model="form.name" /></el-form-item></el-col>
          <el-col :span="12">
            <el-form-item label="性别">
              <el-radio-group v-model="form.gender">
                <el-radio :value="1">男</el-radio>
                <el-radio :value="2">女</el-radio>
              </el-radio-group>
            </el-form-item>
          </el-col>
        </el-row>
        <el-row>
          <el-col :span="12"><el-form-item label="电话" required><el-input v-model="form.phone" /></el-form-item></el-col>
          <el-col :span="12"><el-form-item label="身份证号"><el-input v-model="form.id_card_no" :placeholder="form.id ? '不修改请留空' : ''" /></el-form-item></el-col>
        </el-row>
        <el-row>
          <el-col :span="12"><el-form-item label="职业"><el-input v-model="form.occupation" /></el-form-item></el-col>
          <el-col :span="12"><el-form-item label="来源"><el-input v-model="form.source" placeholder="如：58同城 / 老客介绍" /></el-form-item></el-col>
        </el-row>
        <el-form-item label="紧急联系"><el-input v-model="form.emergency_contact" placeholder="姓名 + 电话" /></el-form-item>
        <el-form-item label="备注"><el-input v-model="form.remark" type="textarea" :rows="2" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="visible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { listTenants, getTenant, createTenant, updateTenant, deleteTenant, setBlacklist } from '../api'
import { useListPage } from '../composables/useListPage'
import LoadFailed from '../components/LoadFailed.vue'
import { useUserStore } from '../stores/user'

const userStore = useUserStore()
const isAdmin = computed(() => userStore.isAdmin)

const saving = ref(false)
const { items, total, loading, error, query, load, reload } = useListPage(listTenants, { keyword: '', in_rent: '' })

// 证件号默认脱敏，管理员点开才拉原文（后端会记一条操作日志）
const revealed = reactive({})
// 换页/换筛选后清掉已展开的原文，避免跨页残留
watch(items, () => Object.keys(revealed).forEach((k) => delete revealed[k]))
const reveal = async (row) => {
  const data = await getTenant(row.id, true)
  if (data.id_card_no) revealed[row.id] = data.id_card_no
  else ElMessage.info('该租客未登记身份证号')
}

const visible = ref(false)
const emptyForm = () => ({ id: null, name: '', gender: 1, phone: '', id_card_no: '', occupation: '', source: '', emergency_contact: '', remark: '' })
const form = reactive(emptyForm())

const openDialog = (row) => {
  Object.assign(form, row ? {
    id: row.id, name: row.name, gender: row.gender, phone: row.phone, id_card_no: '',
    occupation: row.occupation, source: row.source, emergency_contact: row.emergency_contact, remark: row.remark,
  } : emptyForm())
  visible.value = true
}

const save = async () => {
  if (!form.name || !form.phone) return ElMessage.warning('请填写姓名和电话')
  saving.value = true
  try {
    const payload = { ...form }
    if (form.id && !payload.id_card_no) delete payload.id_card_no
    if (form.id) await updateTenant(form.id, payload)
    else await createTenant(payload)
    ElMessage.success('已保存')
    visible.value = false
    load()
  } finally { saving.value = false }
}

const toggleBlack = (row) => {
  const toBlack = !row.is_blacklist
  ElMessageBox.prompt(toBlack ? '拉黑原因（可选）' : '确认解除黑名单？', toBlack ? '加入黑名单' : '解除黑名单', { type: toBlack ? 'warning' : 'info' })
    .then(async ({ value }) => {
      await setBlacklist(row.id, { is_blacklist: toBlack, remark: value || undefined })
      ElMessage.success('已更新')
      load()
    }).catch(() => {})
}

const remove = (row) => {
  ElMessageBox.confirm(`确定删除租客「${row.name}」吗？`, '删除确认', { type: 'warning' }).then(async () => {
    await deleteTenant(row.id)
    ElMessage.success('已删除')
    load()
  }).catch(() => {})
}

</script>
