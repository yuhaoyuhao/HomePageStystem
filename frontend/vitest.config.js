import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

// 只测纯逻辑（列表形态、枚举合并、日期与金额、HTTP 错误分支），
// 不测渲染——组件测试的维护成本对这个规模的项目不划算。
export default defineConfig({
  plugins: [vue()],
  test: {
    environment: 'jsdom',
    include: ['src/**/*.spec.js'],
    globals: false,
  },
})
