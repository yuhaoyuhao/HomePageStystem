import pluginVue from 'eslint-plugin-vue'
import globals from 'globals'
import * as Icons from '@element-plus/icons-vue'

// 图标已改为按需自动导入（见 vite.config.js 的 Components resolver），
// 白名单直接从图标库生成，避免每用一个新图标就漏一次
const ICON_PATTERNS = Object.keys(Icons).map((n) => `^${n}$`)

export default [
  {
    ignores: ['dist/**', 'node_modules/**'],
  },
  ...pluginVue.configs['flat/essential'],
  {
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      globals: {
        ...globals.browser,
        // <script setup> 编译宏，无需导入
        defineProps: 'readonly',
        defineEmits: 'readonly',
        defineModel: 'readonly',
        defineExpose: 'readonly',
        withDefaults: 'readonly',
      },
    },
    rules: {
      // 未定义标识符一律报错（含 script 中的漏导入）
      'no-undef': 'error',
      // 模板中的组件标签必须已注册：
      // el-* 为按需自动注册的 Element Plus 组件；router-view/router-link 为全局注册的
      // vue-router 组件；其余 PascalCase 为按需自动导入的 Element Plus 图标
      'vue/no-undef-components': [
        'error',
        {
          ignorePatterns: ['^el-', '^router-view$', '^router-link$', ...ICON_PATTERNS],
        },
      ],
      'vue/multi-word-component-names': 'off',
      'vue/no-unused-vars': 'warn',
    },
  },
  {
    // Node 脚本（scripts/）
    files: ['scripts/**/*.mjs'],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      globals: globals.node,
    },
  },
]
