<template>
  <DialogPanel
    v-model="visible"
    title="续约"
    :description="lease ? `原合同 ${lease.lease_no} 到 ${lease.end_date} 为止，续约的新合同从 ${nextStartDate} 起` : ''"
    width="560px"
    :busy="saving"
    :dirty="dirty"
  >
    <template v-if="lease">
      <div class="renew-note">
        <span class="note-icon" aria-hidden="true">i</span>
        <span>押金不用重收：原合同收到的房屋押金、电费押金直接转到新合同。押金调高只收差额，调低不自动退，退租时按实际收到的结算。</span>
      </div>
      <div ref="formRoot" class="renew-form">
        <div class="term-fields">
          <UFormField label="续多久" name="term_months">
            <USelect :model-value="form.term_months" :items="TERM_OPTIONS" value-key="value" aria-label="续多久" class="w-full" @update:model-value="applyTerm" />
          </UFormField>
          <UFormField label="续到哪天" name="end_date" data-field="end_date" required :error="fieldError('end_date')">
            <UInput v-model="form.end_date" type="date" :min="nextStartDate ? addDays(nextStartDate, 1) : undefined" class="w-full" @update:model-value="onEndDateChange" />
          </UFormField>
        </div>
        <UFormField label="月租（元）" name="rent_price" data-field="rent_price" required :error="fieldError('rent_price')">
          <UInputNumber v-model="form.rent_price" :min="0" :max="limits.moneyMax" :step="50" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" />
        </UFormField>
        <UFormField label="房屋押金（元）" name="deposit" data-field="deposit" required :error="fieldError('deposit')" hint="默认和原合同一样">
          <UInputNumber v-model="form.deposit" :min="0" :max="limits.moneyMax" :step="100" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" />
        </UFormField>
        <UFormField label="电费押金（元）" name="electric_deposit" data-field="electric_deposit" :error="fieldError('electric_deposit')" :hint="lease.electric_deposit === null || lease.electric_deposit === undefined ? '原合同还没定电费押金，留空就先不定' : '默认和原合同一样，留空也是沿用'">
          <UInputNumber v-model="form.electric_deposit" aria-label="电费押金（元）" :min="0" :max="limits.moneyMax" :step="50" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" />
        </UFormField>
        <UFormField label="入住人数" hint="默认和原合同一样">
          <div class="headcount-fields">
            <UFormField label="大人" name="adults" data-field="adults" :error="fieldError('adults')"><UInputNumber v-model="form.adults" aria-label="大人数" :min="hc.adultsMin" :max="hc.adultsMax" :step="1" /></UFormField>
            <UFormField label="小孩" name="children" data-field="children" :error="fieldError('children')"><UInputNumber v-model="form.children" aria-label="小孩数" :min="hc.childrenMin" :max="hc.childrenMax" :step="1" /></UFormField>
          </div>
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
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { renewLease } from '../api'
import { notify } from '../services/feedback'
import { addDays } from '../utils/format'
import { TERM_OPTIONS, computeEndDate } from '../utils/leaseTerm'
import { useFormSnapshot } from '../utils/formSnapshot'
import { useMetaStore } from '../stores/meta'
import { headcountLimits, childrenOrZero, headcountError } from '../utils/headcount'
import DialogPanel from './ui/DialogPanel.vue'

// 入住人数上下限取自后端（GET /config 的 `_limits`，所有者 domain/limits.py）
const hc = computed(headcountLimits)

const props = defineProps({ lease: { type: Object, default: null } })
const emit = defineEmits(['success'])
const visible = defineModel({ type: Boolean, default: false })
const saving = ref(false)
const form = reactive({ term_months: 12, end_date: '', rent_price: 0, deposit: 0, electric_deposit: null, adults: null, children: null, remark: '' })
const { take: snapshot, dirty } = useFormSnapshot(form)
const problem = ref(null)
const formRoot = ref(null)
const fieldError = (field) => (problem.value?.field === field ? problem.value.message : undefined)

const meta = useMetaStore()
const limits = computed(() => meta.limits || {})
const nextStartDate = computed(() => (props.lease?.end_date ? addDays(props.lease.end_date, 1) : ''))

// 续多久 → 续到哪天：和签约同一个算法（utils/leaseTerm），不让人自己心算「续 6 个月是几号」
const applyTerm = (months) => {
  form.term_months = months
  const end = computeEndDate(nextStartDate.value, months)
  if (end) form.end_date = end
}
const onEndDateChange = (value) => {
  if (value !== computeEndDate(nextStartDate.value, form.term_months)) form.term_months = 0
}

