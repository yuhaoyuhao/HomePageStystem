<template>
  <section class="lease-create page-stack">
    <PageHeader title="新签合同" description="填写合同条款，确认无误后完成签约">
      <template #actions>
        <UButton color="neutral" variant="ghost" icon="i-lucide-arrow-left" @click="router.push('/leases')">返回合同管理</UButton>
      </template>
    </PageHeader>

    <ol class="page-card wizard-steps" aria-label="签约步骤">
      <li v-for="(item, index) in steps" :key="item.title" :class="{ active: step === index, done: step > index }">
        <button :id="`lease-create-step-${index}`" type="button" :aria-current="step === index ? 'step' : undefined" :disabled="step < index" @click="step > index && (step = index)">
          <span class="step-index" aria-hidden="true"><span v-if="step > index" class="draw-check">✓</span><template v-else>{{ index + 1 }}</template></span>
          <span class="step-copy">
            <strong>{{ item.title }}</strong>
            <small>{{ step > index ? '已完成' : step === index ? '当前步骤' : item.description }}</small>
          </span>
        </button>
      </li>
    </ol>

    <div class="create-layout">
      <section class="create-main" @input.capture="markDraftEdited" @change.capture="markDraftEdited">
        <!-- tabindex=-1：错误出现时焦点直接落到这条提示上，读屏读到的是「请选择房间」，
             而不是只有一句「选择房间」的标题；不占 Tab 顺序 -->
        <p v-if="validationProblem?.step === step && ['room_id', 'tenant_id'].includes(validationProblem.field)" class="wizard-error arrive" role="alert" tabindex="-1">{{ validationProblem.message }}</p>
        <!-- Step 1: 选房 -->
        <section v-show="step === 0" id="lease-create-step-room" role="region" aria-labelledby="lease-create-step-0" class="panel-card form-panel arrive" :style="stepArrive">
          <div class="panel-heading">
            <div>
              <h2 tabindex="-1">选择房间</h2>
              <p>这里是全部空着的房间，点一间就选好了。已被预订、但时段不冲突的房间，从那间房的详情页点「新签合同」</p>
            </div>
            <UFormField label="院落" name="courtyard_id" class="courtyard-field">
              <USelect
                v-model="selectedCourtyard"
                :items="courtyardItems"
                value-key="value"
                aria-label="选择院落"
                placeholder="全部院落"
                class="compact-select"
                @update:model-value="changeCourtyard"
              />
            </UFormField>
          </div>
          <LoadState
            v-if="roomError || roomLoading || (!vacantRooms.length && vacantTotal === 0)"
            :error="roomError"
            :loading="roomLoading"
            :empty="!roomLoading && !roomError && !vacantRooms.length"
            error-description="空置房间加载失败，请重试"
            :empty-description="selectedCourtyard ? '这个院落现在没有空房，换一个院落看看' : '现在没有空着的房间'"
            @retry="loadVacantRooms"
          >
            <UButton v-if="selectedCourtyard" color="neutral" variant="outline" @click="selectedCourtyard = null; changeCourtyard()">看全部院落</UButton>
          </LoadState>
          <div v-else class="room-grid">
            <button
              v-for="room in vacantRooms"
              :key="room.id"
              type="button"
              class="pick-room"
              :class="{ selected: form.room_id === room.id }"
              :aria-pressed="form.room_id === room.id"
              @click="markDraftEdited(); pickRoom(room)"
            >
              <span class="room-no">{{ room.room_no }}<small v-if="!selectedCourtyard && room.courtyard_name" class="room-courtyard">{{ room.courtyard_name }}</small></span>
              <span class="room-price num">{{ money(room.rent_price) }}<small>/月</small></span>
              <span class="room-meta">{{ room.area ? `${room.area}m² · ` : '' }}{{ (room.facilities || []).slice(0, 2).join(' · ') || '暂无设施信息' }}</span>
            </button>
          </div>
          <div v-if="vacantTotal > roomPageSize" class="embedded-pagination">
            <ListPagination v-model:page="vacantPage" :page-size="roomPageSize" :total="vacantTotal" @change="loadVacantRooms" />
          </div>
        </section>

        <!-- Step 2: 选客 -->
        <section v-show="step === 1" id="lease-create-step-tenant" role="region" aria-labelledby="lease-create-step-1" class="panel-card form-panel arrive" :style="stepArrive">
          <div class="panel-heading compact-heading">
            <div>
              <h2 tabindex="-1">选择租客</h2>
              <p>可复用已有档案，也可以在签约时创建新租客</p>
            </div>
            <div class="segmented-control" role="group" aria-label="租客类型">
              <button type="button" :aria-pressed="tenantMode === 'existing'" :class="{ active: tenantMode === 'existing' }" @click="markDraftEdited(); tenantMode = 'existing'">老租客</button>
              <button type="button" :aria-pressed="tenantMode === 'new'" :class="{ active: tenantMode === 'new' }" @click="markDraftEdited(); tenantMode = 'new'">新建租客</button>
            </div>
          </div>

          <div v-if="tenantMode === 'existing'" class="tenant-panel">
            <div class="tenant-search">
              <UFormField label="搜索租客" name="tenant_keyword">
                <UInput v-model="tenantKeyword" icon="i-lucide-search" aria-label="搜索租客姓名或电话" placeholder="搜索姓名 / 电话" @update:model-value="searchTenants" />
              </UFormField>
            </div>
            <LoadState
              v-if="tenantError || tenantLoading || !tenantOptions.length"
              :error="tenantError"
              :loading="tenantLoading"
              :empty="!tenantLoading && !tenantError && !tenantOptions.length"
              error-description="租客加载失败，请重试"
              :empty-description="tenantKeyword.trim() ? `没找到「${tenantKeyword.trim()}」，是新租客的话直接建档` : '还没有租客档案，直接新建'"
              @retry="fetchTenants"
            >
              <UButton color="primary" variant="outline" icon="i-lucide-user-plus" data-test="create-from-search" @click="createFromSearch">{{ tenantKeyword.trim() ? `新建租客「${tenantKeyword.trim()}」` : '新建租客' }}</UButton>
            </LoadState>
            <div v-else class="tenant-grid">
            <button
              v-for="tenantOption in tenantOptions"
              :key="tenantOption.id"
              type="button"
              class="pick-tenant"
              :class="{ selected: form.tenant_id === tenantOption.id, disabled: hasLiveLease(tenantOption) }"
              :tabindex="hasLiveLease(tenantOption) ? -1 : 0"
              :aria-disabled="hasLiveLease(tenantOption)"
              :aria-pressed="form.tenant_id === tenantOption.id"
              @click="markDraftEdited(); pickTenant(tenantOption)"
            >
              <span class="tenant-avatar">{{ tenantOption.name.slice(0, 1) }}</span>
              <span class="tenant-copy">
                <span class="tenant-name">{{ tenantOption.name }}</span>
                <span class="num text-muted">{{ tenantOption.phone }}</span>
                <span class="tenant-badges">
                  <span v-if="tenantOption.is_blacklist" class="mini-badge danger">黑名单</span>
                  <span v-if="hasLiveLease(tenantOption)" class="mini-badge warning">合同生效中</span>
                </span>
              </span>
            </button>
            </div>
          </div>

          <div v-else class="new-tenant-form">
            <div class="form-grid">
              <UFormField label="姓名" name="name" data-field="name" :error="fieldError('name')" required>
                <UInput v-model="newTenant.name" placeholder="请输入租客姓名" />
              </UFormField>
              <!-- 默认「未填」，不再预选男（C-26）；再点一次已选中的可取消 -->
              <UFormField label="性别" name="gender" hint="选填">
                <div class="segmented-control field-control" role="group" aria-label="性别">
                  <button v-for="option in genderOptions()" :key="option.value" type="button" :aria-pressed="newTenant.gender === option.value" :class="{ active: newTenant.gender === option.value }" @click="newTenant.gender = newTenant.gender === option.value ? null : option.value">{{ option.label }}</button>
                </div>
              </UFormField>
              <UFormField label="电话" name="phone" data-field="phone" :error="fieldError('phone')" required>
                <UInput v-model="newTenant.phone" inputmode="tel" placeholder="请输入手机号" />
              </UFormField>
              <UFormField label="身份证号" name="id_card_no" data-field="id_card_no" :error="fieldError('id_card_no')">
                <UInput v-model="newTenant.id_card_no" placeholder="可选，系统会加密保存" />
              </UFormField>
              <UFormField label="职业" name="occupation">
                <UInput v-model="newTenant.occupation" placeholder="可选" />
              </UFormField>
              <UFormField label="来源" name="source">
                <UInput v-model="newTenant.source" placeholder="可选" />
              </UFormField>
            </div>
          </div>
        </section>

        <!-- Step 3: 条款 -->
        <div v-show="step === 2" id="lease-create-step-terms" role="region" aria-labelledby="lease-create-step-2" class="terms-step arrive" :style="stepArrive">
          <section v-if="pickedTenant?.is_blacklist" class="blacklist-alert" role="alert" data-field="force">
            <span class="alert-icon" aria-hidden="true">!</span>
            <span class="blacklist-copy">{{ pickedTenant.name }} 在黑名单里。确实还要租给这位租客，勾上右边这项再签。</span>
            <UCheckbox v-model="form.force" label="我知道，仍然签约（强制签约）" @update:model-value="markDraftEdited(); validationProblem?.field === 'force' && (validationProblem = null)" />
            <p v-if="fieldError('force')" class="blacklist-error">{{ fieldError('force') }}</p>
          </section>

          <section class="panel-card form-panel">
            <div class="panel-heading">
              <div>
                <h2 tabindex="-1">租期与租金</h2>
                <p>按月收租，每月交租日出账；租金、押金按合同原样记录</p>
              </div>
            </div>
            <div class="form-grid">
              <UFormField label="起租日期" name="start_date" data-field="start_date" :error="fieldError('start_date')" required>
                <UInput v-model="form.start_date" type="date" @update:model-value="onStartDateChange" />
              </UFormField>
              <UFormField label="租期" name="term_months" data-field="term_months" help="选好租期自动算到期日；到期日也可以直接改">
                <USelect
                  :model-value="form.term_months"
                  :items="TERM_OPTIONS"
                  value-key="value"
                  class="term-select"
                  aria-label="选择租期"
                  @update:model-value="applyTermMonths"
                />
              </UFormField>
              <UFormField label="到期日期" name="end_date" data-field="end_date" :error="fieldError('end_date')" required>
                <UInput v-model="form.end_date" type="date" :min="form.start_date" @update:model-value="onEndDateChange" />
              </UFormField>
              <!-- 由起租日 + 租期推导出来，写给人核对；真正提交的仍是 end_date -->
              <div v-if="derivedTerm.endDate" class="derived">
                <span class="dv"><i>到期日</i><b class="num">{{ derivedTerm.endDate }}</b></span>
                <span class="dv" v-if="derivedTerm.periods"><i>期数</i><b class="num">{{ derivedTerm.periods }}</b></span>
              </div>
              <UFormField label="月租（元）" name="rent_price" data-field="rent_price" :error="fieldError('rent_price')" required>
                <UInputNumber v-model="form.rent_price" :min="0" :max="limits.moneyMax" :step="50" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" @update:model-value="markDraftEdited" />
              </UFormField>
              <UFormField label="房屋押金（元）" name="deposit" data-field="deposit" :error="fieldError('deposit')" required help="押金单独收取，不计入收入；不收押金请填 0">
                <UInputNumber v-model="form.deposit" :min="0" :max="limits.moneyMax" :step="100" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" @update:model-value="markDraftEdited" />
              </UFormField>
              <UFormField label="电费押金（元）" name="electric_deposit" data-field="electric_deposit" :error="fieldError('electric_deposit')" required help="单独开一张押金单收取；退租时与房屋押金一起结算退还，不收请填 0">
                <UInputNumber v-model="form.electric_deposit" aria-label="电费押金（元）" :min="0" :max="limits.moneyMax" :step="50" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" @update:model-value="electricDepositEdited = true; markDraftEdited()" />
              </UFormField>
              <UFormField
                label="入住电表读数（度）"
                name="initial_electric_reading"
                data-field="initial_electric_reading"
                :error="fieldError('initial_electric_reading')"
                :help="lastReading ? undefined : INITIAL_READING_HELP"
              >
                <div v-if="lastReading" class="fixed-value reading-note" data-test="initial-reading-existing">{{ existingReadingNote }}</div>
                <UInputNumber v-else v-model="form.initial_electric_reading" aria-label="入住电表读数（度）" placeholder="可留空" :min="0" :max="limits.readingMax" :step="1" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" @update:model-value="markDraftEdited" />
              </UFormField>
              <UFormField label="入住人数" required :help="`抄表页按此预填每月水费；大人 ${hc.adultsMin}-${hc.adultsMax}，小孩 ${hc.childrenMin}-${hc.childrenMax}，没有小孩保持 0`">
                <div class="headcount-fields">
                  <UFormField label="大人" name="adults" data-field="adults" :error="fieldError('adults')"><UInputNumber v-model="form.adults" aria-label="大人数" :min="hc.adultsMin" :max="hc.adultsMax" :step="1" @update:model-value="markDraftEdited" /></UFormField>
                  <UFormField label="小孩" name="children" data-field="children" :error="fieldError('children')"><UInputNumber v-model="form.children" aria-label="小孩数" :min="hc.childrenMin" :max="hc.childrenMax" :step="1" @update:model-value="markDraftEdited" /></UFormField>
                </div>
              </UFormField>
              <UFormField label="交租日" name="payment_day" data-field="payment_day" :error="fieldError('payment_day')" required help="每期第几天交租，1-28 号">
                <UInputNumber v-model="form.payment_day" :min="1" :max="28" :step="1" @update:model-value="markDraftEdited" />
              </UFormField>
            </div>
          </section>

          <section class="panel-card form-panel">
            <div class="panel-heading">
              <div>
                <h2>合同附件</h2>
                <p>支持 PDF、JPG、PNG，单个文件不超过 10MB，最多 3 个</p>
              </div>
              <label class="upload-trigger">
                <span class="upload-icon" aria-hidden="true">↑</span>
                <span>上传合同扫描件</span>
                <input type="file" accept=".jpg,.jpeg,.png,.pdf" :disabled="submitting" @change="onFileChange" />
              </label>
            </div>
            <div v-if="uploadFiles.length" class="file-list">
              <div v-for="file in uploadFiles" :key="file.uid" class="file-item">
                <span class="file-type">{{ file.name.split('.').pop()?.toUpperCase() }}</span>
                <span class="file-name">{{ file.name }}</span>
                <span class="file-size text-muted">{{ formatFileSize(file.size) }}</span>
                <span v-if="file.status === 'uploading'" class="file-state text-muted">上传中</span>
                <span v-else-if="file.status === 'success'" class="file-state success">已上传</span>
                <span v-else-if="file.status === 'fail'" class="file-state danger">上传失败</span>
                <UButton color="neutral" variant="ghost" icon="i-lucide-x" aria-label="移除附件" @click="onFileRemove(file)" />
              </div>
            </div>
            <p v-if="uploading" class="upload-hint text-muted">附件上传中，请等待完成后签约</p>
            <p v-else-if="uploadFailed" class="upload-hint text-danger">有附件上传失败，请移除后重新选择</p>
          </section>

          <section class="panel-card form-panel compact-form-panel">
            <div class="form-grid">
              <UFormField label="备注" name="remark" class="span-two">
                <UTextarea v-model="form.remark" :rows="3" placeholder="押一付一等约定" />
              </UFormField>
            </div>
          </section>
        </div>

        <div class="wizard-footer">
          <UButton v-if="step > 0" color="neutral" variant="outline" @click="step -= 1">上一步</UButton>
          <UButton
            v-if="step < 2"
            color="primary"
            @click="advanceStep"
          >下一步</UButton>
          <UButton v-else color="primary" :loading="submitting" :disabled="uploading || uploadFailed" data-test="sign-button" @click="openConfirm">确认签约</UButton>
        </div>
      </section>

      <aside class="page-card context-panel confirmation-panel">
        <div class="context-heading">
          <div>
            <h2>签约确认</h2>
            <p>请核对以下信息，确认无误后完成签约</p>
          </div>
        </div>
        <div class="summary-section">
          <span class="summary-label">房间信息</span>
          <strong>{{ pickedRoom ? `${pickedRoom.courtyard_name || ''} · ${pickedRoom.room_no}` : '尚未选择房间' }}</strong>
          <dl>
            <dt>房间状态</dt>
            <dd>{{ pickedRoom ? (ROOM_STATUS[pickedRoom.status]?.label || '待确认') : '—' }}</dd>
            <dt>房间定价</dt>
            <dd><span v-if="pickedRoom" class="num">{{ money(pickedRoom.rent_price) }} / 月</span><span v-else>—</span></dd>
          </dl>
        </div>
        <div class="summary-section">
          <span class="summary-label">租客信息</span>
          <strong>{{ tenantMode === 'existing' ? pickedTenant?.name || '尚未选择租客' : newTenant.name || '待创建新租客' }}</strong>
          <dl>
            <dt>手机号码</dt>
            <dd class="num">{{ tenantMode === 'existing' ? pickedTenant?.phone || '—' : newTenant.phone || '—' }}</dd>
            <dt>租客类型</dt>
            <dd>{{ tenantMode === 'existing' ? '已有租客档案' : '签约时创建' }}</dd>
          </dl>
        </div>
        <div class="summary-section">
          <span class="summary-label">合同信息</span>
          <dl>
            <dt>租期</dt>
            <dd class="num">{{ form.start_date || '—' }} 至 {{ form.end_date || '—' }}</dd>
            <dt>月租</dt>
            <dd class="num">{{ money(form.rent_price) }}</dd>
            <dt>交租日</dt>
            <dd>每月 {{ form.payment_day || '—' }} 日</dd>
            <dt>入住人数</dt>
            <dd class="num">{{ headcountText(form.adults, form.children) }}</dd>
            <dt>房屋押金</dt>
            <dd class="num">{{ money(form.deposit) }}</dd>
            <dt>电费押金</dt>
            <dd class="num">{{ money(form.electric_deposit) }}</dd>
            <dt>押金合计</dt>
            <dd class="num deposit-total">{{ money(depositTotal) }}</dd>
            <dt>入住电表读数</dt>
            <dd data-test="summary-initial-reading">{{ initialReadingText }}</dd>
          </dl>
          <p class="deposit-note">两笔押金分别开单收取，不计入收入；平时电费照常按表收，退租时一起结算退还</p>
        </div>
      </aside>
    </div>

    <!-- 点「确认签约」先弹出填写内容明细，让用户再核对一次，确认后才真正提交 -->
    <DialogPanel v-model="confirmVisible" title="核对签约信息" description="请再次核对以下内容，确认无误后点击「确认并签约」" :busy="submitting" width="34rem">
      <dl class="confirm-list" data-test="confirm-details">
        <template v-for="row in confirmRows" :key="row.label">
          <dt>{{ row.label }}</dt>
          <dd :class="{ num: row.num, strong: row.strong, warn: row.warn, money: row.money }">{{ row.value }}</dd>
        </template>
      </dl>
      <template #footer>
        <UButton color="neutral" variant="outline" :disabled="submitting" data-test="confirm-back" @click="confirmVisible = false">返回修改</UButton>
        <UButton color="primary" :loading="submitting" data-test="confirm-submit" @click="submit">确认并签约</UButton>
      </template>
    </DialogPanel>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { listRooms, getRoomDetail, listTenants, createLease, uploadFile } from '../api'
