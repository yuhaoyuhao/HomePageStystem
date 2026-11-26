<template>
  <DialogPanel v-model="visible" title="搜索" description="输入房号、姓名、手机号或账单号；输页面名能直接跳过去" width="42rem">
    <UFormField label="找房间、租客、账单" name="command-query">
    <UInput ref="inputRef" v-model="query" autofocus icon="i-lucide-search" placeholder="房号 / 姓名 / 手机号 / 账单号" aria-label="找房间、租客、账单" aria-autocomplete="list"
      class="w-full" role="combobox" :aria-expanded="true" :aria-activedescendant="selectedId || undefined" aria-controls="command-results"
      @keydown="onQueryKeydown" @compositionstart="onCompositionStart" @compositionend="onCompositionEnd" />
    </UFormField>
    <div id="command-results" class="command-results" role="listbox" aria-label="可用页面">
      <div v-for="group in grouped" :key="group.name" class="command-group arrive">
        <p>{{ group.name }}</p>
        <button v-for="item in group.items" :id="item.id" :key="item.id" class="command-option" :class="{ selected: selectedId === item.id }"
          type="button" role="option" :aria-selected="selectedId === item.id" @mousemove="selectedId = item.id" @click="run(item)">
          <UIcon :name="item.icon" /><span class="command-title" v-html="highlightText(item.title, query)" /><small v-if="item.kind === 'entity'" class="command-hint">{{ item.hint }}</small><UIcon name="i-lucide-arrow-up-right" class="command-arrow" />
        </button>
      </div>
      <p v-if="searchError" class="command-status arrive">部分业务结果暂时无法加载，页面命令仍可使用</p>
      <p v-if="!results.length && !searching" class="load-state">{{ !searchable(query) ? '再多输一个字就开始找房间、租客和账单' : '没找到匹配的房间、租客、账单或页面' }}</p>
    </div>
    <!-- 「正在查找」写在页脚这一格：以前插在结果列表里，每敲一个字结果就上下跳一行 -->
    <template #footer><span class="text-muted text-12 command-footer" role="status">{{ searching ? '正在查找房间、租客和账单…' : '↑↓选择 · Enter进入 · Esc关闭' }}</span></template>
  </DialogPanel>
