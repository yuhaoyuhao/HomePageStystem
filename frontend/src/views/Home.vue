<template>
  <SimpleHome v-if="appStore.simpleHome" />
  <Dashboard v-else />
</template>
<script setup>
// 首页按「简洁首页」开关二选一：简洁版不加载工作台的图表与明细表
import { useAppStore } from '../stores/app'
import Dashboard from './Dashboard.vue'
import SimpleHome from './SimpleHome.vue'

const appStore = useAppStore()
</script>
