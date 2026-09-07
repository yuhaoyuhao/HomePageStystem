// 临时配置：预览用，代理指向 8002 演示后端
import { defineConfig, mergeConfig } from 'vite'
import base from './vite.config.js'

export default mergeConfig(base.default ?? base, defineConfig({
  server: {
    port: 5174,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8002', changeOrigin: true },
      '/uploads': { target: 'http://127.0.0.1:8002', changeOrigin: true },
    },
  },
}))
