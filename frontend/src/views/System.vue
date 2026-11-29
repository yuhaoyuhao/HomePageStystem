<template>
  <div class="system-page">
    <PageHeader title="系统设置" description="管理账号、业务参数、日志与导入">
      <template #actions>
        <div class="system-head-note"><UIcon name="i-lucide-info" />退款、账单作废与证件原文查看仅管理员可操作。</div>
        <UButton v-if="tab === 'users'" color="primary" icon="i-lucide-plus" @click="openUserDialog()">新增用户</UButton>
      </template>
    </PageHeader>

    <SectionTabs v-model="tab" :items="tabs" label="系统设置分类" class="system-tabs" />

    <!-- 用户管理 -->
    <template v-if="tab === 'users'">
      <section class="page-card section-card">
        <div class="panel-header">
          <div><h2>用户列表</h2><p class="text-muted">共 {{ users.length }} 个用户</p></div>
          <span class="section-hint">管理员拥有全部权限；房管员可记账收款</span>
        </div>
        <LoadState :error="usersError" :loading="usersLoading" shape="table" :empty="!users.length" error-description="用户加载失败，请重试" empty-description="暂无用户" @retry="loadUsers" />
        <template v-if="!usersLoading && !usersError && users.length">
          <DataTable :rows="users" :columns="userColumns" :loading="usersLoading" empty-label="暂无用户">
            <template #username="{ row }"><span class="num fw-600">{{ row.username }}</span></template>
            <template #real_name="{ row }">{{ row.real_name }}</template>
            <template #role="{ row }"><StatusBadge :map="ROLE_STATUS" :status="row.role" /></template>
            <template #phone="{ row }"><span class="num">{{ row.phone || '—' }}</span></template>
            <template #status="{ row }">
              <div class="status-stack">
                <StatusBadge :map="USER_STATUS" :status="row.status === 1 ? 'enabled' : 'disabled'" />
                <StatusBadge v-if="row.locked" :map="USER_STATUS" status="locked" />
                <StatusBadge v-if="row.must_change_password" :map="USER_STATUS" status="must_change_password" />
              </div>
            </template>
            <template #last_login_at="{ row }"><span class="num">{{ formatDateTime(row.last_login_at) }}</span></template>
            <template #actions="{ row }">
              <div class="row-actions" @click.stop>
                <UButton color="neutral" variant="ghost" @click="openUserDialog(row)">编辑</UButton>
                <UButton color="neutral" variant="ghost" @click="resetPwd(row)">重置密码</UButton>
                <!-- 自己的账号不给停用 / 删除：后端一律拒绝（不能管理或删除自己），点了必然 400（C-19） -->
                <template v-if="!isSelf(row)">
                  <UButton v-if="row.locked" color="warning" variant="ghost" @click="unlock(row)">解除锁定</UButton>
                  <UButton v-else color="neutral" variant="ghost" :loading="togglingUserId === row.id" @click="toggleUser(row)">{{ row.status === 1 ? '停用' : '启用' }}</UButton>
                  <!-- 用过系统的账号后端不让删（ADR-0006：日志、收款记着它的 ID），按钮点了必被拒，就不摆 -->
                  <UButton v-if="row.deletable" color="error" variant="ghost" @click="removeUser(row)">删除</UButton>
                  <span v-else-if="row.deletable === false" class="text-muted self-note" title="用过系统的账号要留着对账，只能停用">只能停用</span>
                </template>
                <span v-else class="text-muted self-note">当前登录</span>
              </div>
            </template>
          </DataTable>
        </template>
      </section>

      <div class="system-bottom-grid">
        <section class="page-card summary-card">
          <div class="panel-header"><div><h2>业务参数</h2><p class="text-muted">设置与租赁相关的业务规则</p></div><UButton color="neutral" variant="outline" @click="tab = 'config'">编辑参数</UButton></div>
          <div class="summary-list">
            <div><UIcon name="i-lucide-clock-3" /><span><strong>到期提前提醒</strong><small>在合同到期前提醒</small></span><b class="num">{{ savedConfig.reminder_days }} 天</b></div>
            <div><UIcon name="i-lucide-calendar-days" /><span><strong>逾期宽限天数</strong><small>逾期后仍视为正常的宽限期</small></span><b class="num">{{ savedConfig.overdue_grace_days }} 天</b></div>
            <div><UIcon name="i-lucide-droplets" /><span><strong>每月水费单价</strong><small>大人 / 小孩分开计价</small></span><b class="num">{{ money(savedConfig.water_fee_per_adult) }} / {{ money(savedConfig.water_fee_per_child) }}</b></div>
            <div><UIcon name="i-lucide-zap" /><span><strong>新签电费押金默认</strong><small>签约页电费押金的默认值</small></span><b class="num">{{ money(savedConfig.electric_deposit_default) }}</b></div>
          </div>
        </section>
        <section class="page-card summary-card">
          <div class="panel-header"><div><h2>数据健康</h2><p class="text-muted">检查账务、房态等核心数据的一致性</p></div><StatusBadge v-if="integrity" :map="INTEGRITY_STATUS" :status="integrity.ok ? 'ok' : 'error'" /></div>
          <LoadState v-if="integrityLoading || integrityError" :error="integrityError" :loading="integrityLoading" :empty="false" error-description="数据自检失败，请重试" @retry="runIntegrity" />
          <div v-else-if="integrity" class="integrity-summary" :class="{ healthy: integrity.ok, broken: !integrity.ok }">
            <UIcon :name="integrity.ok ? 'i-lucide-circle-check' : 'i-lucide-circle-alert'" />
            <div><strong>{{ integrity.ok ? '数据状态正常' : `发现 ${integrityIssueCount} 项异常` }}</strong><span>上次自检：{{ formatDateTime(integrity.checked_at, true) }}</span><span>{{ integrity.ok ? '未发现异常数据' : '请先核对异常明细' }}</span></div>
          </div>
          <div v-else class="integrity-summary empty-copy">尚未运行自检</div>
          <div class="summary-actions"><UButton color="primary" :loading="integrityLoading" @click="recheckIntegrity">{{ integrity ? '重新自检' : '运行自检' }}</UButton><UButton v-if="integrity && !integrity.ok" color="neutral" variant="outline" trailing-icon="i-lucide-arrow-right" data-test="integrity-detail" @click="tab = 'integrity'">查看异常并处理</UButton><span class="text-muted">自检只报告，不自动修改数据。</span></div>
        </section>
        <section class="page-card summary-card">
          <div class="panel-header"><div><h2>账号与安全说明</h2><p class="text-muted">权限边界和操作留痕</p></div></div>
          <ul class="security-list">
            <li><span class="security-icon"><UIcon name="i-lucide-user-round-check" /></span><span><strong>管理员权限</strong><small>退款、账单作废与证件原文查看等敏感操作，仅管理员可用。</small></span></li>
            <li><span class="security-icon"><UIcon name="i-lucide-shield-check" /></span><span><strong>安全访问</strong><small>建议设置高强度密码并定期更换，离职或不再使用的账号请及时停用。</small></span></li>
            <li><span class="security-icon"><UIcon name="i-lucide-file-clock" /></span><span><strong>操作可追溯</strong><small>所有关键操作会记录到操作日志，便于审计与追溯。</small></span></li>
          </ul>
          <UButton color="neutral" variant="outline" @click="tab = 'logs'">查看操作日志</UButton>
        </section>
      </div>
    </template>

    <!-- 业务参数 -->
    <template v-else-if="tab === 'config'">
      <!-- 两卡并排占满宽度：这个 tab 之前只有左半边一块 720px 的卡，右半页全空，
           而同一页的表格 tab 是全宽的 —— 切一次 tab 卡片宽度就跳一次。
           「参数设置」和「批量补开」本来就是两件事，并排正好互补。 -->
      <div class="config-grid">
        <section class="page-card section-card">
          <div class="panel-header"><div><h2>业务参数</h2><p class="text-muted">修改后会立即同步到全站页面</p></div></div>
          <LoadState :error="configError" :loading="configLoading" :empty="false" error-description="业务参数加载失败，请重试" @retry="loadConfig" />
          <template v-if="!configLoading && !configError">
            <div class="form-stack">
              <UFormField label="系统名称"><UInput v-model="configForm.company_name" /></UFormField>
              <UFormField label="到期提前提醒（天）" help="合同剩余天数进入该窗口后标记为“即将到期”，并出现在工作台待办。">
                <UInputNumber v-model="configForm.reminder_days" :min="CONFIG_RANGES.reminder_days?.min ?? 1" :max="CONFIG_RANGES.reminder_days?.max ?? 365" :step="1" />
              </UFormField>
              <UFormField label="逾期宽限（天）" help="应缴日过后多少天才算逾期；填 0 表示应缴日次日仍未收齐即算逾期。">
                <UInputNumber v-model="configForm.overdue_grace_days" :min="CONFIG_RANGES.overdue_grace_days?.min ?? 0" :max="CONFIG_RANGES.overdue_grace_days?.max ?? 90" :step="1" />
              </UFormField>
              <UFormField label="大人每月水费（元）" help="抄表页按人数计水费：金额 = 大人数 × 大人单价 + 小孩数 × 小孩单价。调价只影响之后新录的水费，已录记录保留当时单价。">
                <UInputNumber v-model="configForm.water_fee_per_adult" aria-label="大人每月水费（元）" :min="MONEY_CONFIG.water_fee_per_adult?.min" :max="MONEY_CONFIG.water_fee_per_adult?.max" :step="1" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" />
              </UFormField>
              <UFormField label="小孩每月水费（元）" help="小孩由录入人判断，系统不按年龄自动区分。">
                <UInputNumber v-model="configForm.water_fee_per_child" aria-label="小孩每月水费（元）" :min="MONEY_CONFIG.water_fee_per_child?.min" :max="MONEY_CONFIG.water_fee_per_child?.max" :step="1" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" />
              </UFormField>
              <UFormField label="新签电费押金默认（元）" help="签约页电费押金默认带出该金额，可在签约时修改；填 0 表示默认不收。">
                <UInputNumber v-model="configForm.electric_deposit_default" aria-label="新签电费押金默认（元）" :min="MONEY_CONFIG.electric_deposit_default?.min" :max="MONEY_CONFIG.electric_deposit_default?.max" :step="50" :step-snapping="false" :format-options="{ minimumFractionDigits: 2, maximumFractionDigits: 2 }" />
              </UFormField>
            </div>
            <!-- 规则预览：改一个数，立刻看到它会把哪些账单/合同判成什么状态 -->
            <div class="setting-preview" role="status" aria-live="polite">
              <p class="setting-preview-title">改完会怎样</p>
              <p>合同剩余 <b class="num">{{ configForm.reminder_days }}</b> 天时标记为「即将到期」，并进入工作台待办。</p>
              <p>应缴日后第 <b class="num">{{ Number(configForm.overdue_grace_days) + 1 }}</b> 天仍未收齐，账单转为「逾期」（宽限 <b class="num">{{ configForm.overdue_grace_days }}</b> 天，宽限期内的账单不算逾期）。</p>
              <p>按现在的单价，3 位大人 + 1 位小孩每月水费 <b class="num">{{ money(Number(configForm.water_fee_per_adult) * 3 + Number(configForm.water_fee_per_child)) }}</b>。</p>
            </div>
            <div class="form-footer">
              <UButton color="primary" :loading="configSaving" :disabled="!configDirty" @click="saveConfig">{{ configDirty ? '保存参数' : '参数已保存' }}</UButton>
              <UButton v-if="configDirty" color="neutral" variant="ghost" :disabled="configSaving" @click="discardConfig">放弃修改</UButton>
              <span v-if="configDirty" class="text-muted config-dirty-note" role="status">有改动还没保存</span>
            </div>
          </template>
        </section>

        <section v-if="userStore.isAdmin" class="page-card section-card backfill-card">
          <div class="panel-header">
            <div>
              <h2>为在租合同补开电费押金</h2>
              <p class="text-muted">给仍占用房间、还没有电费押金的合同各开一张待收的电费押金单（续约链只给最新那份），金额取「新签电费押金默认」。可重复执行，已开过的不会重复开。</p>
            </div>
            <UButton color="neutral" variant="outline" icon="i-lucide-search" :loading="backfillPreviewing" :disabled="backfillRunning" @click="previewBackfill">预览</UButton>
          </div>
          <div v-if="backfillPreview" class="backfill-preview" role="status">
            <p v-if="!backfillPreview.count" class="text-muted">没有需要补开电费押金的合同。</p>
            <template v-else>
              <p>将为 <strong class="num">{{ backfillPreview.count }}</strong> 份合同各开一张 <strong class="num">{{ money(backfillPreview.amount) }}</strong> 的电费押金单（待收，应缴日为执行当天）。</p>
              <ul class="backfill-list">
                <li v-for="item in backfillPreview.leases" :key="item.lease_id"><span class="num">{{ item.lease_no }}</span><span>{{ item.room_no || '—' }}</span><span>{{ item.tenant_name || '—' }}</span></li>
              </ul>
              <div class="form-footer"><UButton color="primary" :loading="backfillRunning" :disabled="backfillPreviewing" @click="runBackfill">确认补开</UButton></div>
            </template>
          </div>
        </section>
      </div>
    </template>

    <!-- 操作日志 -->
    <template v-else-if="tab === 'logs'">
      <section class="page-card section-card">
        <div class="panel-header"><div><h2>操作日志</h2><p class="text-muted">所有关键操作均会记录并支持按时间范围查询</p></div></div>
        <div class="filter-bar log-filters">
          <UFormField label="日志模块"><USelect v-model="logModuleFilter" :items="logModuleOptions" value-key="value" @update:model-value="onLogModuleChange" /></UFormField>
          <div class="date-range"><UFormField label="开始日期"><UInput v-model="logDateStart" type="date" @change="onLogDateChange" /></UFormField><UFormField label="结束日期"><UInput v-model="logDateEnd" type="date" @change="onLogDateChange" /></UFormField></div>
        </div>
        <LoadState :error="logError" :loading="logLoading" shape="table" :empty="!logs.length" error-description="日志加载失败，请检查网络后重试" :empty-description="logFiltered ? '这个范围内没有日志' : '还没有操作日志'" @retry="loadLogs">
          <UButton v-if="logFiltered" color="neutral" variant="outline" icon="i-lucide-x" @click="clearLogFilters">清除筛选</UButton>
        </LoadState>
        <template v-if="!logLoading && !logError && logs.length">
          <DataTable :rows="logs" :columns="logColumns" :loading="logLoading" empty-label="暂无日志">
            <template #created_at="{ row }"><span class="num">{{ formatDateTime(row.created_at, true) }}</span></template>
            <template #module="{ row }"><span class="module-chip">{{ row.module }}</span></template>
            <!-- 后端翻好的一句中文（detail_text）；旧接口没有时才退回原文 -->
            <template #detail="{ row }"><span class="log-detail">{{ (row.detail_text ?? (row.detail ? JSON.stringify(row.detail) : '')) || '—' }}</span></template>
            <template #ip="{ row }"><span class="num">{{ row.ip || '—' }}</span></template>
          </DataTable>
        </template>
        <ListPagination v-model:page="logQuery.page" v-model:page-size="logQuery.page_size" :total="logTotal" @change="loadLogs" />
      </section>
    </template>

    <!-- 数据导入 -->
    <template v-else-if="tab === 'imports' && userStore.isAdmin">
      <section class="page-card section-card">
        <div class="import-help"><UIcon name="i-lucide-info" /><span>先下载模板填写，按房源 → 租客 → 合同顺序导入；预览确认无误后再正式导入，失败行会给出原因。</span></div>
        <UButton color="neutral" variant="outline" icon="i-lucide-download" class="template-button" @click="downloadTemplate">下载导入模板</UButton>
        <div class="import-grid">
          <article v-for="cfg in importKinds" :key="cfg.kind" class="import-card">
            <div class="import-card-title">{{ cfg.title }}</div>
            <div class="text-muted import-card-desc">{{ cfg.desc }}</div>
            <input :ref="el => (fileInputs[cfg.kind] = el)" type="file" accept=".xlsx" :disabled="busy[cfg.kind]" class="file-input" @change="e => onFilePicked(cfg.kind, e)" />
            <div class="actions">
              <UButton color="neutral" variant="outline" :disabled="busy[cfg.kind]" @click="fileInputs[cfg.kind]?.click()">选择文件</UButton>
              <UButton :color="hasImportPreview(cfg.kind) ? 'neutral' : 'primary'" :variant="hasImportPreview(cfg.kind) ? 'outline' : 'solid'" :disabled="!picked[cfg.kind]" :loading="busy[cfg.kind]" @click="doPreview(cfg.kind)">预览校验</UButton>
            </div>
            <div v-if="picked[cfg.kind]" class="picked-file num">{{ picked[cfg.kind].name }}</div>
            <div v-if="reports[cfg.kind]" class="import-report">
              <div class="report-summary"><StatusBadge :map="IMPORT_STATUS" :status="reports[cfg.kind].summary.failed ? 'failed' : 'ok'" />{{ reports[cfg.kind].label }}：{{ reports[cfg.kind].label === '预览校验' ? `待导入 ${reports[cfg.kind].summary.valid}` : `成功 ${reports[cfg.kind].summary.imported}` }} / 失败 {{ reports[cfg.kind].summary.failed }} / 共 {{ reports[cfg.kind].summary.total }}</div>
              <DataTable v-if="failedRows(cfg.kind).length" :rows="failedRows(cfg.kind)" :columns="failedColumns" empty-label="没有失败行">
                <template #row="{ row }"><span class="num">{{ row.row }}</span></template>
                <template #name="{ row }">{{ row.name }}</template>
                <template #errors="{ row }"><span class="error-list">{{ row.errors.map((item) => `${item.field}：${item.message}`).join('；') }}</span></template>
              </DataTable>
              <UButton v-if="hasImportPreview(cfg.kind)" color="primary" :loading="busy[cfg.kind]" class="commit-button" @click="doCommit(cfg.kind)">确认导入 {{ reports[cfg.kind].summary.valid }} 行</UButton>
            </div>
          </article>
        </div>
      </section>
    </template>

    <!-- 数据自检 -->
    <template v-else>
      <section class="page-card section-card">
        <div class="panel-header"><div><h2>数据自检</h2><p class="text-muted">检查账务、房态等核心数据的一致性，只报告不自动修改数据</p></div><UButton color="primary" icon="i-lucide-refresh-cw" :loading="integrityLoading" @click="recheckIntegrity">重新检查</UButton></div>
        <!-- 骨架只给第一次。重算一间房、重新检查时清单留在原位淡一层：几十毫秒的请求不该让整页闪一下、滚动位置归零 -->
        <LoadState :error="integrityError" :loading="integrityLoading && !integrity" :empty="false" error-description="数据自检失败，请重试" @retry="runIntegrity" />
        <div v-if="!integrityError && integrity" class="is-stale-able" :class="{ 'is-stale': integrityLoading }" :aria-busy="integrityLoading || undefined">
          <div :key="String(integrity.ok)" class="integrity-banner arrive" :class="integrity.ok ? 'healthy' : 'broken'"><UIcon :name="integrity.ok ? 'i-lucide-circle-check' : 'i-lucide-circle-alert'" /><div><strong>{{ integrity.ok ? '数据状态正常' : `发现 ${integrityIssueCount} 项异常` }}</strong><span>检查时间：{{ formatDateTime(integrity.checked_at, true) }}</span></div></div>
          <div v-if="integrityIssues.length" class="integrity-issues">
            <article v-for="issue in integrityIssues" :key="issue.key" class="integrity-issue">
              <div class="panel-header"><h3>{{ issue.title || issue.label || issue.key }}</h3><StatusBadge :map="INTEGRITY_STATUS" status="error" :label="`${issue.violations ?? issue.samples?.length ?? 0} 项`" strong /></div>
              <p v-if="issue.advice" class="text-muted">建议：{{ issue.advice }}</p>
              <!-- 重算好的那一条滑走、下面的补上来；按内容给 key，滑走的才是修好的那条，不是最后一条 -->
              <TransitionGroup v-if="issue.samples?.length" tag="ul" name="list" class="list-host" @before-leave="pinLeaving"><li v-for="(sample, index) in issue.samples" :key="issue.key + ':' + sample">
                <span>{{ sample }}</span>
                <!-- 去哪儿处理由后端按条给（targets 与 samples 一一对应）；自检只报告，改数据在对应页面做 -->
                <span class="integrity-actions">
                  <UButton v-if="canFixRoom(issue, issue.targets?.[index])" size="xs" color="primary" variant="soft" :loading="fixingRoomId === issue.targets[index].room_id" @click="fixRoom(issue.targets[index])">按合同重算房态</UButton>
                  <UButton v-if="issueLink(issue.targets?.[index])" size="xs" color="neutral" variant="outline" trailing-icon="i-lucide-arrow-right" :to="issueLink(issue.targets[index]).to">{{ issueLink(issue.targets[index]).label }}</UButton>
                </span>
              </li></TransitionGroup>
              <p v-if="issue.has_more" class="text-muted integrity-more">条数太多，这里列出前 {{ issue.samples.length }} 条，共 {{ issue.violations }} 条。</p>
            </article>
          </div>
          <div v-else class="empty-copy arrive">未发现异常数据，可以继续正常操作。</div>
        </div>
      </section>
    </template>

    <DialogPanel v-model="userVisible" :title="userForm.id ? '编辑用户' : '新增用户'" description="管理员创建的初始密码仅用于首次登录" :busy="userSaving" :dirty="userDirty" width="560px">
      <div class="form-stack">
        <UFormField label="登录名" required><UInput v-model="userForm.username" :disabled="!!userForm.id" /></UFormField>
        <UFormField label="姓名" required><UInput v-model="userForm.real_name" /></UFormField>
        <UFormField v-if="!userForm.id" label="初始密码" required><UInput v-model="userForm.password" type="password" placeholder="至少 8 位" /></UFormField>
        <UFormField label="电话"><UInput v-model="userForm.phone" /></UFormField>
        <UFormField label="角色" :description="editingSelf ? '不能修改自己的角色' : undefined"><USelect v-model="userForm.role" :items="roleOptions" value-key="value" :disabled="editingSelf" /></UFormField>
      </div>
      <template #footer>
        <UButton color="neutral" variant="outline" :disabled="userSaving" @click="userVisible = false">取消</UButton>
        <UButton color="primary" :loading="userSaving" @click="saveUser">保存</UButton>
      </template>
    </DialogPanel>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { pinLeaving } from '../utils/motion'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { listUsers, createUser, updateUser, resetUserPassword, unlockUser, deleteUser, listLogs, listLogModules, getConfig, updateConfig, downloadImportTemplate, importPreview, importCommit, getSystemInvariants, fixRoomStatus, backfillElectricDeposit } from '../api'