import { confirmAction, notify } from '../services/feedback'
import { useMetaStore } from '../stores/meta'
import { configValueOf, genderOptions, money, todayStr, ROOM_STATUS } from '../utils/format'
import { TERM_OPTIONS, computeEndDate } from '../utils/leaseTerm'
import { sumAmounts } from '../utils/meterMoney'
import { courtyardOptions } from '../utils/options'
import { headcountLimits, childrenOrZero, headcountError, headcountText } from '../utils/headcount'
import ListPagination from '../components/ui/ListPagination.vue'
import LoadState from '../components/ui/LoadState.vue'
import PageHeader from '../components/ui/PageHeader.vue'
import DialogPanel from '../components/ui/DialogPanel.vue'
import { registerUnsaved } from '../utils/unsaved'

// 入住人数上下限取自后端（GET /config 的 `_limits`，所有者 domain/limits.py）
const hc = computed(headcountLimits)

const route = useRoute()
const router = useRouter()
const meta = useMetaStore()
const courtyards = computed(() => meta.courtyards || [])
const limits = computed(() => meta.limits || {})

const steps = [
  { title: '选择房间', description: '挑选空置房间' },
  { title: '选择租客', description: '老客复用或新建' },
  { title: '合同条款', description: '租期、租金、押金' },
]
const step = ref(0)
const selectedCourtyard = ref(null)
// 默认看全部院落：一个院一个院地试才找得到空房，是把系统能做的事留给了人
const courtyardItems = computed(() => courtyardOptions(courtyards.value, { all: true }))

