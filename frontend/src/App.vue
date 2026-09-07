<template>
  <el-config-provider :locale="zhCn" :size="appStore.epSize">
    <router-view />
  </el-config-provider>
</template>

<script setup>
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { useAppStore } from './stores/app'

// 字号档位联动 Element Plus 组件尺寸：大字/特大档按钮、输入框、下拉统一升级为 large
const appStore = useAppStore()
</script>