import { handledByRequestLayer } from '../api/request'
import { useListPage } from '../composables/useListPage'
import { useMetaStore } from '../stores/meta'
import { useUserStore } from '../stores/user'
import { notify, confirmAction, promptAction } from '../services/feedback'
import { formatDateTime, money } from '../utils/format'
import { issueLink } from '../utils/integrityLinks'
import { useFormSnapshot } from '../utils/formSnapshot'
import { registerUnsaved } from '../utils/unsaved'
import { saveBlob } from '../utils/download'
import PageHeader from '../components/ui/PageHeader.vue'
import DataTable from '../components/ui/DataTable.vue'
import DialogPanel from '../components/ui/DialogPanel.vue'
import ListPagination from '../components/ui/ListPagination.vue'
import LoadState from '../components/ui/LoadState.vue'
import StatusBadge from '../components/ui/StatusBadge.vue'
import SectionTabs from '../components/ui/SectionTabs.vue'

const meta = useMetaStore()
const userStore = useUserStore()
const route = useRoute()
const router = useRouter()
const tabs = [
  { label: '用户管理', value: 'users', icon: 'i-lucide-users' },
  { label: '业务参数', value: 'config', icon: 'i-lucide-sliders-horizontal' },
  { label: '操作日志', value: 'logs', icon: 'i-lucide-file-clock' },
  { label: '数据导入', value: 'imports', icon: 'i-lucide-file-up' },
  { label: '数据自检', value: 'integrity', icon: 'i-lucide-shield-check' },
]
// 页签进地址栏：从自检页点「查看账单」处理完按返回，回到的还是自检页；工作台也能直接链到这里
const tabFromRoute = () => {
  const value = Array.isArray(route?.query?.tab) ? route.query.tab[0] : route?.query?.tab
  return tabs.some((item) => item.value === value) ? value : 'users'
}
const shownTab = ref(tabFromRoute())
// 业务参数改了没保存就切走：先问一句，免得以为改好了
const tab = computed({
  get: () => shownTab.value,
  set: async (value) => {
    if (value === shownTab.value) return
    if (shownTab.value === 'config' && configDirty.value && !(await confirmLeaveConfig())) return
    shownTab.value = value
  },
})
watch(shownTab, (value) => {
  if (!router?.replace || tabFromRoute() === value) return
  const query = { ...(route?.query || {}) }
  if (value === 'users') delete query.tab
  else query.tab = value
  router.replace({ query }).catch(() => {})
})
watch(() => route?.query?.tab, () => {
  const next = tabFromRoute()
  if (next !== shownTab.value) shownTab.value = next
})
const ROLE_STATUS = { admin: { label: '管理员', type: 'primary' }, staff: { label: '房管员', type: 'info' } }
const USER_STATUS = {
  enabled: { label: '启用', type: 'success' }, disabled: { label: '停用', type: 'danger' },
  locked: { label: '已锁定', type: 'warning' }, must_change_password: { label: '待改密', type: 'warning' },
}
const IMPORT_STATUS = { ok: { label: '正常', type: 'success' }, failed: { label: '有失败行', type: 'warning' } }
const INTEGRITY_STATUS = { ok: { label: '正常', type: 'success' }, error: { label: '异常', type: 'danger' } }
const roleOptions = [{ label: '管理员', value: 'admin' }, { label: '房管员', value: 'staff' }]

