<template>
  <DialogPanel
    v-model="visible"
    title="续约"
    :description="lease ? `原合同 ${lease.lease_no} 于 ${lease.end_date} 到期，续约将从次日起生成新合同` : ''"
    width="560px"
    :busy="saving"
  >
    <template v-if="lease">
      <div class="renew-note">
        <span class="note-icon" aria-hidden="true">i</span>
        <span>原合同结束后，续约合同从次日起接续，房屋押金与电费押金都沿用原合同实收口径。</span>
      </div>
      <div class="renew-form">
        <UFormField label="续至日期" name="end_date" required>
          <UInput v-model="form.end_date" type="date" :min="nextStartDate" />
        </UFormField>
        <UFormField label="月租（元）" name="rent_price">
          <UInputNumber v-model="form.rent_price" :min="1" :max="limits.moneyMax" :step="50" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" />
        </UFormField>
        <UFormField label="房屋押金（元）" name="deposit" hint="续约不会改变原合同的实收押金">
          <UInputNumber v-model="form.deposit" :min="0" :max="limits.moneyMax" :step="100" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" />
        </UFormField>
        <UFormField label="电费押金（元）" name="electric_deposit" :hint="lease.electric_deposit === null || lease.electric_deposit === undefined ? '原合同未设定电费押金（待管理员补开）；留空即沿用' : '默认沿用原合同；上调会就差额开电费押金单，下调不自动退，留空即沿用'">
          <UInputNumber v-model="form.electric_deposit" aria-label="电费押金（元）" :min="0" :max="limits.moneyMax" :step="50" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" />
        </UFormField>
        <UFormField label="入住人数" hint="默认沿用原合同；大人留空即沿用，小孩留空按 0">
          <div class="headcount-fields">
            <UFormField label="大人" name="adults"><UInputNumber v-model="form.adults" aria-label="大人数" :min="ADULTS_MIN" :max="ADULTS_MAX" :step="1" /></UFormField>
            <UFormField label="小孩" name="children"><UInputNumber v-model="form.children" aria-label="小孩数" :min="CHILDREN_MIN" :max="CHILDREN_MAX" :step="1" /></UFormField>
          </div>
        </UFormField>
        <UFormField label="付款周期" name="payment_cycle" hint="平房只支持月付，续约合同固定为月付">
          <div class="fixed-value" data-test="payment-cycle">{{ PAY_CYCLE.monthly }}</div>
        </UFormField>
        <UFormField label="备注" name="remark">
          <UTextarea v-model="form.remark" :rows="3" placeholder="可选" />
        </UFormField>
      </div>
    </template>

    <template #footer>
      <UButton color="neutral" variant="outline" :disabled="saving" @click="visible = false">取消</UButton>
      <UButton color="primary" :loading="saving" :disabled="!lease" @click="submit">确认续约</UButton>
    </template>
  </DialogPanel>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { renewLease } from '../api'
import { notify } from '../services/feedback'
import { addDays, addMonths, PAY_CYCLE } from '../utils/format'
import { useMetaStore } from '../stores/meta'
import { ADULTS_MAX, ADULTS_MIN, CHILDREN_MAX, CHILDREN_MIN, childrenOrZero, headcountError } from '../utils/headcount'
import DialogPanel from './ui/DialogPanel.vue'

const props = defineProps({ lease: { type: Object, default: null } })
const emit = defineEmits(['success'])
const visible = defineModel({ type: Boolean, default: false })
const saving = ref(false)
const form = reactive({ end_date: '', rent_price: 0, deposit: 0, electric_deposit: null, adults: null, children: null, remark: '' })

const meta = useMetaStore()
const limits = computed(() => meta.limits || {})
const nextStartDate = computed(() => (props.lease?.end_date ? addDays(props.lease.end_date, 1) : ''))

const beforeEndDate = (date) => {
  if (!date || !props.lease?.end_date) return false
  const picked = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
  return picked <= String(props.lease.end_date).slice(0, 10)
}

