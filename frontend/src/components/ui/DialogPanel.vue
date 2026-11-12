<template>
  <component :is="drawer ? USlideover : UModal" v-model:open="open" :title="title" :description="description || undefined"
    v-bind="drawer ? { side } : {}"
    :dismissible="closable && !busy" :close="closable && !busy" :content="{ style: { '--dialog-width': width } }"
    :ui="{ content: drawer ? 'app-drawer' : 'app-modal', header: 'overlay-header', body: 'overlay-body', footer: 'overlay-footer', title: 'overlay-title', description: 'overlay-description' }">
    <template #body><slot /></template>
    <template v-if="$slots.footer" #footer><slot name="footer" /></template>
  </component>
</template>
<script setup>
import { computed } from 'vue'
import UModal from '@nuxt/ui/components/Modal.vue'
import USlideover from '@nuxt/ui/components/Slideover.vue'
const props = defineProps({
  modelValue: Boolean, title: { type: String, required: true }, description: { type: String, default: '' },
  drawer: Boolean, width: { type: String, default: '36rem' }, busy: Boolean, closable: { type: Boolean, default: true },
  side: { type: String, default: 'right' },
})
const emit = defineEmits(['update:modelValue'])
const open = computed({ get: () => props.modelValue, set: value => { if (!value && props.busy) return; emit('update:modelValue', value) } })
</script>