// ---------------- 用户 ----------------
const users = ref([])
const usersLoading = ref(false)
const usersError = ref(null)
const userSaving = ref(false)
const userVisible = ref(false)
const userForm = reactive({ id: null, username: '', real_name: '', password: '', phone: '', role: 'staff' })
const { take: snapshotUser, dirty: userDirty } = useFormSnapshot(userForm)
const userColumns = [
  { key: 'username', label: '登录名', width: '132px' }, { key: 'real_name', label: '姓名', width: '132px' },
  { key: 'role', label: '角色', width: '112px' }, { key: 'phone', label: '手机', width: '148px' },
  { key: 'status', label: '账号状态', width: '180px' }, { key: 'last_login_at', label: '最近登录', width: '172px' },
  { key: 'actions', label: '操作', width: '330px', align: 'right' },
]
let usersRequestVersion = 0
const loadUsers = async () => {
  if (usersLoading.value) return
  const version = ++usersRequestVersion
  usersLoading.value = true
  usersError.value = null
  try {
    const data = await listUsers()
    if (version === usersRequestVersion) users.value = Array.isArray(data) ? data : data?.items || []
  } catch (error) {
    if (version === usersRequestVersion) usersError.value = error
  } finally {
    if (version === usersRequestVersion) usersLoading.value = false
  }
}
const openUserDialog = (row) => {
  if (userSaving.value) return
  Object.assign(userForm, row ? { id: row.id, username: row.username, real_name: row.real_name, password: '', phone: row.phone || '', role: row.role } : { id: null, username: '', real_name: '', password: '', phone: '', role: 'staff' })
  snapshotUser()
  userVisible.value = true
}
const saveUser = async () => {
  if (userSaving.value) return
  if (!userForm.username || !userForm.real_name) return notify.warning('请填写登录名和姓名')
  if (!userForm.id && userForm.password.length < 8) return notify.warning('初始密码至少 8 位')
  userSaving.value = true
  try {
    if (userForm.id) await updateUser(userForm.id, { real_name: userForm.real_name, phone: userForm.phone, ...(editingSelf.value ? {} : { role: userForm.role }) })
    else await createUser({ ...userForm })
    notify.success(userForm.id ? `已保存 ${userForm.real_name} 的账号` : `已新增账号 ${userForm.username}，首次登录要改密码`)
    userVisible.value = false
    await loadUsers()
  } finally { userSaving.value = false }
}
const isSelf = (row) => row?.id != null && row.id === userStore.user?.id
const editingSelf = computed(() => userForm.id != null && userForm.id === userStore.user?.id)
const resetPwd = async (row) => {
  const value = await promptAction(`给「${row.real_name}」设一个临时密码。把它告诉对方，对方下次登录后要改成自己的密码。`, {
    title: `重置 ${row.real_name} 的密码`, inputType: 'password', confirmLabel: '下一步',
    inputLabel: '临时密码（至少 8 位）', placeholder: '至少 8 位', inputHint: '下一步要再输一遍确认',
  })
  if (value === null) return
  if (!value || value.length < 8) return notify.warning('密码至少 8 位，没有重置')
  // 密码框是掩码，只输一次输错了只能再重置一遍：再输一次确认（C-19）
  const again = await promptAction('把刚才的临时密码再输一遍，确认没打错。', {
    title: '再输一遍临时密码', inputType: 'password', confirmLabel: '重置密码', inputLabel: '再输一遍临时密码',
  })
  if (again === null) return
  if (again !== value) return notify.warning('两次输入的密码不一致，未重置')
  await resetUserPassword(row.id, { new_password: value })
  notify.success(`已重置 ${row.real_name} 的密码，对方下次登录要改成自己的密码`)
  await loadUsers()
}
// 停用 / 启用随时能改回去：不先问「确定吗」，提示上给「撤销」
const togglingUserId = ref(null)
const toggleUser = async (row) => {
  if (togglingUserId.value !== null) return
  const next = row.status === 1 ? 0 : 1
  togglingUserId.value = row.id
  try {
    await updateUser(row.id, { status: next })
  } finally {
    togglingUserId.value = null
  }
  const undo = async () => {
    await updateUser(row.id, { status: row.status })
    notify.info(`已撤销，${row.real_name} 的账号${row.status === 1 ? '恢复启用' : '仍是停用'}`)
    await loadUsers()
  }
  notify.success(next === 1 ? `已启用 ${row.real_name} 的账号` : `已停用 ${row.real_name} 的账号，对方不能再登录`, { undo })
  await loadUsers()
}
const unlock = async (row) => { await unlockUser(row.id); notify.success(`已解除 ${row.real_name} 的登录锁定`); await loadUsers() }
const removeUser = async (row) => {
  if (!await confirmAction(`删除账号「${row.real_name}」（${row.username}）后不能恢复。确定删除吗？`, { title: '删除账号', tone: 'danger', confirmLabel: '删除', cancelLabel: '不删了' })) return
  await deleteUser(row.id)
  notify.success(`已删除账号 ${row.real_name}`)
  await loadUsers()
}