const vacantRooms = ref([])
const roomLoading = ref(false)
const roomError = ref(null)
const vacantPage = ref(1)
const vacantTotal = ref(0)
const roomPageSize = 40
const pickedRoomSnapshot = ref(null)
let roomVersion = 0
let disposed = false

const tenantMode = ref('existing')
const tenantKeyword = ref('')
const tenantOptions = ref([])
const tenantLoading = ref(false)
const tenantError = ref(null)
let tenantVersion = 0
let tenantTimer = null

const submitting = ref(false)
const draft = reactive({ status: 'pristine' })
const validationProblem = ref(null)
const electricDepositEdited = ref(false)
let pendingLeave = null
function markDraftEdited() {
  if (draft.status !== 'submitted') draft.status = 'edited'
}
function fieldError(field) { return validationProblem.value?.field === field ? validationProblem.value.message : undefined }
const issue = (field, message, step = 2) => ({ field, message, step })
// 换步：往下一步从右边滑进来、退回上一步从左边进来，读的人知道自己是在往前走还是往回走
const stepArrive = ref({ '--arrive-x': '0' })
watch(step, (now, before) => { stepArrive.value = { '--arrive-x': now > before ? 'var(--sp-3)' : 'calc(var(--sp-3) * -1)' } })
watch([step, validationProblem], async () => {
  await nextTick()
  const region = document.getElementById(['lease-create-step-room', 'lease-create-step-tenant', 'lease-create-step-terms'][step.value])
  if (!region) return
  const problem = validationProblem.value
  // 焦点落点：先给出错的字段本身；选房 / 选租客是整块选择，没有单个字段，
  // 就落到那条错误提示上——读屏要听到「请选择房间」，而不是只听到一个步骤标题。
  const target = problem?.step === step.value
    ? region.querySelector(`[data-field="${problem.field}"] input, [data-field="${problem.field}"] button`)
      || document.querySelector('.wizard-error')
      || region.querySelector('h2')
    : region.querySelector('h2')
  target?.focus()
  // 有错时把出错的那格摆到屏幕中间；单纯换步只滚到刚好看得见，不把页面猛地拽到中间
  target?.scrollIntoView?.({ block: problem?.step === step.value ? 'center' : 'nearest', behavior: 'auto' })
})
function revealProblem(problem) {
  validationProblem.value = problem
  step.value = problem.step
}
async function confirmLeave() {
  if (submitting.value || uploading.value) { notify.info('正在提交或上传，请等待完成后再离开'); return false }
  if (draft.status !== 'edited') return true
  if (!pendingLeave) pendingLeave = confirmAction('当前签约资料尚未保存，离开后将丢失已填写内容。', {
    title: '离开签约页面', confirmLabel: '丢弃并离开', cancelLabel: '继续填写', tone: 'danger',
  })
  try { return await pendingLeave } finally { pendingLeave = null }
}
onBeforeRouteLeave(confirmLeave)
function beforeUnload(event) {
  if (draft.status !== 'edited' && !submitting.value && !uploading.value) return
  event.preventDefault()
  event.returnValue = ''
}
const confirmVisible = ref(false)
const uploadFiles = ref([])
const uploadStates = reactive({})
const MAX_UPLOAD_COUNT = 3
const MAX_UPLOAD_BYTES = 10 * 1024 * 1024
const ALLOWED_EXTENSIONS = new Set(['jpg', 'jpeg', 'png', 'pdf'])
const uploading = computed(() => Object.values(uploadStates).some((file) => file.status === 'uploading'))
const uploadFailed = computed(() => Object.values(uploadStates).some((file) => file.status === 'fail'))
const contractFiles = computed(() => Object.values(uploadStates).filter((file) => file.status === 'success').map((file) => file.url))

