<template>
  <el-dialog v-model="visible" title="退租结算" width="680px" :close-on-click-modal="false">
    <!-- 结算表单 -->
    <div v-if="lease && !result">
      <el-alert type="warning" :closable="false" show-icon class="mb-16"
        title="退租将按日折算当期租金、结算水电，并释放房间，请谨慎操作" />
      <el-form label-width="110px">
        <el-form-item label="租客 / 房间">
          <span class="fw-600">{{ lease.tenant_name }}</span>
          <span class="text-muted" style="margin-left:10px">{{ lease.courtyard_name }} · {{ lease.room_no }}</span>
        </el-form-item>
        <el-form-item label="押金 / 欠款">
          <span class="num fw-600">押金 {{ money(lease.deposit) }}</span>
          <span class="num" style="margin-left:16px" :class="lease.unpaid_amount > 0 ? 'text-danger-num' : ''">欠款 {{ money(lease.unpaid_amount || 0) }}</span>
        </el-form-item>
        <el-form-item label="退租日期" required>
          <el-date-picker v-model="form.checkout_date" type="date" value-format="YYYY-MM-DD" :clearable="false" style="width:200px" />
        </el-form-item>
        <el-form-item label="退租抄表">
          <div class="flex gap-12">
            <el-input-number v-model="form.water_reading" :min="0" :precision="1" placeholder="水表读数" :controls="false" style="width:140px" />
            <el-input-number v-model="form.electric_reading" :min="0" :precision="1" placeholder="电表读数" :controls="false" style="width:140px" />
          </div>
        </el-form-item>
        <el-form-item label="赔偿扣款(元)">
          <el-input-number v-model="form.compensation" :min="0" :precision="2" :step="50" style="width:200px" />
        </el-form-item>
        <el-form-item label="备注"><el-input v-model="form.remark" placeholder="如：墙面损坏扣款说明" /></el-form-item>
      </el-form>
    </div>

    <!-- 结算结果 -->
    <div v-else-if="result">
      <el-result icon="success" title="退租结算完成" :sub-title="`合同 ${result.lease_no} 已终止，房间已释放`">
        <template #extra>
          <div class="settle-card">
            <div class="settle-row"><span>押金</span><b class="num">{{ money(result.deposit) }}</b></div>
            <div class="settle-row">
              <span>{{ result.unpaid_total >= 0 ? '欠缴账单合计' : '多缴合计' }}</span>
              <b class="num" :style="result.unpaid_total < 0 ? 'color:var(--ok)' : ''">
                {{ result.unpaid_total >= 0 ? '- ' + money(result.unpaid_total) : money(Math.abs(result.unpaid_total)) }}
              </b>
            </div>
            <div class="settle-row"><span>赔偿扣款</span><b class="num">- {{ money(result.compensation) }}</b></div>
            <div class="settle-divider"></div>
            <div class="settle-row total">
              <span>{{ result.refund >= 0 ? '应退租客' : '租客需补缴' }}</span>
              <b class="num" :style="{ color: result.refund >= 0 ? SEMANTIC.success : SEMANTIC.danger }">{{ money(Math.abs(result.refund)) }}</b>
            </div>
            <div class="text-12 text-muted mt-8">
              当期租金按日折算：{{ result.occupied_days }} 天 = {{ money(result.prorated_rent) }}
              <template v-if="result.bills_created?.length">，已生成账单 {{ result.bills_created.length }} 笔</template>
            </div>
            <div v-if="result.overpaid > 0" class="text-12 mt-8" style="color:var(--success)">
              多缴 ¥{{ Math.abs(result.overpaid).toFixed(2) }}，已并入押金退还
            </div>
            <div v-if="result.note" class="text-12 mt-8" style="color:var(--warning)">
              {{ result.note }}
            </div>
          </div>
          <el-button type="primary" @click="visible = false">完成</el-button>
        </template>
      </el-result>
    </div>

    <template #footer>
      <template v-if="lease && !result">
        <el-button @click="visible = false">取消</el-button>
        <el-button type="danger" :loading="saving" @click="submit">确认退租结算</el-button>
      </template>
    </template>
  </el-dialog>
</template>

<script setup>
import { reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { checkoutLease } from '../api'
import { money, todayStr, SEMANTIC } from '../utils/format'

const props = defineProps({ lease: { type: Object, default: null } })
const emit = defineEmits(['success'])
const visible = defineModel({ type: Boolean, default: false })
const saving = ref(false)
const result = ref(null)
const form = reactive({ checkout_date: todayStr(), compensation: 0, water_reading: null, electric_reading: null, remark: '' })

watch(visible, (v) => {
  if (v) {
    result.value = null
    form.checkout_date = todayStr()
    form.compensation = 0
    form.water_reading = form.electric_reading = null
    form.remark = ''
  }
})

const submit = async () => {
  saving.value = true
  try {
    result.value = await checkoutLease(props.lease.id, { ...form })
    ElMessage.success('退租结算完成')
    emit('success')
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.text-danger-num { color: var(--danger); font-weight: 600; }
.settle-card {
  width: 380px;
  background: var(--bg);
  border-radius: 12px;
  padding: 18px 22px;
  text-align: left;
  margin-bottom: 16px;
}
.settle-row { display: flex; justify-content: space-between; padding: 6px 0; font-size:var(--fs-sm); }
.settle-row.total { font-size:var(--fs-md); font-weight: 700; }
.settle-divider { border-top: 1px dashed var(--border); margin: 8px 0; }
</style>