// ---------------- 业务参数 ----------------
const configForm = reactive({ company_name: '', reminder_days: 30, overdue_grace_days: 0, water_fee_per_adult: null, water_fee_per_child: null, electric_deposit_default: null })
// 已保存的那一份：用户管理页签上的摘要卡读它，不读正在编辑的表单（改了没存，摘要卡不该先变）
const savedConfig = reactive({ ...configForm })
const { take: snapshotConfig, dirty: configDirtyRaw } = useFormSnapshot(configForm)
const configDirty = computed(() => !configLoading.value && !configError.value && configDirtyRaw.value)
const markConfigSaved = () => { Object.assign(savedConfig, configForm); snapshotConfig() }
const discardConfig = () => { Object.assign(configForm, savedConfig) }
const confirmLeaveConfig = () => confirmAction('业务参数改了还没保存，离开后这些改动会丢掉。', {
  title: '参数还没保存', confirmLabel: '不保存，离开', cancelLabel: '回去保存', tone: 'warning',
})
const configLoading = ref(false)
const configError = ref(null)
const configSaving = ref(false)
const loadConfig = async () => {
  if (configLoading.value) return
  configLoading.value = true
  configError.value = null
  try {
    const cfg = await getConfig()
    configRanges.value = cfg._limits?.config_ranges || {}
    configForm.company_name = cfg.company_name?.value || ''
    configForm.reminder_days = configInt(cfg.reminder_days?.value, 30)
    configForm.overdue_grace_days = configInt(cfg.overdue_grace_days?.value, 0)
    // 金额参数：后端下发字符串（"15"、"300"）；未下发时留空，保存前要求填写
    configForm.water_fee_per_adult = configMoney(cfg.water_fee_per_adult?.value)
    configForm.water_fee_per_child = configMoney(cfg.water_fee_per_child?.value)
    configForm.electric_deposit_default = configMoney(cfg.electric_deposit_default?.value)
    markConfigSaved()
  } catch (error) { configError.value = error }
  finally { configLoading.value = false }
}
// 业务参数的合法范围由 domain/business_parameters.py 定义，通过 GET /config 下发。
// 缺少范围的旧响应仍沿用两个天数输入框原有的边界。
// 以前这里照抄一份数字，后端改范围前端不跟（C-12）。这里只留页面上的短标签。
// 库里存的是字符串，历史上可能已经是 "undefined"
const configRanges = ref({})
const rangesOf = (kind, labels) => Object.fromEntries(
  Object.entries(labels)
    .filter(([key]) => configRanges.value[key]?.kind === kind)
    .map(([key, label]) => [key, { label, min: configRanges.value[key].min, max: configRanges.value[key].max }]),
)
const CONFIG_RANGES = computed(() => rangesOf('int', { reminder_days: '到期提前提醒天数', overdue_grace_days: '逾期宽限天数' }))
const configInt = (raw, fallback) => {
  const parsed = Number(raw)
  return raw !== null && raw !== undefined && raw !== '' && Number.isInteger(parsed) ? parsed : fallback
}
// 金额参数（非法值后端回 400 config_value_invalid）
const MONEY_CONFIG = computed(() => rangesOf('money', {
  water_fee_per_adult: '大人每月水费',
  water_fee_per_child: '小孩每月水费',
  electric_deposit_default: '新签电费押金默认',
}))
const configMoney = (raw) => {
  if (raw === null || raw === undefined || raw === '') return null
  const parsed = Number(raw)
  return Number.isFinite(parsed) ? parsed : null
}
const validateConfig = () => {
  for (const [key, { label, min, max }] of Object.entries(CONFIG_RANGES.value)) {
    const value = configForm[key]
    if (value === null || value === undefined || value === '' || !Number.isInteger(Number(value))) return `请填写${label}（${min}-${max} 的整数）`
    if (Number(value) < min || Number(value) > max) return `${label}需在 ${min}-${max} 之间`
  }
  for (const [key, { label, min, max }] of Object.entries(MONEY_CONFIG.value)) {
    const value = configForm[key]
    if (value === null || value === undefined || value === '' || !Number.isFinite(Number(value))) return `请填写${label}（${min}-${max} 元）`
    if (Number(value) < min || Number(value) > max) return `${label}需在 ${min}-${max} 元之间`
    if (!/^\d+(\.\d{1,2})?$/.test(String(Number(value)))) return `${label}最多两位小数`
  }
  return null
}
const saveConfig = async () => {
  if (configSaving.value || configLoading.value || configError.value) return
  const invalid = validateConfig()
  if (invalid) return notify.warning(invalid)
  configSaving.value = true
  try {
    const saved = await updateConfig({ items: {
      company_name: configForm.company_name,
      reminder_days: String(configForm.reminder_days),
      overdue_grace_days: String(configForm.overdue_grace_days),
      water_fee_per_adult: String(Number(configForm.water_fee_per_adult)),
      water_fee_per_child: String(Number(configForm.water_fee_per_child)),
      electric_deposit_default: String(Number(configForm.electric_deposit_default)),
    } })
    markConfigSaved()
    meta.setConfig(await getConfig())
    // 后端在合同写入锁忙时仍会保存参数，只是状态稍后推进：如实告诉用户（B-19）
    if (saved?.warning) notify.warning(saved.warning)
    else notify.success('业务参数已保存，全站立即生效')
  } finally { configSaving.value = false }
}

