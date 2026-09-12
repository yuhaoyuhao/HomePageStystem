import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import AutoImport from 'unplugin-auto-import/vite'
import Components from 'unplugin-vue-components/vite'
import { ElementPlusResolver } from 'unplugin-vue-components/resolvers'
import { VitePWA } from 'vite-plugin-pwa'
import * as Icons from '@element-plus/icons-vue'

const ICON_NAMES = new Set(Object.keys(Icons))

export default defineConfig({
  plugins: [
    vue(),
    // Element Plus 组件与图标按需引入：模板里写 <el-xxx /> / <House /> 自动带上对应代码与样式
    AutoImport({ resolvers: [ElementPlusResolver()] }),
    Components({
      resolvers: [
        ElementPlusResolver(),
        {
          type: 'component',
          resolve: (name) =>
            ICON_NAMES.has(name) ? { name, from: '@element-plus/icons-vue' } : null,
        },
      ],
    }),
    VitePWA({
      registerType: 'autoUpdate',
      includeAssets: ['favicon.svg', 'pwa-192.png', 'pwa-512.png', 'apple-touch-icon.png'],
      manifest: {
        name: '平房租房管理系统',
        short_name: '租房管理',
        description: '房、客、合同、账单，一屏掌握',
        lang: 'zh-CN',
        theme_color: '#4f46e5',
        background_color: '#f6f7fb',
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
    port: 5173,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8001', changeOrigin: true },
      '/uploads': { target: 'http://127.0.0.1:8001', changeOrigin: true },
    },
  },
  build: {
    chunkSizeWarningLimit: 900,
    rollupOptions: {
      output: {
        // 大依赖独立分包：长缓存 + 并行加载（element-plus 已按需引入，交给 rollup 自动分包）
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
