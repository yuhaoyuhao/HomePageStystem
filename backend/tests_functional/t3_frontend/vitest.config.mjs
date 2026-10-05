import { defineConfig } from '../../../frontend/node_modules/vitest/dist/config.js'
export default defineConfig({
  test: { environment: 'node', globals: true, include: ['*.spec.js'], cache: false },
  server: { fs: { strict: false } },
})