watch(visible, (open) => {
  if (!open || !props.lease) return
  form.end_date = addMonths(props.lease.end_date, 12)
  form.rent_price = props.lease.rent_price
  form.deposit = props.lease.deposit
  form.electric_deposit = props.lease.electric_deposit ?? null
  form.adults = props.lease.adults ?? null
  form.children = props.lease.children ?? 0
  form.remark = ''
})

const isBlank = (value) => value === null || value === undefined || value === '' || !Number.isFinite(Number(value))

const submit = async () => {
  if (saving.value || !props.lease?.id) return
  // 清空的月租/押金会被 JSON 丢掉，后端就悄悄沿用原合同的值；要改就必须明确填写
  if (isBlank(form.rent_price) || Number(form.rent_price) <= 0) return notify.warning('请填写月租，金额需大于 0')
  if (isBlank(form.deposit) || Number(form.deposit) < 0) return notify.warning('请填写押金；不收押金请明确填 0')
  const moneyMax = Number(limits.value.moneyMax)
  if (!isBlank(form.electric_deposit) && (Number(form.electric_deposit) < 0 || Number(form.electric_deposit) > moneyMax)) {
    return notify.warning(`电费押金需在 0 到 ${moneyMax} 元之间`)
  }
  // 大人留空 = 沿用原合同；填了就和小孩一起校验
  const headcountChanged = !isBlank(form.adults)
  if (headcountChanged) {
    const headcount = headcountError(form.adults, form.children, '入住')
    if (headcount) return notify.warning(headcount)
  }
  const { electric_deposit: electricDeposit, adults, children, ...rest } = form
  // D1：续约固定为月付；D8：不再提交固定费用
  const payload = { ...rest, rent_price: Number(form.rent_price), deposit: Number(form.deposit), payment_cycle: 'monthly' }
  // 两项都是可选：留空或与原合同相同则不传，由后端沿用原合同
  // 原合同电费押金为 null（老合同未设定）时，填了就传，包括明确填 0
  const originalElectric = props.lease.electric_deposit
  const electricUnset = originalElectric === null || originalElectric === undefined
  if (!isBlank(electricDeposit) && (electricUnset || Number(electricDeposit) !== Number(originalElectric))) payload.electric_deposit = Number(electricDeposit)
  if (headcountChanged) {
    if (Number(adults) !== Number(props.lease.adults)) payload.adults = Number(adults)
    if (childrenOrZero(children) !== childrenOrZero(props.lease.children)) payload.children = childrenOrZero(children)
  }
  saving.value = true
  try {
    await renewLease(props.lease.id, payload)
    notify.success('续约成功，新合同已生成')
    visible.value = false
    emit('success')
  } catch {
    // 请求层负责展示服务端错误，保留表单以便直接修改后重试。
  } finally {
    saving.value = false
  }
}

defineExpose({ visible, saving, form, beforeEndDate, submit })
</script>

<style scoped>
.renew-note { display: flex; align-items: flex-start; gap: var(--sp-1); margin-bottom: var(--sp-2); padding: var(--sp-15); border: 1px solid var(--info-border); border-radius: 8px; background: var(--info-soft); color: var(--info); font-size: var(--fs-sm); line-height: 1.6; }
.note-icon { display: grid; place-items: center; flex: 0 0 var(--sp-2); width: var(--sp-2); height: var(--sp-2); border: 1px solid currentColor; border-radius: 50%; font-size: var(--fs-xs); font-weight: 700; }
.renew-form { display: flex; flex-direction: column; gap: var(--sp-15); }
.headcount-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(10rem, 100%), 1fr)); gap: var(--sp-1); width: 100%; }
.headcount-field { display: flex; align-items: center; gap: var(--sp-1); min-width: 0; }
.headcount-field > span { flex-shrink: 0; color: var(--text-secondary); font-size: var(--fs-sm); }
.fixed-value { display: flex; align-items: center; width: 100%; min-height: var(--control-height); padding: 0 var(--sp-15); border: 1px solid var(--line); border-radius: var(--radius-control); background: var(--fill); color: var(--text-body); }
</style>