</template>
<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useUserStore } from '../stores/user'
import { listBills, listRooms, listTenants } from '../api'
import { NAV_GROUPS, PAGES, buildNavCommands, fuzzyMatch } from '../utils/commands'
import { highlightText } from '../utils/highlight'
import { isImeKey } from '../utils/keyboard'
import DialogPanel from './ui/DialogPanel.vue'
const router = useRouter(), userStore = useUserStore()
const visible = ref(false), query = ref(''), selectedId = ref(''), inputRef = ref(null)
const entityResults = ref([]), searching = ref(false), searchError = ref(false), composing = ref(false)
let trigger = null, pendingRun = null, searchTimer = null, searchVersion = 0
const commands = computed(() => buildNavCommands(PAGES, NAV_GROUPS, { router, userStore }))
// 一个汉字就够认人（「王」「张」）；字母数字要两位，免得一个「1」把整库翻出来
const searchable = (text) => { const q = String(text || '').trim(); return /[\u4e00-\u9fff]/.test(q) ? q.length >= 1 : q.length >= 2 }
const results = computed(() => {
  const q = query.value.trim()
  if (!q) return [...commands.value.filter(item => item.default), ...commands.value.filter(item => !item.default)]
  const navigation = commands.value.map(item => ({ item, score: fuzzyMatch(q, item.title, item.hint, item.keywords) })).filter(result => result.score > 0).sort((a,b) => b.score-a.score).map(result => result.item)
  return [...navigation, ...entityResults.value]
})
const selected = computed(() => results.value.find(item => item.id === selectedId.value) || results.value[0])
const grouped = computed(() => {
  const map = new Map()
  for (const item of results.value) { if (!map.has(item.group)) map.set(item.group, []); map.get(item.group).push(item) }
  return [...map].map(([name,items]) => ({ name,items }))
})
watch(results, items => { if (!items.some(item => item.id === selectedId.value)) selectedId.value = items[0]?.id || '' })
const pageItems = result => result.status === 'fulfilled' ? result.value?.items || [] : []
function cancelSearch() {
  clearTimeout(searchTimer)
  searchTimer = null
  ++searchVersion
  entityResults.value = []
  searching.value = false
  searchError.value = false
}
async function searchEntities(keyword, version) {
  const [rooms, tenants, bills] = await Promise.allSettled([
    listRooms({ keyword, page: 1, page_size: 5 }, { silent: true }),
    listTenants({ keyword, page: 1, page_size: 5 }, { silent: true }),
    listBills({ keyword, page: 1, page_size: 5 }, { silent: true }),
  ])
  if (version !== searchVersion || !visible.value || query.value.trim() !== keyword) return
  entityResults.value = [
    ...pageItems(rooms).map(room => ({ id: `room-${room.id}`, group: '房间', kind: 'entity', icon: 'i-lucide-house', title: room.room_no, hint: room.courtyard_name || '房间详情', run: router => router.push(`/rooms/${room.id}`) })),
    ...pageItems(tenants).map(tenant => ({ id: `tenant-${tenant.id}`, group: '租客', kind: 'entity', icon: 'i-lucide-user-round', title: tenant.name, hint: tenant.current_lease?.room_no || '租客档案', run: router => router.push({ path: '/tenants', query: { tenant_id: tenant.id } }) })),
    ...pageItems(bills).map(bill => ({ id: `bill-${bill.id}`, group: '账单', kind: 'entity', icon: 'i-lucide-wallet', title: bill.bill_no, hint: `${bill.room_no || '—'} · ${bill.period || '—'}`, run: router => router.push({ path: '/bills', query: { keyword: bill.bill_no } }) })),
  ]
  searching.value = false
  searchError.value = [rooms, tenants, bills].some(result => result.status === 'rejected')
}
function scheduleSearch() {
  cancelSearch()
  if (!visible.value) composing.value = false
  const keyword = query.value.trim()
  if (!visible.value || composing.value || !searchable(keyword)) return
  const version = searchVersion
  searching.value = true
  searchTimer = setTimeout(() => searchEntities(keyword, version), 200)
}
watch([query, visible], scheduleSearch)
function onCompositionStart() { composing.value = true; cancelSearch() }
function onCompositionEnd() { composing.value = false; scheduleSearch() }
function open() {
  if (userStore.mustChangePassword) return
  trigger = document.activeElement
  query.value = ''; selectedId.value = results.value[0]?.id || ''; visible.value = true
}
function close() { visible.value = false; cancelSearch(); nextTick(() => trigger?.focus?.()) }
function move(direction) {
  if (!results.value.length) return
  const index = results.value.findIndex(item => item.id === selectedId.value)
  selectedId.value = results.value[Math.max(0, Math.min(results.value.length - 1, index + direction))].id
  nextTick(() => document.getElementById(selectedId.value)?.scrollIntoView?.({ block: 'nearest' }))
}
function run(item) {
  if (!item) return
  close(); clearTimeout(pendingRun)
  pendingRun = setTimeout(() => { pendingRun = null; item.run(router, userStore) }, 60)
}
function onQueryKeydown(event) {
  if (composing.value || isImeKey(event)) return
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    move(event.key === 'ArrowDown' ? 1 : -1)
  } else if (event.key === 'Enter') {
    event.preventDefault()
    run(selected.value)
  }
}
function keydown(event) {
  if (isImeKey(event)) return
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); visible.value ? close() : open() }
}
onMounted(() => window.addEventListener('keydown', keydown))
onBeforeUnmount(() => { window.removeEventListener('keydown', keydown); clearTimeout(pendingRun); cancelSearch() })
defineExpose({ open, close })
</script>
<style scoped>
.command-results { margin-top: var(--sp-2); max-height: 55dvh; overflow: auto; }
.command-group > p { font-size: var(--fs-xs); color: var(--text-muted); padding: var(--sp-15) var(--sp-1) var(--sp-05); }
.command-option { display: flex; align-items: center; gap: var(--sp-15); width: 100%; border: 0; border-radius: var(--radius-control); background: transparent; padding: var(--sp-15); min-height: var(--control-height); text-align: left; color: var(--text-body); }
/* 选中高亮不过渡：按方向键时高亮要在按下那一刻就到，跟焦点环一样 */
.command-option { transition: none; }
.command-option.selected, .command-option:hover { background: var(--primary-light); color: var(--primary-ink); }
.command-title { min-width: 0; flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.command-hint { max-width: 42%; overflow: hidden; color: var(--text-muted); font-size: var(--fs-xs); text-overflow: ellipsis; white-space: nowrap; }
.command-status { padding: var(--sp-1); color: var(--text-muted); font-size: var(--fs-xs); }
.command-arrow { margin-left: auto; opacity: .6; }
</style>