// ---------------- 补开电费押金（仅管理员） ----------------
// 先 dry_run 预览，再二次确认执行；执行中禁止重复提交。后端幂等，重复执行不会重复开单
const backfillPreview = ref(null)
const backfillPreviewing = ref(false)
const backfillRunning = ref(false)
const previewBackfill = async () => {
  if (backfillPreviewing.value || backfillRunning.value) return
  backfillPreviewing.value = true
  try {
    backfillPreview.value = await backfillElectricDeposit(true)
  } catch {
    // 请求层已提示
  } finally {
    backfillPreviewing.value = false
  }
}
const runBackfill = async () => {
  if (backfillRunning.value || backfillPreviewing.value || !backfillPreview.value?.count) return
  const { count, amount } = backfillPreview.value
  const confirmed = await confirmAction(`将为 ${count} 份在租合同各开一张 ${money(amount)} 的电费押金单（待收）。确定执行吗？`, {
    title: '补开电费押金',
    tone: 'warning',
    confirmLabel: '确认补开',
  })
  if (!confirmed || backfillRunning.value) return
  backfillRunning.value = true
  try {
    const result = await backfillElectricDeposit(false)
    backfillPreview.value = null
    notify.success(result?.count ? `已为 ${result.count} 份合同补开电费押金单（每份 ${money(result.amount)}）` : '没有需要补开的合同，未新开单')
  } catch {
    // 请求层已提示；保留预览，便于重试
  } finally {
    backfillRunning.value = false
  }
}