const isBlank = (value) => value === null || value === undefined || value === '' || !Number.isFinite(Number(value))
// 租期月数 → 到期日（算法在 utils/leaseTerm，续约弹窗用同一份）。原来只有起租日 / 到期日两个手填框，
// 房东得自己心算「11-01 起租 12 个月到期是几号」。到期日仍可手动改（改了就切成「自定义」）。
const termManual = ref(false)
function applyTermMonths(months) {
  form.term_months = months
  if (!months) return // 自定义：不动 end_date
  const computed = computeEndDate(form.start_date, months)
  if (computed) { form.end_date = computed; termManual.value = false }
  markDraftEdited()
}
function onStartDateChange(value) {
  if (!termManual.value && form.term_months) {
    const computed = computeEndDate(value, form.term_months)
    if (computed) form.end_date = computed
  }
  markDraftEdited()
}
function onEndDateChange(value) {
  // 手动改了到期日就别再被租期覆盖，下拉也跟着显示「自定义」，期数不再写一个对不上的数
  if (value !== computeEndDate(form.start_date, form.term_months)) {
    termManual.value = true
    form.term_months = 0
  }
  markDraftEdited()
}
// 起租日 + 租期 → 到期日与期数，写给人看而不是写进后端。
// 不在这里推「首期应缴日」：它归 domain/periods.due_date（缴费日、短月取月末、不早于起租日），
// 前端再算一份就是第二份规则（ADR-0008）。
const derivedTerm = computed(() => {
  const months = Number(form.term_months || 0)
  return {
    endDate: form.end_date || computeEndDate(form.start_date, months),
    periods: months || null,
  }
})

const form = reactive({
  room_id: null,
  tenant_id: null,
  start_date: todayStr(),
  end_date: '',
  term_months: 12,
  rent_price: 0,
  deposit: 0,
  payment_day: 1,
  sign_date: todayStr(),
  remark: '',
  force: false,
  // 电费押金默认取系统设置「新签电费押金默认」；配置未下发时留空，要求明确填写
  electric_deposit: null,
  // 入住人数：大人默认 1，小孩默认 0（没有小孩的房间不需要操作）
  adults: 1,
  children: 0,
  // 入住电表读数（度）：可留空；选中的房间已有读数时不填、不提交
  initial_electric_reading: null,
})
// 只在还没填过时带出默认值：页面加载期间用户已经改过（含清空）就不覆盖
const applyElectricDepositDefault = () => {
  if (electricDepositEdited.value || form.electric_deposit !== null) return
  const value = configValueOf(meta.config, 'electric_deposit_default')
  if (value !== null && Number.isFinite(Number(value))) form.electric_deposit = Number(value)
}
const depositTotal = computed(() => sumAmounts(
  isBlank(form.deposit) ? 0 : form.deposit,
  isBlank(form.electric_deposit) ? 0 : form.electric_deposit,
))

// 选中房间读数链上最新一条电表读数 {reading, reading_date}；有它就沿用，不再填入住读数（后端同口径，填了会被拒）
const lastReading = computed(() => pickedRoom.value?.last_electric_reading || null)
const INITIAL_READING_HELP = '填入住时电表上的数字，作为第一次抄表的基数，入住当月电费才算得准；留空则第一次抄表只作基数、不收电费'
const readingNumber = (value) => String(Number(value))
const existingReadingNote = computed(() => lastReading.value
  ? `该房间已有电表读数 ${readingNumber(lastReading.value.reading)} 度（${lastReading.value.reading_date}），入住读数沿用，无需填写`
  : '')
const initialReadingText = computed(() => {
  if (lastReading.value) return `沿用已有读数 ${readingNumber(lastReading.value.reading)} 度`
  if (isBlank(form.initial_electric_reading)) return '未填（首次抄表只作基数，不收电费）'
  return `${readingNumber(form.initial_electric_reading)} 度`
})
const newTenant = reactive({ name: '', gender: null, phone: '', id_card_no: '', occupation: '', source: '' })
const pickedRoom = computed(() => pickedRoomSnapshot.value?.id === form.room_id ? pickedRoomSnapshot.value : null)
const pickedSnapshot = ref(null)
const pickedTenant = computed(() => tenantOptions.value.find((tenant) => tenant.id === form.tenant_id) || (pickedSnapshot.value?.id === form.tenant_id ? pickedSnapshot.value : null))

const loadVacantRooms = async () => {
  const version = ++roomVersion
  const courtyard = selectedCourtyard.value
  roomLoading.value = true
  roomError.value = null
  try {
    const params = { status: 'vacant', page: vacantPage.value, page_size: roomPageSize }
    if (courtyard) params.courtyard_id = courtyard
    const data = await listRooms(params)
    if (disposed || version !== roomVersion) return
    vacantRooms.value = data.items
    vacantTotal.value = data.total
  } catch (error) {
    if (!disposed && version === roomVersion) roomError.value = error
  } finally {
    if (!disposed && version === roomVersion) roomLoading.value = false
  }
}

