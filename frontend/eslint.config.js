import pluginVue from 'eslint-plugin-vue'
import globals from 'globals'

// Nuxt UI组件由Vite插件按需解析，本地组件必须显式导入。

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
      // U*为Nuxt UI控件，router-view与router-link由Vue Router注册。
      'vue/no-undef-components': [
        'error',
        {
          ignorePatterns: ['^U[A-Z]', '^router-view$', '^router-link$'],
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