// ---------------- 日志 ----------------
const { items: logs, total: logTotal, loading: logLoading, error: logError, query: logQuery, load: loadLogs, reload: reloadLogs } = useListPage(listLogs, { immediate: false, module: '', start_date: '', end_date: '' })
const logModules = ref([])
const logModuleFilter = ref('all')
const logDateStart = ref('')
const logDateEnd = ref('')
const logModuleOptions = computed(() => [{ label: '全部模块', value: 'all' }, ...logModules.value.map((module) => ({ label: module, value: module }))])
const logColumns = [
  { key: 'created_at', label: '时间', width: '188px' }, { key: 'user_name', label: '操作人', width: '112px' },
  { key: 'module', label: '模块', width: '112px' }, { key: 'action', label: '动作', width: '132px' },
  { key: 'detail', label: '详情' }, { key: 'ip', label: 'IP', width: '140px' },
]
const onLogModuleChange = (value) => { logQuery.module = value === 'all' ? '' : value; reloadLogs() }
const onLogDateChange = () => { logQuery.start_date = logDateStart.value; logQuery.end_date = logDateEnd.value; reloadLogs() }
const logFiltered = computed(() => Boolean(logQuery.module || logQuery.start_date || logQuery.end_date))
const clearLogFilters = () => {
  logModuleFilter.value = 'all'
  logDateStart.value = ''
  logDateEnd.value = ''
  Object.assign(logQuery, { module: '', start_date: '', end_date: '' })
  reloadLogs()
}

// ---------------- 数据导入 ----------------
const importKinds = [
  { kind: 'rooms', title: '① 导入房源', desc: '按院落名称匹配，找不到会报错；院内房间号查重' },
  { kind: 'tenants', title: '② 导入租客', desc: '证件号做格式与查重校验，系统内加密存储' },
  { kind: 'leases', title: '③ 导入合同', desc: '需先导入房源与租客；付款周期只支持月付，不再支持固定费用；生成押金账单并同步房态' },
]
const failedColumns = [{ key: 'row', label: '行号', width: '72px' }, { key: 'name', label: '内容', width: '120px' }, { key: 'errors', label: '原因' }]
const fileInputs = reactive({})
const picked = reactive({})
const busy = reactive({})
const reports = reactive({})
const hasImportPreview = (kind) => reports[kind]?.label === '预览校验' && reports[kind].summary.valid > 0
const selectionVersions = reactive({})
const failedRows = (kind) => (reports[kind]?.rows || []).filter((row) => row.status === 'failed')
const downloadTemplate = async () => {
  const blob = await downloadImportTemplate()
  saveBlob(new Blob([blob], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }), '导入模板.xlsx')
}
const onFilePicked = (kind, event) => {
  const file = event.target.files?.[0]
  if (file && file.size > meta.limits.importMaxMb * 1024 * 1024) { notify.warning(`文件不能超过 ${meta.limits.importMaxMb}MB，请删除示例行与空白区域后重试`); event.target.value = ''; return }
  if (file && !file.name.toLowerCase().endsWith('.xlsx')) { notify.warning('只支持 .xlsx 文件，请使用下载的导入模板'); event.target.value = ''; return }
  picked[kind] = file || null; reports[kind] = null; selectionVersions[kind] = (selectionVersions[kind] || 0) + 1; event.target.value = ''
}
const runImport = async (kind, mode) => {
  if (busy[kind] || !picked[kind]) return
  const file = picked[kind]; const version = selectionVersions[kind]
  if (mode === 'commit' && (reports[kind]?.file !== file || reports[kind]?.version !== version || reports[kind]?.label !== '预览校验')) return
  busy[kind] = true
  try {
    const data = mode === 'preview' ? await importPreview(kind, file) : await importCommit(kind, file)
    if (picked[kind] !== file || selectionVersions[kind] !== version) return
    reports[kind] = { ...data, file, version, label: mode === 'preview' ? '预览校验' : '导入完成' }
    if (mode === 'commit') { notify.success(`导入完成：成功 ${data.summary.imported} 行，失败 ${data.summary.failed} 行`); picked[kind] = null }
  } catch { /* 请求层负责显示接口错误 */ } finally { busy[kind] = false }
}
const doPreview = (kind) => runImport(kind, 'preview')
// 导入落库前再确认一次：合同导入会批量建合同、开押金单，点错了只能逐份取消（C-19）
const doCommit = async (kind) => {
  const valid = reports[kind]?.summary?.valid ?? 0
  const label = { rooms: '房源', tenants: '租客', leases: '合同' }[kind] || '数据'
  const accepted = await confirmAction(`将导入${label} ${valid} 行，导入后会直接写入系统。确定导入吗？`, {
    title: '确认导入', confirmLabel: `导入 ${valid} 行`, tone: 'warning',
  })
  if (accepted) await runImport(kind, 'commit')
}

