import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

// 纯逻辑（列表形态、枚举合并、日期与金额、HTTP 错误分支）全测；
// 组件只测资金相关的（PaymentDrawer / CheckoutDialog）——钱进钱出的最后一道闸，
// 断言用全局注册的插槽替身摸到，不真渲染 Element Plus。
export default defineConfig({
  plugins: [vue()],
  test: {
    environment: 'jsdom',
    include: ['src/**/*.spec.js'],
    globals: false,
  },
})
