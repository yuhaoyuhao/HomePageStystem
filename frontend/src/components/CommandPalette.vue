<template>
  <DialogPanel v-model="visible" title="搜索页面与命令" description="输入页面或功能名称快速跳转；查找具体房间、租客或账单请到对应列表页搜索" width="42rem">
    <UFormField label="搜索页面与命令" name="command-query">
    <UInput ref="inputRef" v-model="query" autofocus icon="i-lucide-search" placeholder="搜索页面、功能或关键词" aria-label="搜索页面与命令" aria-autocomplete="list"
      class="w-full" role="combobox" :aria-expanded="true" :aria-activedescendant="selectedId || undefined" aria-controls="command-results"
      @keydown.down.prevent="move(1)" @keydown.up.prevent="move(-1)" @keydown.enter.prevent="run(selected)" />
    </UFormField>
    <div id="command-results" class="command-results" role="listbox" aria-label="可用页面">
      <div v-for="group in grouped" :key="group.name" class="command-group">
        <p>{{ group.name }}</p>
        <button v-for="item in group.items" :id="item.id" :key="item.id" class="command-option" :class="{ selected: selectedId === item.id }"
          type="button" role="option" :aria-selected="selectedId === item.id" @mousemove="selectedId = item.id" @click="run(item)">
          <UIcon :name="item.icon" /><span v-html="highlightText(item.title, query)" /><UIcon name="i-lucide-arrow-up-right" class="command-arrow" />
        </button>
      </div>
      <p v-if="!results.length" class="load-state">没有匹配的页面，请换个关键词</p>
    </div>
    <template #footer><span class="text-muted text-12">↑↓选择 · Enter进入 · Esc关闭</span></template>
  </DialogPanel>
</template>
<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useUserStore } from '../stores/user'
import { NAV_GROUPS, PAGES, buildNavCommands, fuzzyMatch } from '../utils/commands'
import { highlightText } from '../utils/highlight'
import DialogPanel from './ui/DialogPanel.vue'
const router = useRouter(), userStore = useUserStore()
const visible = ref(false), query = ref(''), selectedId = ref(''), inputRef = ref(null)
let trigger = null, pendingRun = null
const commands = computed(() => buildNavCommands(PAGES, NAV_GROUPS, { router, userStore }))
const results = computed(() => {
  const q = query.value.trim()
  if (!q) return [...commands.value.filter(item => item.default), ...commands.value.filter(item => !item.default)]
  return commands.value.map(item => ({ item, score: fuzzyMatch(q, item.title, item.hint, item.keywords) })).filter(result => result.score > 0).sort((a,b) => b.score-a.score).map(result => result.item)
})
const selected = computed(() => results.value.find(item => item.id === selectedId.value) || results.value[0])
const grouped = computed(() => {
  const map = new Map()
  for (const item of results.value) { if (!map.has(item.group)) map.set(item.group, []); map.get(item.group).push(item) }
  return [...map].map(([name,items]) => ({ name,items }))
})
watch(results, items => { if (!items.some(item => item.id === selectedId.value)) selectedId.value = items[0]?.id || '' })
function open() {
  if (userStore.mustChangePassword) return
  trigger = document.activeElement
  query.value = ''; selectedId.value = results.value[0]?.id || ''; visible.value = true
}
function close() { visible.value = false; nextTick(() => trigger?.focus?.()) }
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
function keydown(event) {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); visible.value ? close() : open() }
}
onMounted(() => window.addEventListener('keydown', keydown))
onBeforeUnmount(() => { window.removeEventListener('keydown', keydown); clearTimeout(pendingRun) })
defineExpose({ open, close })
</script>
<style scoped>
.command-results { margin-top: var(--sp-2); max-height: 55dvh; overflow: auto; }
.command-group > p { font-size: var(--fs-xs); color: var(--text-muted); padding: var(--sp-15) var(--sp-1) var(--sp-05); }
.command-option { display: flex; align-items: center; gap: var(--sp-15); width: 100%; border: 0; border-radius: var(--radius-control); background: transparent; padding: var(--sp-15); min-height: var(--control-height); text-align: left; color: var(--text-body); }
.command-option.selected, .command-option:hover { background: var(--primary-light); color: var(--primary); }
.command-arrow { margin-left: auto; opacity: .6; }
</style>