const changeCourtyard = () => {
  if (form.room_id) markDraftEdited()
  form.room_id = null
  pickedRoomSnapshot.value = null
  vacantRooms.value = []
  vacantPage.value = 1
  loadVacantRooms()
}

const fetchTenants = async () => {
  clearTimeout(tenantTimer)
  const version = ++tenantVersion
  const keyword = tenantKeyword.value
  tenantLoading.value = true
  tenantError.value = null
  try {
    const data = await listTenants({ keyword, page_size: 50 })
    if (disposed || version !== tenantVersion) return
    tenantOptions.value = data.items
  } catch (error) {
    if (!disposed && version === tenantVersion) tenantError.value = error
  } finally {
    if (!disposed && version === tenantVersion) tenantLoading.value = false
  }
}
const searchTenants = () => {
  clearTimeout(tenantTimer)
  ++tenantVersion
  tenantTimer = setTimeout(fetchTenants, 250)
}
// 搜不到就是新租客：把刚输的字带过去，数字当电话、其余当姓名，不用再打一遍
const createFromSearch = () => {
  const keyword = tenantKeyword.value.trim()
  markDraftEdited()
  tenantMode.value = 'new'
  if (keyword) {
    if (/^[\d\s+-]+$/.test(keyword)) newTenant.phone = newTenant.phone || keyword.replace(/\s+/g, '')
    else newTenant.name = newTenant.name || keyword
  }
}
// 新建前按电话找一遍老档案：电话一样多半是同一个人，复用档案租住历史才连得上。
// 只是提醒，选「仍然新建」照样建（后端按身份证号查重，电话不唯一）
const offerExistingByPhone = async () => {
  const phone = newTenant.phone.trim()
  if (!phone) return false
  let match = null
  try {
    const data = await listTenants({ keyword: phone, page_size: 20 }, { silent: true })
    match = (data?.items || []).find((tenant) => String(tenant.phone || '').trim() === phone) || null
  } catch {
    return false
  }
  if (!match) return false
  const use = await confirmAction(`电话 ${phone} 已经有档案：${match.name}。是同一个人的话直接用老档案，租住记录能连上。`, {
    title: '已有这个租客', confirmLabel: `用 ${match.name} 的档案`, cancelLabel: '不是，仍然新建',
  })
  if (!use) return false
  if (!tenantOptions.value.some((tenant) => tenant.id === match.id)) tenantOptions.value = [match, ...tenantOptions.value]
  tenantMode.value = 'existing'
  pickTenant(match)
  return form.tenant_id === match.id
}

const pickRoom = (room) => {
  // 再点同一间房不动已填的金额：以前每次点都重置月租和押金，第三步改过的月租回到第一步确认一下就被覆盖（C-27）
  const changed = form.room_id !== room.id
  pickedRoomSnapshot.value = room
  form.room_id = room.id
  if (!changed) return
  // 换房间：之前填的入住读数是另一块表的数字，不带过来；月租押金按新房间定价重填
  form.initial_electric_reading = null
  form.rent_price = room.rent_price
  form.deposit = room.rent_price
  if (!form.end_date) form.end_date = computeEndDate(form.start_date, form.term_months || 12)
}

// 「生效中」的状态集合取自后端（/meta/enums 的 live_lease_statuses）；expired 到期未退租后可先签新合同。
// 只是提前标出来，真正的拦截在后端 lease_creation
const hasLiveLease = (tenant) => !!tenant.current_lease && meta.liveLeaseStatuses.includes(tenant.current_lease.status)

const pickTenant = (tenant) => {
  if (hasLiveLease(tenant)) {
    const where = tenant.current_lease.room_no ? `（${tenant.current_lease.courtyard_name || ''}·${tenant.current_lease.room_no}）` : ''
    notify.warning(`${tenant.name} 已有生效中的合同${where}，不能重复签约`)
    return
  }
  pickedSnapshot.value = tenant
  form.tenant_id = tenant.id
}