watch(visible, (open) => {
  if (!open || !props.lease) return
  problem.value = null
  form.term_months = 12
  form.end_date = computeEndDate(nextStartDate.value, 12)
  form.rent_price = props.lease.rent_price
  form.deposit = props.lease.deposit
  form.electric_deposit = props.lease.electric_deposit ?? null
  form.adults = props.lease.adults ?? null
  form.children = props.lease.children ?? 0
  form.remark = ''
  snapshot()
})
// 改了出错的那一项，提示就收起来
watch(() => JSON.stringify(form), () => { problem.value = null }, { flush: 'sync' })

const isBlank = (value) => value === null || value === undefined || value === '' || !Number.isFinite(Number(value))

// 校验失败落在字段上、焦点跟过去（和签约页一样），不是只弹一条右上角提示
const showProblem = async (field, message) => {
  problem.value = { field, message }
  await nextTick()
  formRoot.value?.querySelector(`[data-field="${field}"] input`)?.focus()
}

const validate = () => {
  // 和签约同一条规则（后端 lease_creation）：结束日要晚于起租日，同一天不行
  if (!form.end_date || (nextStartDate.value && form.end_date <= nextStartDate.value)) return ['end_date', `续到哪天要晚于 ${nextStartDate.value}`]
  if (isBlank(form.rent_price) || Number(form.rent_price) <= 0) return ['rent_price', '请填写月租，金额需大于 0']
  if (isBlank(form.deposit) || Number(form.deposit) < 0) return ['deposit', '请填写押金；不收押金请明确填 0']
  const moneyMax = Number(limits.value.moneyMax)
  if (!isBlank(form.electric_deposit) && (Number(form.electric_deposit) < 0 || Number(form.electric_deposit) > moneyMax)) {
    return ['electric_deposit', `电费押金需在 0 到 ${moneyMax} 元之间`]
  }
  if (!isBlank(form.adults)) {
    const headcount = headcountError(form.adults, form.children, '入住')
    if (headcount) return [headcountError(form.adults, hc.value.childrenMin, '入住') ? 'adults' : 'children', headcount]
  }
  return null
}

const submit = async () => {
  if (saving.value || !props.lease?.id) return
  // 清空的月租/押金会被 JSON 丢掉，后端就悄悄沿用原合同的值；要改就必须明确填写
  const invalid = validate()
  if (invalid) return showProblem(...invalid)
  const { electric_deposit: electricDeposit, adults, children, term_months: _term, ...rest } = form
  // D1：续约固定为月付；D8：不再提交固定费用
  const payload = { ...rest, rent_price: Number(form.rent_price), deposit: Number(form.deposit), payment_cycle: 'monthly' }
  // 两项都是可选：留空或与原合同相同则不传，由后端沿用原合同
  // 原合同电费押金为 null（老合同未设定）时，填了就传，包括明确填 0
  const originalElectric = props.lease.electric_deposit
  const electricUnset = originalElectric === null || originalElectric === undefined
  if (!isBlank(electricDeposit) && (electricUnset || Number(electricDeposit) !== Number(originalElectric))) payload.electric_deposit = Number(electricDeposit)
  if (!isBlank(adults)) {
    if (Number(adults) !== Number(props.lease.adults)) payload.adults = Number(adults)
    if (childrenOrZero(children) !== childrenOrZero(props.lease.children)) payload.children = childrenOrZero(children)
  }
  saving.value = true
  try {
    const created = await renewLease(props.lease.id, payload)
    notify.success(created?.lease_no ? `续约成功：新合同 ${created.lease_no}，${created.start_date} 起生效` : '续约成功，新合同已生成')
    visible.value = false
    emit('success', created)
  } catch {
    // 请求层负责展示服务端错误，保留表单以便直接修改后重试。
  } finally {
    saving.value = false
  }
}

defineExpose({ visible, saving, form, nextStartDate, submit, problem, dirty })
</script>

<style scoped>
.renew-note { display: flex; align-items: flex-start; gap: var(--sp-1); margin-bottom: var(--sp-2); padding: var(--sp-15); border: 1px solid var(--info-border); border-radius: var(--radius-control); background: var(--info-soft); color: var(--info); font-size: var(--fs-sm); line-height: 1.6; }
.note-icon { display: grid; place-items: center; flex: 0 0 var(--sp-2); width: var(--sp-2); height: var(--sp-2); border: 1px solid currentColor; border-radius: 50%; font-size: var(--fs-xs); font-weight: 700; }
.renew-form { display: flex; flex-direction: column; gap: var(--sp-15); }
.term-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(12rem, 100%), 1fr)); gap: var(--sp-15); }
.headcount-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(10rem, 100%), 1fr)); gap: var(--sp-1); width: 100%; }
</style>