// ---------------- 数据自检 ----------------
const integrity = ref(null)
const integrityLoading = ref(false)
const integrityError = ref(null)
const integrityIssues = computed(() => {
  const issues = Array.isArray(integrity.value?.issues) ? integrity.value.issues : Array.isArray(integrity.value?.checks) ? integrity.value.checks : []
  return issues.filter((issue) => issue.ok === false || (Number(issue.violations) > 0))
})
const integrityIssueCount = computed(() => integrityIssues.value.reduce((sum, issue) => sum + (Number(issue.violations) || 1), 0))
const runIntegrity = async () => {
  if (integrityLoading.value) return
  integrityLoading.value = true; integrityError.value = null
  try {
    const data = await getSystemInvariants()
    await loadAllSamples(data)
    integrity.value = data
  } catch (error) { integrityError.value = error }
  finally { integrityLoading.value = false }
}
// 明细要列全：总览接口每项只带前 20 条，还有更多的那几项按 check_key 逐页取完再显示。
// 单项查询不写告警、不动工作台缓存（后端只认全量那一次）。封顶 5000 条，真到这个量先处理根因
const SAMPLE_PAGE_SIZE = 100
const SAMPLE_PAGE_LIMIT = 50
const loadAllSamples = async (data) => {
  for (const check of data?.checks || []) {
    if (!check.has_more) continue
    const samples = []
    const targets = []
    for (let page = 1; page <= SAMPLE_PAGE_LIMIT; page += 1) {
      const part = (await getSystemInvariants({ check_key: check.key, page, page_size: SAMPLE_PAGE_SIZE }))?.checks?.[0]
      if (!part?.samples?.length) break
      samples.push(...part.samples)
      targets.push(...(part.targets || part.samples.map(() => null)))
      if (!part.has_more) break
    }
    if (samples.length <= check.samples.length) continue
    Object.assign(check, { samples, targets, has_more: samples.length < Number(check.violations) })
  }
}
// 直接处理：只有房态这一项可以——房态本来就由合同派生，重算没有要人判断的地方。
// 其余各项都涉及钱和收退款流水，只给跳转，由人到对应页面核对后处理
const fixingRoomId = ref(null)
const canFixRoom = (issue, target) => issue.key === 'room_status' && target?.type === 'room' && Boolean(target.room_id)
// 不再先问「确定吗」：重算只是让房态回到合同说的样子（维修中、停用不会被覆盖），没有要人判断的地方
const fixRoom = async (target) => {
  if (fixingRoomId.value !== null) return
  fixingRoomId.value = target.room_id
  try {
    const result = await fixRoomStatus(target.room_id)
    notify.success(result?.changed ? `房间 ${result.room_no} 的状态已按合同重算` : `房间 ${result?.room_no || ''} 的状态已与合同一致，没有改动`)
    await runIntegrity()
  } catch (error) {
    if (!handledByRequestLayer(error)) notify.error(error?.message || '重算失败，请重试')
  } finally { fixingRoomId.value = null }
}
// 一条异常去哪儿处理：拼地址的规则在 utils/integrityLinks（工作台的异常提醒用同一份）
// 手动点「重新自检 / 重新检查」：自检通常几十毫秒就回来，数据正常时前后两次的结论一字不差，
// 页面看起来像没点着。跑完说一声结论；进页面时自动跑的那一次不提示
const recheckIntegrity = async () => {
  if (integrityLoading.value) return
  await runIntegrity()
  if (integrityError.value || !integrity.value) return
  if (integrity.value.ok) notify.success('自检完成，未发现异常数据')
  else notify.warning(`自检完成，发现 ${integrityIssueCount.value} 项异常`)
}
watch(shownTab, (value) => { if (value === 'integrity' && !integrity.value && !integrityLoading.value) runIntegrity() })

// 参数改了没存：离开页面、刷新、版本更新前都问一句（与抄表页同一套）
const unregisterUnsaved = registerUnsaved(() => configDirty.value)
onBeforeUnmount(() => unregisterUnsaved())
onBeforeRouteLeave(async () => (configDirty.value ? confirmLeaveConfig() : true))

onMounted(async () => {
  loadUsers(); loadConfig(); loadLogs(); runIntegrity()
  try { logModules.value = await listLogModules() } catch { logModules.value = [] }
})
</script>

<style scoped>
.setting-preview { margin-top: var(--sp-2); padding: var(--sp-15) var(--sp-2); border-radius: var(--radius-control); background: var(--fill); font-size: var(--fs-xs); line-height: 1.75; color: var(--text-secondary); }
.setting-preview-title { margin-bottom: var(--sp-05); font-weight: 650; color: var(--text-title); }
.setting-preview b { color: var(--text-title); font-weight: 650; }

