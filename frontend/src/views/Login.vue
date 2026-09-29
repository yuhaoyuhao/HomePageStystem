<template>
  <div class="login-page">
    <div class="deco deco-1"></div>
    <div class="deco deco-2"></div>
    <div class="deco deco-3"></div>

    <div class="login-card">
      <div class="brand">
        <div class="brand-icon"><el-icon :size="30"><House /></el-icon></div>
        <h1>平房租房管理系统</h1>
        <p>房 · 客 · 合同 · 账单，一屏掌握</p>
      </div>
      <el-form :model="form" size="large" @keyup.enter="submit">
        <el-form-item>
          <el-input v-model="form.username" placeholder="用户名" :prefix-icon="User" autocomplete="username" />
        </el-form-item>
        <el-form-item>
          <el-input v-model="form.password" type="password" show-password placeholder="密码" :prefix-icon="Lock" autocomplete="current-password" />
        </el-form-item>
        <el-button type="primary" class="login-btn" size="large" :loading="loading" @click="submit">
          登 录
        </el-button>
        <div class="hint">初始账号 admin / admin123，首次登录会要求修改密码</div>
      </el-form>
    </div>
  </div>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { User, Lock } from '@element-plus/icons-vue'
import { login } from '../api'
import { useUserStore } from '../stores/user'

const router = useRouter()
const userStore = useUserStore()
const loading = ref(false)
const form = reactive({ username: 'admin', password: '' })

const submit = async () => {
  if (!form.username || !form.password) return ElMessage.warning('请输入用户名和密码')
  loading.value = true
  try {
    const data = await login({ username: form.username, password: form.password })
    userStore.setAuth(data.access_token, data.user, data.refresh_token)
    if (data.user.must_change_password) {
      ElMessage.warning('首次登录，请先修改初始密码')
    } else {
      ElMessage.success(`欢迎回来，${data.user.real_name}`)
    }
    router.push('/dashboard')
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
/* 登录页刻意不走主题令牌：它是品牌页，深色渐变底 + 白卡片自成一套，
   在明暗两种系统主题下都长这样。DESIGN.md 禁止的是业务页面里的大面积渐变。
   配色因此是页面私有的固定调色板（--lg-*），不走主题令牌；
   字号仍然接 --fs-* 四档。 */
.login-page {
  --lg-grad-1: #1e1b4b;
  --lg-grad-2: #312e81;
  --lg-grad-3: #4f46e5;      /* = --primary，换品牌时与 --lg-brand 一起改 */
  --lg-brand: #4f46e5;
  --lg-brand-2: #8b5cf6;
  --lg-on-brand: #ffffff;
  --lg-deco: #ffffff;        /* 背景装饰圆 */
  --lg-card-bg: rgba(255, 255, 255, 0.97);
  --lg-card-shadow: 0 24px 60px rgba(15, 23, 42, 0.45);
  --lg-icon-shadow: 0 10px 24px rgba(79, 70, 229, 0.4);

  height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: linear-gradient(135deg, var(--lg-grad-1) 0%, var(--lg-grad-2) 45%, var(--lg-grad-3) 100%);
  position: relative;
  overflow: hidden;
}
.deco {
  position: absolute;
  border-radius: 50%;
  filter: blur(2px);
  opacity: 0.14;
  background: var(--lg-deco);
}
.deco-1 { width: 420px; height: 420px; top: -140px; left: -120px; }
.deco-2 { width: 300px; height: 300px; bottom: -100px; right: -60px; }
.deco-3 { width: 140px; height: 140px; bottom: 120px; left: 18%; opacity: 0.08; }

.login-card {
  width: 400px;
  background: var(--lg-card-bg);
  border-radius: 20px;
  padding: 42px 38px 30px;
  box-shadow: var(--lg-card-shadow);
  z-index: 1;
}
.brand { text-align: center; margin-bottom: 26px; }
.brand-icon {
  width: 62px; height: 62px;
  margin: 0 auto 14px;
  border-radius: 18px;
  display: flex; align-items: center; justify-content: center;
  color: var(--lg-on-brand);
  background: linear-gradient(135deg, var(--lg-brand), var(--lg-brand-2));
  box-shadow: var(--lg-icon-shadow);
}
.brand h1 { font-size: var(--fs-title); color: var(--text-title); margin: 0 0 6px; letter-spacing: 1px; }
.brand p { margin: 0; color: var(--text-muted); font-size:var(--fs-sm); }

.login-btn { width: 100%; margin-top: 6px; font-size:var(--fs-md); letter-spacing: 6px; }
.hint { text-align: center; margin-top: 14px; color: var(--text-muted); font-size:var(--fs-xs); }
</style>