const formatFileSize = (bytes) => {
  if (!bytes) return '—'
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

const onFileChange = async (input) => {
  const raw = input?.target?.files?.[0] || input?.raw
  if (!raw) return
  if (uploadFiles.value.length >= MAX_UPLOAD_COUNT) {
    notify.warning(`最多上传 ${MAX_UPLOAD_COUNT} 个附件`)
    if (input?.target) input.target.value = ''
    return
  }
  const extension = String(raw.name || '').split('.').pop()?.toLowerCase()
  if (!ALLOWED_EXTENSIONS.has(extension)) {
    notify.warning('仅支持 JPG、PNG、PDF 文件')
    if (input?.target) input.target.value = ''
    return
  }
  if (raw.size > MAX_UPLOAD_BYTES) {
    notify.warning('单个附件不能超过 10MB')
    if (input?.target) input.target.value = ''
    return
  }
  const uid = input.uid || `${raw.name}-${raw.size}-${raw.lastModified || Date.now()}`
  if (uploadStates[uid]) return
  const file = { uid, name: raw.name, size: raw.size, raw, status: 'uploading' }
  markDraftEdited()
  uploadFiles.value.push(file)
  const state = reactive({ status: 'uploading', url: '' })
  uploadStates[uid] = state
  const fd = new FormData()
  fd.append('file', raw)
  try {
    const data = await uploadFile(fd)
    if (disposed || uploadStates[uid] !== state) return
    state.url = data.url
    state.status = file.status = 'success'
    notify.success('上传成功')
  } catch {
    if (!disposed && uploadStates[uid] === state) state.status = file.status = 'fail'
  } finally {
    if (input?.target) input.target.value = ''
  }
}

const onFileRemove = (file) => {
  markDraftEdited()
  delete uploadStates[file.uid]
  uploadFiles.value = uploadFiles.value.filter((item) => item.uid !== file.uid)
}

const validateTerms = () => {
  const moneyMax = Number(limits.value.moneyMax)
  if (isBlank(form.rent_price) || Number(form.rent_price) <= 0) return issue('rent_price', '请填写月租，金额需大于 0')
  if (Number(form.rent_price) > moneyMax) return issue('rent_price', `月租不能超过 ${moneyMax} 元`)
  if (isBlank(form.deposit)) return issue('deposit', '请填写押金；不收押金请明确填 0')
  if (Number(form.deposit) < 0 || Number(form.deposit) > moneyMax) return issue('deposit', `押金需在 0 到 ${moneyMax} 元之间`)
  if (isBlank(form.electric_deposit)) return issue('electric_deposit', '请填写电费押金；不收电费押金请明确填 0')
  if (Number(form.electric_deposit) < 0 || Number(form.electric_deposit) > moneyMax) return issue('electric_deposit', `电费押金需在 0 到 ${moneyMax} 元之间`)
  if (!lastReading.value && !isBlank(form.initial_electric_reading)) {
    const readingMax = Number(limits.value.readingMax)
    const reading = Number(form.initial_electric_reading)
    if (reading < 0 || reading > readingMax) return issue('initial_electric_reading', `入住电表读数需在 0 到 ${readingMax} 度之间`)
  }
  const headcount = headcountError(form.adults, form.children, '入住')
  if (headcount) return issue(headcountError(form.adults, hc.value.childrenMin, '入住') ? 'adults' : 'children', headcount)
  const day = Number(form.payment_day)
  if (isBlank(form.payment_day) || !Number.isInteger(day) || day < 1 || day > 28) return issue('payment_day', '请填写交租日，范围 1-28 号')
  return null
}

const tenantIssue = () => {
  if (tenantMode.value === 'existing' && !form.tenant_id) return issue('tenant_id', '请选择租客', 1)
  if (tenantMode.value === 'new' && !newTenant.name.trim()) return issue('name', '请填写租客姓名', 1)
  if (tenantMode.value === 'new' && !newTenant.phone.trim()) return issue('phone', '请填写租客电话', 1)
  return null
}
const requiredIssue = () => {
  if (!form.room_id) return issue('room_id', '请选择房间', 0)
  const tenant = tenantIssue()
  if (tenant) return tenant
  if (!form.start_date) return issue('start_date', '请填写起租日期')
  if (!form.end_date || form.end_date <= form.start_date) return issue('end_date', '到期日期需晚于起租日期')
  // 黑名单要明确表态：以前要到最后一步提交才被后端拒，还得自己去页面底部找勾选框
  if (tenantMode.value === 'existing' && pickedTenant.value?.is_blacklist && !form.force) return issue('force', '请先确认是否仍然租给黑名单里的这位租客')
  return validateTerms()
}
async function advanceStep() {
  const problem = step.value === 0 ? (!form.room_id ? issue('room_id', '请选择房间', 0) : null) : tenantIssue()
  if (problem) return revealProblem(problem)
  // 新建前先按电话找老档案；换成老档案或仍然新建，都照常进下一步
  if (step.value === 1 && tenantMode.value === 'new') await offerExistingByPhone()
  validationProblem.value = null
  step.value += 1
}

// 明细弹窗里逐项列出用户填写的内容
const confirmRows = computed(() => {
  const roomText = pickedRoom.value ? `${pickedRoom.value.courtyard_name || ''} · ${pickedRoom.value.room_no}` : '—'
  const isExisting = tenantMode.value === 'existing'
  const tenantName = isExisting ? pickedTenant.value?.name : newTenant.name
  const tenantPhone = isExisting ? pickedTenant.value?.phone : newTenant.phone
  const rows = [
    { label: '房间', value: roomText, strong: true },
    { label: '租客', value: `${tenantName || '—'}${isExisting ? '' : '（签约时新建档案）'}`, strong: true },
    { label: '手机号码', value: tenantPhone || '—', num: true },
    { label: '租期', value: `${form.start_date} 至 ${form.end_date}`, num: true },
    { label: '月租', value: money(form.rent_price), num: true, money: true },
    { label: '交租日', value: `每月 ${form.payment_day} 日` },
    { label: '入住人数', value: headcountText(form.adults, form.children), num: true },
    { label: '房屋押金', value: money(form.deposit), num: true, money: true },
    { label: '电费押金', value: money(form.electric_deposit), num: true, money: true },
    { label: '押金合计', value: money(depositTotal.value), num: true, money: true },
    // 读数不是金额，用普通样式；已有读数的房间显示「沿用」
    { label: '入住电表读数', value: initialReadingText.value },
  ]
  if (form.sign_date) rows.push({ label: '签约日期', value: form.sign_date, num: true })
  rows.push({ label: '合同附件', value: contractFiles.value.length ? `${contractFiles.value.length} 个` : '无' })
  if (form.remark) rows.push({ label: '备注', value: form.remark })
  if (pickedTenant.value?.is_blacklist) rows.push({ label: '黑名单', value: '该租客在黑名单中，已确认仍然签约', warn: true })
  return rows
})

const openConfirm = () => {
  if (submitting.value) return
  if (uploading.value || uploadFailed.value) return notify.warning('请先完成附件上传')
  const problem = requiredIssue()
  if (problem) return revealProblem(problem)
  validationProblem.value = null
  confirmVisible.value = true
}

const submit = async () => {
  if (submitting.value) return
  if (uploading.value || uploadFailed.value) return notify.warning('请先完成附件上传')
  const problem = requiredIssue()
  if (problem) return revealProblem(problem)

  submitting.value = true
  try {
    const payload = {
      room_id: form.room_id,
      start_date: form.start_date,
      end_date: form.end_date,
      rent_price: Number(form.rent_price),
      deposit: Number(form.deposit),
      electric_deposit: Number(form.electric_deposit),
      adults: Number(form.adults),
      children: childrenOrZero(form.children),
      // D1：平房只有月付；不再提交固定费用（D8，后端对非空 fixed_fees 返回 422）
      payment_cycle: 'monthly',
      payment_day: Number(form.payment_day),
      sign_date: form.sign_date,
      remark: form.remark,
      contract_files: contractFiles.value,
      force: form.force,
    }
    // 只在填了、且房间读数链上还没有读数时带（有读数的房间后端会拒绝）
    if (!lastReading.value && !isBlank(form.initial_electric_reading)) payload.initial_electric_reading = Number(form.initial_electric_reading)
    if (tenantMode.value === 'new') payload.new_tenant = { ...newTenant }
    else payload.tenant_id = form.tenant_id

    const lease = await createLease(payload)
    draft.status = 'submitted'
    confirmVisible.value = false
    // 签完多半当场收押金：直接落在「账单与收付」，收完一张收据上接着收下一张
    notify.success(`签约成功，合同号 ${lease.lease_no}。押金单已开好，可以直接收款`)
    router.push({ path: `/leases/${lease.id}`, query: { tab: 'bills' } })
  } catch (error) {
    // 请求层已经弹了后端给的原因；这里把人带回出错的那一步、那个字段，不让人自己去找
    const problem = problemFromServer(error)
    if (problem) {
      confirmVisible.value = false
      revealProblem(problem)
      if (problem.reloadRooms) loadVacantRooms()
    }
  } finally {
    submitting.value = false
  }
}

// 后端拒绝时的错误码 → 回到哪一步、哪个字段（文案仍用后端给的那一句，前端不另写规则）
const SERVER_PROBLEMS = {
  tenant_duplicate_id_card: { field: 'tenant_id', step: 1 },
  tenant_lease_overlap: { field: 'start_date', step: 2 },
  tenant_blacklisted: { field: 'force', step: 2 },
  lease_overlap: { field: 'start_date', step: 2 },
  room_not_rentable: { field: 'room_id', step: 0, reloadRooms: true },
  initial_reading_not_needed: { field: 'initial_electric_reading', step: 2 },
}
function problemFromServer(error) {
  const payload = error?.response?.data || error || {}
  const where = SERVER_PROBLEMS[payload.error]
  if (!where) return null
  const message = payload.message || error?.userMessage || '请修改后再签'
  // 身份证重复：多半是老租客，新建模式下提示落在身份证那一栏
  const field = where.field === 'tenant_id' && tenantMode.value === 'new' ? 'id_card_no' : where.field
  return { ...where, field, message }
}

onMounted(async () => {
  window.addEventListener('beforeunload', beforeUnload)
  await meta.ensure()
  applyElectricDepositDefault()
  fetchTenants()
  const preId = Number(route.query.room_id)
  // 从房态看板「立即出租」带着房间进来：直接选好这间、停在选租客，不再先把第一个院落加载一遍
  if (preId) {
    const data = await getRoomDetail(preId).catch(() => null)
    const target = data?.room
    if (target) {
      // 可否签约以后端 rentable 为准（含已预订：可签与待生效合同不重叠的时段）；旧版后端退回只认空置
      const rentable = data.rentable ?? target.rentable
      if (typeof rentable === 'boolean' ? rentable : target.status === 'vacant') {
        selectedCourtyard.value = target.courtyard_id
        loadVacantRooms()
        pickRoom(target)
        step.value = 1
        if (target.status === 'booked') notify.info('该房间已有待生效合同，请确认新合同租期与之不重叠')
        return
      }
      notify.info(`该房间当前为「${ROOM_STATUS[target.status]?.label || target.status}」，不能新签合同，请另选一间`)
    }
  }
  await loadVacantRooms()
})
const unregisterUnsaved = registerUnsaved(() => draft.status === 'edited' || submitting.value || uploading.value)
onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', beforeUnload)
  unregisterUnsaved()
  disposed = true
  ++roomVersion
  ++tenantVersion
  clearTimeout(tenantTimer)
})
</script>