.system-tabs { margin-bottom: var(--sp-2); }
.system-head-note { display: inline-flex; align-items: center; gap: var(--sp-05); border: 1px solid var(--border); border-radius: var(--radius-control); padding: var(--sp-1) var(--sp-15); color: var(--text-muted); font-size: var(--fs-xs); }
.section-card { min-width: 0; }
/* 「参数设置」和「批量补开」两卡并排，宽度由网格决定，不再单独限宽 */
.config-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--sp-2); align-items: start; }
.backfill-card { margin-top: var(--sp-2); }
.backfill-preview { display: grid; gap: var(--sp-1); }
.backfill-preview p { margin: 0; }
.backfill-list { display: grid; gap: 0; max-height: 18rem; margin: 0; padding: 0; overflow-y: auto; border: 1px solid var(--line); border-radius: var(--radius-control); list-style: none; }
.backfill-list li { display: grid; grid-template-columns: minmax(0, 1.4fr) minmax(0, 1fr) minmax(0, 1fr); gap: var(--sp-1); padding: var(--sp-1) var(--sp-15); border-bottom: 1px solid var(--line-soft); font-size: var(--fs-sm); }
.backfill-list li:last-child { border-bottom: 0; }
.panel-header { align-items: flex-start; }
.panel-header h3 { margin: 0; color: var(--text-title); font-size: var(--fs-md); }
.section-hint { color: var(--text-muted); font-size: var(--fs-sm); }
.status-stack { display: flex; flex-wrap: wrap; gap: var(--sp-05); }
.row-actions { display: inline-flex; align-items: center; justify-content: flex-end; gap: var(--sp-05); flex-wrap: wrap; }
.empty-copy { padding: var(--sp-4) 0; color: var(--text-muted); text-align: center; }
.system-bottom-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--sp-2); margin-top: var(--sp-2); }
.summary-card { min-width: 0; }
.summary-list { border: 1px solid var(--line-soft); border-radius: var(--radius-control); overflow: hidden; }
.summary-list > div { display: flex; align-items: center; gap: var(--sp-1); border-bottom: 1px solid var(--line-soft); padding: var(--sp-15); }
.summary-list > div:last-child { border-bottom: 0; }
.summary-list svg { color: var(--primary-ink); }
.summary-list span { display: grid; gap: var(--sp-05); flex: 1; }
.summary-list strong { color: var(--text-body); font-size: var(--fs-sm); }
.summary-list small { color: var(--text-muted); font-size: var(--fs-xs); }
.summary-list b { color: var(--text-title); font-size: var(--fs-md); }
.summary-actions { display: flex; align-items: center; gap: var(--sp-1); margin-top: var(--sp-2); }
.security-list { display: grid; gap: var(--sp-15); margin: 0 0 var(--sp-2); padding: 0; list-style: none; }
.security-list li { display: flex; align-items: flex-start; gap: var(--sp-1); }
.security-icon { display: inline-flex; width: 32px; height: 32px; flex-shrink: 0; align-items: center; justify-content: center; border-radius: 50%; background: var(--primary-light); color: var(--primary-ink); }
.security-list li > span:last-child { display: grid; gap: var(--sp-05); }
.security-list strong { color: var(--text-body); font-size: var(--fs-sm); }
.security-list small { color: var(--text-muted); font-size: var(--fs-xs); line-height: 1.5; }
.integrity-summary { display: flex; min-height: 92px; align-items: center; gap: var(--sp-1); border-radius: var(--radius-control); padding: var(--sp-2); }
.integrity-summary.healthy, .integrity-banner.healthy { background: var(--success-soft); color: var(--success); }
.integrity-summary.broken, .integrity-banner.broken { background: var(--danger-soft); color: var(--danger); }
.integrity-summary > svg { width: 36px; height: 36px; }
.integrity-summary div { display: grid; gap: var(--sp-05); }
.integrity-summary strong { color: currentColor; font-size: var(--fs-title); }
.integrity-summary span { color: var(--text-muted); font-size: var(--fs-sm); }
.form-footer { display: flex; align-items: center; gap: var(--sp-1); flex-wrap: wrap; margin-top: var(--sp-3); }
.config-dirty-note { font-size: var(--fs-xs); }
.log-filters { display: flex; align-items: flex-end; flex-wrap: wrap; margin-bottom: var(--sp-2); }
.log-filters > :deep(*) { min-width: 180px; }
.date-range { display: flex; align-items: flex-end; gap: var(--sp-1); }
.date-range > * { width: var(--period-control-width); max-width: 100%; min-width: 0; }
.date-range :deep(.app-input-root) { width: 100%; }
.module-chip { display: inline-flex; border-radius: 999px; background: var(--primary-light); padding: var(--sp-05) var(--sp-1); color: var(--primary-ink); font-size: var(--fs-xs); }
.log-detail { display: block; max-width: 420px; overflow-wrap: anywhere; white-space: normal; }
.import-help { display: flex; align-items: flex-start; gap: var(--sp-1); border: 1px solid var(--info-border); border-radius: var(--radius-control); background: var(--info-soft); padding: var(--sp-15); color: var(--text-secondary); font-size: var(--fs-sm); line-height: 1.5; }
.template-button { margin-top: var(--sp-2); }
.import-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--sp-2); margin-top: var(--sp-2); }
.import-card { min-width: 0; border: 1px solid var(--line); border-radius: var(--radius); background: var(--card); padding: var(--sp-2); box-shadow: var(--shadow-card); }
.import-card-title { color: var(--text-title); font-size: var(--fs-md); font-weight: 700; }
.import-card-desc { min-height: 44px; margin: var(--sp-1) 0 var(--sp-2); font-size: var(--fs-sm); line-height: 1.5; }
.file-input { display: none; }
.picked-file { margin-top: var(--sp-1); color: var(--text-secondary); font-size: var(--fs-xs); overflow-wrap: anywhere; }
.import-report { margin-top: var(--sp-2); border-top: 1px solid var(--line-soft); padding-top: var(--sp-15); }
.report-summary { display: flex; align-items: center; gap: var(--sp-1); flex-wrap: wrap; color: var(--text-secondary); font-size: var(--fs-xs); }
.commit-button { margin-top: var(--sp-1); }
.error-list { color: var(--danger); font-size: var(--fs-xs); white-space: normal; }
.integrity-banner { display: flex; align-items: center; gap: var(--sp-2); border-radius: var(--radius); padding: var(--sp-2); }
.integrity-banner > svg { width: 42px; height: 42px; }
.integrity-banner div { display: grid; gap: var(--sp-05); }
.integrity-banner strong { font-size: var(--fs-title); }
.integrity-banner span { color: var(--text-muted); font-size: var(--fs-sm); }
.integrity-issues { display: grid; gap: var(--sp-1); margin-top: var(--sp-2); }
.integrity-issue { border: 1px solid var(--danger-border); border-radius: var(--radius-control); padding: var(--sp-15); }
.integrity-issue p { margin: 0 0 var(--sp-1); }
.integrity-issue ul { display: grid; gap: var(--sp-05); margin: 0; padding: 0; list-style: none; color: var(--text-secondary); font-size: var(--fs-sm); }
/* 一行一条：说明在左、去处理的按钮在右；说明太长时换行，按钮不被挤走 */
.integrity-issue li { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-15); padding: var(--sp-05) 0; border-top: 1px solid var(--line); }
.integrity-issue li > span { min-width: 0; overflow-wrap: anywhere; }
.integrity-actions { display: flex; flex-shrink: 0; gap: var(--sp-1); }
.integrity-more { margin: var(--sp-1) 0 0; font-size: var(--fs-xs); }
.summary-actions { flex-wrap: wrap; }

@media (max-width: 1100px) { .system-bottom-grid { grid-template-columns: 1fr; } .import-grid { grid-template-columns: 1fr; } .config-grid { grid-template-columns: 1fr; } }
@media (max-width: 767px) { .system-head-note { display: none; } .panel-header { flex-direction: column; } .log-filters, .date-range { align-items: stretch; flex-direction: column; } .date-range { width: 100%; } .date-range :deep(input) { width: 100%; } }
</style>
