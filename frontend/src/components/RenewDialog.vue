<template>
  <el-dialog v-model="visible" title="续约" width="560px">
    <div v-if="lease">
      <el-alert type="info" :closable="false" class="mb-16"
        :title="`原合同 ${lease.lease_no} 于 ${lease.end_date} 到期，续约将从次日起生成新合同`" />
      <el-form label-width="90px">
        <el-form-item label="续至日期" required>
          <el-date-picker v-model="form.end_date" type="date" value-format="YYYY-MM-DD" style="width:200px" />
        </el-form-item>
        <el-form-item label="月租(元)">
          <el-input-number v-model="form.rent_price" :min="0" :precision="0" :step="50" style="width:200px" />
        </el-form-item>
        <el-form-item label="押金(元)">
          <el-input-number v-model="form.deposit" :min="0" :precision="0" :step="100" style="width:200px" />
        </el-form-item>
        <el-form-item label="付款周期">
          <el-select v-model="form.payment_cycle" style="width:200px">
            <el-option v-for="(label, key) in PAY_CYCLE" :key="key" :label="label" :value="key" />
          </el-select>
        </el-form-item>
        <el-form-item label="每月固定费用">
          <div class="fee-list">
            <div v-for="(fee, i) in form.fixed_fees" :key="i" class="fee-row">
              <el-input v-model="fee.name" placeholder="费用名称" style="width:150px" maxlength="20" />
              <el-input-number v-model="fee.amount" :min="0" :precision="2" :step="10" :controls="false" style="width:120px" />
              <el-button text type="danger" size="small" @click="form.fixed_fees.splice(i, 1)">删除</el-button>
            </div>
            <el-button text type="primary" size="small" @click="form.fixed_fees.push({ name: '', amount: null })">添加</el-button>
          </div>
        </el-form-item>
        <el-form-item label="备注"><el-input v-model="form.remark" /></el-form-item>
      </el-form>
    </div>
    <template #footer>
      <template v-if="lease">
        <el-button @click="visible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submit">确认续约</el-button>
      </template>
    </template>
  </el-dialog>
</template>

<script setup>
import { reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { renewLease } from '../api'
import { addMonths, PAY_CYCLE } from '../utils/format'

const props = defineProps({ lease: { type: Object, default: null } })
const emit = defineEmits(['success'])
const visible = defineModel({ type: Boolean, default: false })
const saving = ref(false)
const form = reactive({ end_date: '', rent_price: 0, deposit: 0, payment_cycle: 'monthly', fixed_fees: [], remark: '' })

watch(visible, (v) => {
  if (v && props.lease) {
    // 默认再续一年；不能用 toISOString（UTC），东八区会差一天
    form.end_date = addMonths(props.lease.end_date, 12)
    form.rent_price = props.lease.rent_price
    form.deposit = props.lease.deposit
    form.payment_cycle = props.lease.payment_cycle
    form.fixed_fees = (props.lease.fixed_fees || []).map((f) => ({ ...f }))
    form.remark = ''
  }
})

const submit = async () => {
  saving.value = true
  try {
    const fees = form.fixed_fees
      .filter((f) => f.name?.trim() && Number(f.amount) > 0)
      .map((f) => ({ name: f.name.trim(), amount: Number(f.amount) }))
    await renewLease(props.lease.id, { ...form, fixed_fees: fees })
    ElMessage.success('续约成功，新合同已生成')
    visible.value = false
    emit('success')
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.fee-list { display: flex; flex-direction: column; gap: 8px; align-items: flex-start; }
.fee-row { display: flex; align-items: center; gap: 8px; }
</style>
