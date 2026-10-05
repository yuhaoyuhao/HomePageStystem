<template>
  <UApp :locale="zh_cn" :toaster="{ position: 'top-right', duration: 5000 }">
    <router-view />
    <FeedbackHost />
  </UApp>
</template>
<script setup>
import { zh_cn } from '@nuxt/ui/locale'
import { useAppStore } from './stores/app'
import FeedbackHost from './components/ui/FeedbackHost.vue'
useAppStore()
</script>
