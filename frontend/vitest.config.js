import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'
import ui from '@nuxt/ui/vite'
import { uiOptions } from './ui.config.js'

// 业务组件使用Nuxt UI替身测试状态与请求；真实控件交互另做浏览器验证。
export default defineConfig({
  plugins: [vue(), ui({ ...uiOptions, icon: { clientBundle: false } })],
  test: {
    environment: 'jsdom',
    include: ['src/**/*.spec.js'],
    globals: false,
    setupFiles: ['src/test/setup.js'],
  },
})