<style scoped>
/* 第 3 步内部的三个子块（租期与租金 / 合同附件 / 签约确认）之间要一眼分得开。
   原型用的是编号方块 sec-n，但这里的流程本来就有 step-index 圆圈编号，
   再放一组 1/2/3 会出现两个含义不同的编号，所以只取 sec-head 的「分区」意图：
   加大标题 + 细分隔线，不用数字。 */
.terms-step .panel-heading,
.terms-step .context-heading { padding-bottom: var(--sp-15); border-bottom: 1px solid var(--line-soft); margin-bottom: var(--sp-3); }
.terms-step .panel-heading h2,
.terms-step .context-heading h2 { font-size: var(--fs-section); font-weight: 700; letter-spacing: -.01em; color: var(--text-title); }


/* 起租日 + 租期 → 到期日 / 期数 / 首期应收。人可以核对，但改不改都随他。 */
.derived { display: flex; flex-wrap: wrap; gap: var(--sp-4); padding: var(--sp-15) var(--sp-2);
  border-top: 1px dashed var(--line); margin-bottom: var(--sp-15); }
.derived .dv i { display: block; font-style: normal; font-size: var(--fs-2xs); color: var(--text-muted); }
.derived .dv b { font-size: var(--fs-sm); font-weight: 650; color: var(--text-title); }


.create-layout { display: grid; grid-template-columns: minmax(0, 2fr) minmax(280px, 1fr); align-items: start; gap: var(--sp-2); }
.create-main { display: flex; flex-direction: column; gap: var(--sp-2); min-width: 0; }
/* .context-panel 是布局类，卡片外观交给全局 .page-card（原来在这里抄了一份，改令牌时这里不会跟着变） */
.context-panel { min-width: 0; }
.form-panel { padding: var(--sp-25); }
.panel-heading, .context-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--sp-2); margin-bottom: var(--sp-2); }
.panel-heading h2, .context-heading h2 { margin: 0; color: var(--text-title); font-size: var(--fs-section); }
.panel-heading p, .context-heading p { margin: var(--sp-05) 0 0; color: var(--text-muted); font-size: var(--fs-sm); line-height: 1.4; }
.compact-heading { align-items: center; }
.courtyard-field { width: 280px; max-width: 100%; min-width: 0; } /* token-ok: 桌面院落筛选框加宽，窄屏仍可收缩 */
.courtyard-field :deep(.compact-select) { width: 100%; min-width: 0; }
/* 步骤条：一张横条，「圆圈 + 文案 → 连接线 → 圆圈 + 文案」依次排开，线自动填满两步之间的空隙，
   并与圆圈垂直居中（以前按单元格中点绝对定位，线飘在标题文字旁边、和圆圈脱节） */
/* 卡片外观由全局 .page-card 提供，这里只写步骤条自己的布局 */
.wizard-steps { display: flex; align-items: center; margin: 0; padding: var(--sp-2) var(--sp-3); list-style: none; }
.wizard-steps li { display: flex; flex: 0 0 auto; align-items: center; min-width: 0; }
.wizard-steps li:not(:last-child) { flex: 1 1 0; }
.wizard-steps li:not(:last-child)::after { flex: 1 1 auto; min-width: var(--sp-3); height: 2px; margin: 0 var(--sp-2); border-radius: 999px; background: var(--line); content: ''; }
.wizard-steps li.done:not(:last-child)::after { background: var(--primary); }
.wizard-steps button { display: flex; align-items: center; gap: var(--sp-15); flex: 0 0 auto; padding: 0; border: 0; background: transparent; color: var(--text-muted); text-align: left; }
.wizard-steps button:not(:disabled) { cursor: pointer; }
.wizard-steps button:focus-visible { outline: 2px solid var(--primary-ink); outline-offset: 4px; border-radius: var(--radius-control); }
.step-index { display: grid; place-items: center; flex: 0 0 calc(var(--sp-3) + var(--sp-05)); width: calc(var(--sp-3) + var(--sp-05)); height: calc(var(--sp-3) + var(--sp-05)); border: 2px solid var(--border); border-radius: 50%; background: var(--card); color: var(--text-muted); font-size: var(--fs-sm); font-weight: 600; transition: background-color var(--dur-fast), border-color var(--dur-fast), box-shadow var(--dur-fast) var(--ease-out); }
.wizard-steps .done .step-index { border-color: var(--primary-ink); background: var(--primary); color: var(--on-primary); }
.wizard-steps .active .step-index { border-color: var(--primary-ink); background: var(--primary); color: var(--on-primary); box-shadow: 0 0 0 4px var(--primary-light); }
.wizard-steps .active .step-copy strong, .wizard-steps .done .step-copy strong { color: var(--text-title); }
.wizard-steps .done .step-copy small { color: var(--primary-ink); }
.step-copy { display: flex; flex-direction: column; gap: var(--sp-05); min-width: 0; }
.step-copy strong { color: var(--text-secondary); font-size: var(--fs-sm); }
.step-copy small { color: var(--text-muted); font-size: var(--fs-xs); }
.room-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--sp-1); }
.pick-room { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: baseline;
  column-gap: var(--sp-2); row-gap: var(--sp-05); padding: var(--sp-15); border: 1px solid var(--border);
  border-radius: var(--radius-control); background: var(--card); color: var(--text-body); text-align: left;
  cursor: pointer; transition: border-color var(--dur-fast) var(--ease-out), background var(--dur-fast) var(--ease-out); }
