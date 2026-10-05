import { defineConfig } from 'vite'
import { env } from 'node:process'
import vue from '@vitejs/plugin-vue'
import ui from '@nuxt/ui/vite'
import { VitePWA } from 'vite-plugin-pwa'
import { uiOptions } from './ui.config.js'

export default defineConfig({
  plugins: [
    vue(),
    ui(uiOptions),
    VitePWA({
      // prompt 而非 autoUpdate：autoUpdate 的新 SW 会立刻 skipWaiting + 清掉旧 precache，
      // 但不会刷新页面。用户不手动刷新就点进没访问过的页面 → 懒加载 chunk 已从缓存删除
      // → 被 nginx 的 try_files 兜成 index.html → 动态 import 失败 → 弹「页面加载失败」。
      // prompt 让新 SW 停在 waiting，当前页面继续用旧缓存正常工作，由用户在合适时机刷新。
      registerType: 'prompt',
      includeAssets: ['favicon.svg', 'pwa-192.png', 'pwa-512.png', 'apple-touch-icon.png'],
      manifest: {
        name: '院落经营台',
        short_name: '院落经营台',
        description: '房、客、合同、账单，一屏掌握',
        lang: 'zh-CN',
        theme_color: '#0b596a',
        background_color: '#f5f6f4',
        display: 'standalone',
        // PNG 是 Android/iOS 安装提示的硬要求（192/512），SVG 只有桌面浏览器认；
        // 图标主体都在 maskable 安全区内，同一份可直接当遮罩图标用
        icons: [
          { src: 'pwa-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
          { src: 'pwa-512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
          { src: 'pwa-192.png', sizes: '192x192', type: 'image/png', purpose: 'maskable' },
          { src: 'pwa-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
          { src: 'favicon.svg', sizes: 'any', type: 'image/svg+xml', purpose: 'any' },
        ],
      },
      workbox: {
        globPatterns: ['**/*.{js,css,html,svg,png,woff2}'],
        navigateFallbackDenylist: [/^\/api\//, /^\/uploads\//],
      },
    }),
  ],
  server: {
    // 5175 而非 5173：本机 5173 常被其它项目占用，抢端口会把别人的 vite 杀掉。
    // strictPort 让端口被占时直接报错，而不是悄悄跳到 5174 —— 静默换端口最坑，
    // 你以为在改前端，浏览器其实连的是另一个项目。
    port: 5175,
    strictPort: true,
    host: '127.0.0.1',
    proxy: {
      '/api': { target: env.VITE_API_TARGET || 'http://127.0.0.1:8001', changeOrigin: true },
      '/uploads': { target: env.VITE_API_TARGET || 'http://127.0.0.1:8001', changeOrigin: true },
    },
  },
  build: {
    chunkSizeWarningLimit: 900,
    rollupOptions: {
      output: {
        // 路由与图表按需加载，界面组件由Nuxt UI Vite插件解析。
        manualChunks: {
          echarts: ['echarts'],
          vendor: ['vue', 'vue-router', 'pinia', 'axios'],
        },
      },
    },
  },
  esbuild: {
    // 生产构建去掉调试输出（保留 console.error/warn 用于错误兜底）
    pure: ['console.log', 'console.debug'],
  },
})