.pick-room .room-meta { grid-column: 1 / -1; }
.pick-room:hover, .pick-room.selected { border-color: var(--primary-ink); background: var(--primary-light); }
.room-no { color: var(--text-title); font-size: var(--fs-md); font-weight: 600; }
.room-price { color: var(--primary-ink); font-size: var(--fs-md); font-weight: 600; }
.room-price small { color: var(--text-muted); font-size: var(--fs-xs); font-weight: 400; }
.room-meta { color: var(--text-muted); font-size: var(--fs-xs); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.embedded-pagination { display: flex; justify-content: flex-end; margin-top: var(--sp-2); }
.field-control { width: 100%; }
.field-control button { flex: 1; }
.tenant-search { max-width: 360px; margin-bottom: var(--sp-2); }
.tenant-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--sp-15); min-height: var(--sp-6); }
.pick-tenant { display: flex; align-items: center; gap: var(--sp-1); min-width: 0; padding: var(--sp-15); border: 1px solid var(--border); border-radius: var(--radius); background: var(--card); color: var(--text-body); text-align: left; cursor: pointer; }
.pick-tenant:hover, .pick-tenant.selected { border-color: var(--primary-ink); background: var(--primary-light); }
.pick-tenant.disabled { border-color: var(--line); background: var(--fill); cursor: not-allowed; opacity: .62; }
.tenant-avatar { display: grid; place-items: center; flex: 0 0 var(--sp-3); width: var(--sp-3); height: var(--sp-3); border-radius: 50%; background: var(--primary-soft); color: var(--primary-ink); font-weight: 600; }
.tenant-copy { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-05) var(--sp-1); min-width: 0; }
.tenant-name { flex-basis: 100%; color: var(--text-title); font-weight: 600; }
.tenant-badges { display: flex; gap: var(--sp-05); }
.mini-badge { padding: var(--sp-05) var(--sp-1); border-radius: 999px; font-size: var(--fs-2xs); }
.mini-badge.danger { background: var(--danger-border); color: var(--danger); }
.mini-badge.warning { background: var(--warning-soft); color: var(--warning); }
.form-grid { gap: var(--sp-15); }
.span-two { grid-column: span 2; }
.fixed-value { display: flex; align-items: center; min-height: var(--control-height); padding: 0 var(--sp-15); border: 1px solid var(--line); border-radius: var(--radius-control); background: var(--fill); color: var(--text-body); }
.reading-note { height: auto; padding-top: var(--sp-1); padding-bottom: var(--sp-1); font-size: var(--fs-sm); line-height: 1.5; }
.upload-trigger { display: inline-flex; align-items: center; gap: var(--sp-05); min-height: var(--control-height); padding: 0 var(--sp-15); border: 1px dashed var(--primary-soft); border-radius: var(--radius-control); color: var(--primary-ink); cursor: pointer; }
.upload-trigger input { position: absolute; width: 1px; height: 1px; overflow: hidden; opacity: 0; }
.upload-icon { font-size: var(--fs-title); line-height: 1; }
.file-item { display: grid; grid-template-columns: auto minmax(0, 1fr) auto auto auto; align-items: center; gap: var(--sp-1); padding: var(--sp-1) var(--sp-15); border: 1px solid var(--line); border-radius: var(--radius-control); }
.file-name { min-width: 0; color: var(--text-title); overflow-wrap: anywhere; }
.file-size, .file-state { font-size: var(--fs-xs); }
.file-state.success { color: var(--success); }
.file-state.danger { color: var(--danger); }
.upload-hint { margin: var(--sp-1) 0 0; font-size: var(--fs-xs); }
.compact-form-panel { padding-top: var(--sp-2); padding-bottom: var(--sp-2); }
.blacklist-alert { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-1) var(--sp-15); padding: var(--sp-15) var(--sp-2); border: 1px solid var(--danger-border); border-radius: var(--radius); background: var(--danger-soft); color: var(--danger); }
.blacklist-copy { flex: 1 1 16rem; min-width: 0; }
.blacklist-error { flex-basis: 100%; margin: 0; font-size: var(--fs-xs); font-weight: 600; }
.room-courtyard { display: block; color: var(--text-muted); font-size: var(--fs-2xs); font-weight: 400; }
.alert-icon { display: grid; place-items: center; flex: 0 0 var(--sp-2); width: var(--sp-2); height: var(--sp-2); border: 1px solid currentColor; border-radius: 50%; font-weight: 700; }
.confirm-list { display: grid; grid-template-columns: 7rem minmax(0, 1fr); gap: var(--sp-15) var(--sp-2); margin: 0; }
.confirm-list dt { color: var(--text-muted); font-size: var(--fs-sm); }
.confirm-list dd { margin: 0; color: var(--text-body); font-size: var(--fs-sm); overflow-wrap: anywhere; }
.confirm-list dd.strong { color: var(--text-title); font-weight: 600; }
.confirm-list dd.warn { color: var(--warning); font-weight: 600; }
/* 金额一律绿色加粗，和文字信息一眼区分 */
.confirm-list dd.money { color: var(--success); font-weight: 700; }
.wizard-footer { display: flex; justify-content: flex-end; gap: var(--sp-1); }
.wizard-error { color: var(--danger); padding: var(--sp-15) var(--sp-2); background: var(--danger-soft); border-radius: var(--radius-control); }
/* 合同纸：签约预览是张纸，不是一张卡片。position 保持 sticky，
   让长表单滚动时摘要一直跟着——sticky 本身也是定位上下文，
   待签章照样能绝对定位在纸面上；改成 relative 会把 sticky 顶掉。 */
.confirmation-panel { position: sticky; top: var(--sp-2); padding: var(--sp-25); background: var(--paper-bg); border-color: var(--paper-line); }
.summary-section { padding: var(--sp-2) 0; border-top: 1px solid var(--line-soft); }
/* 待签章：只做视觉提示，不拦截点击 */
.confirmation-panel::after { content: '待签'; position: absolute; inset-block-end: var(--sp-3); inset-inline-end: var(--sp-3); display: grid; place-items: center; width: 44px; height: 44px; border: 1.5px solid var(--paper-line); border-radius: 50%; color: var(--paper-muted); font-size: var(--fs-xs); letter-spacing: .08em; transform: rotate(-8deg); opacity: .75; pointer-events: none; }
.summary-section:first-of-type { margin-top: var(--sp-2); }
.summary-label { display: block; margin-bottom: var(--sp-05); color: var(--paper-muted); font-size: var(--fs-xs); }
.summary-section > strong { display: block; color: var(--paper-ink); font-size: var(--fs-md); }
.summary-section dl { display: grid; grid-template-columns: auto 1fr; gap: var(--sp-05) var(--sp-2); margin: var(--sp-15) 0 0; }
.summary-section dt { color: var(--paper-muted); font-size: var(--fs-xs); }
.summary-section dd { margin: 0; color: var(--paper-ink); font-size: var(--fs-sm); }
/* 大人 / 小孩两个步进框：列窄时自动换成上下两行，框本身可收缩，不再伸出卡片 */
.headcount-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(9.5rem, 100%), 1fr)); gap: var(--sp-1); }
.deposit-total { color: var(--text-title); font-weight: 600; }
.deposit-note { margin: var(--sp-1) 0 0; color: var(--text-muted); font-size: var(--fs-xs); }

@media (max-width: 1000px) {
  .create-layout { grid-template-columns: 1fr; }
  .confirmation-panel { position: static; }
}
@media (max-width: 767px) {
  .wizard-steps { padding: var(--sp-15) var(--sp-2); }
  .wizard-steps li:not(:last-child)::after { min-width: var(--sp-15); margin: 0 var(--sp-1); }
  .wizard-steps button { gap: var(--sp-1); }
  .step-copy small { display: none; }
  .step-copy strong { font-size: var(--fs-xs); white-space: nowrap; }
  /* 窄屏只给当前步骤留标题，其余只剩圆圈，连接线才有空间；标题收成「仅读屏可见」，不丢可访问名称 */
  .wizard-steps li:not(.active) .step-copy { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
  .wizard-steps li { position: relative; }
  .form-panel, .confirmation-panel { padding: var(--sp-2); }
  .panel-heading, .compact-heading { align-items: flex-start; flex-direction: column; }
  .courtyard-field, .compact-select, .tenant-search { width: 100%; max-width: none; }
  .room-grid, .tenant-grid { grid-template-columns: 1fr; }
  .span-two { grid-column: auto; }
  .file-item { grid-template-columns: auto minmax(0, 1fr) auto; }
  .file-size, .file-state { grid-column: 2; }
  .file-item > .app-button { grid-column: 3; grid-row: 1; }
}
.upload-trigger:focus-within { outline: 2px solid var(--primary-ink); outline-offset: 3px; }
</style>
