<template>
  <div class="login-page">
    <div class="login-card">
      <div class="login-card__brand">
        <svg class="login-card__logo" viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <rect width="40" height="40" rx="10" fill="var(--ea-primary)"/>
          <path d="M12 20L18 26L28 14" stroke="white" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
        <h1>EduAgent</h1>
      </div>
      <p class="login-card__subtitle">
        登录你的学习账户
      </p>

      <el-form
        :model="form"
        label-position="top"
        class="login-form"
        @submit.prevent="handleLogin"
      >
        <el-form-item label="账号">
          <el-input
            v-model="form.account"
            placeholder="请输入用户名 / 邮箱 / 手机号"
            :prefix-icon="User"
          />
        </el-form-item>
        <el-form-item label="密码">
          <el-input
            v-model="form.password"
            placeholder="请输入密码"
            type="password"
            show-password
            :prefix-icon="Lock"
          />
        </el-form-item>
        <el-form-item>
          <el-button
            type="primary"
            class="login-btn"
            :loading="loading"
            native-type="submit"
            block
            round
          >
            登录
          </el-button>
        </el-form-item>
      </el-form>

      <div class="login-card__footer">
        <span class="login-card__footer-text">还没有账户？</span>
        <el-button
          link
          type="primary"
          @click="goRegister"
        >
          立即注册
        </el-button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { User, Lock } from '@element-plus/icons-vue'
import { authApi } from '@/api/auth'
import { useUserStore } from '@/stores/user'

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()

const loading = ref(false)

const form = reactive({
  account: '',
  password: '',
})

function getRedirectPath() {
  const redirect = route.query.redirect
  if (typeof redirect !== 'string' || !redirect) return '/'
  if (!redirect.startsWith('/') || redirect.startsWith('/admin')) return '/'
  if (redirect === '/login' || redirect === '/register') return '/'
  return redirect
}

function getErrorMessage(error: unknown) {
  const message = error instanceof Error ? error.message.trim() : ''
  if (message.toLowerCase() === 'invalid account or password') {
    return '账号或密码有误，请重新输入'
  }
  return message || '登录失败，请稍后重试'
}

const handleLogin = async () => {
  const account = form.account.trim()
  if (!account || !form.password) return

  loading.value = true

  try {
    const result = await authApi.login({
      account,
      password: form.password,
    })

    if (route.path === '/admin/login' && result.user.role !== 'admin') {
      ElMessage.error('无管理员权限')
      return
    }

    userStore.setLoginState(result.access_token, { ...result.user }, result.token_type)

    if (result.user.role === 'admin') {
      await router.replace('/admin/dashboard')
      return
    }

    if (result.need_profile_questionnaire) {
      await router.replace({
        path: '/questionnaire',
        query: { redirect: getRedirectPath() },
      })
      return
    }

    await router.replace(getRedirectPath())
  } catch (error) {
    ElMessage.error(getErrorMessage(error))
  } finally {
    loading.value = false
  }
}

const goRegister = () => {
  router.push('/register')
}
</script>

<style scoped lang="scss">
.login-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: linear-gradient(135deg, #f0f5ff 0%, #fafbff 50%, #f0f5ff 100%);
  padding: 20px;
}

.login-card {
  width: 420px;
  max-width: 100%;
  padding: 48px 40px 40px;
  text-align: center;
  background: var(--ea-bg-white);
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-lg);
  box-shadow: var(--ea-shadow-card);
}

.login-card__brand {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  margin-bottom: 8px;
}

.login-card__logo {
  width: 36px;
  height: 36px;
  flex-shrink: 0;
}

.login-card__brand h1 {
  margin: 0;
  font-size: 28px;
  font-weight: 700;
  color: var(--ea-text-primary);
  letter-spacing: -0.01em;
}

.login-card__subtitle {
  margin: 0 0 32px;
  font-size: 15px;
  color: var(--ea-text-tertiary);
}

.login-form :deep(.el-form-item) {
  margin-bottom: 22px;
}

.login-form :deep(.el-form-item__label) {
  font-size: 13px;
  font-weight: 600;
  color: var(--ea-text-primary);
  padding-bottom: 6px;
}

.login-form :deep(.el-input__wrapper) {
  border-radius: var(--ea-radius-control);
  box-shadow: 0 0 0 1px var(--ea-border) inset;
}

.login-form :deep(.el-input__wrapper:hover) {
  box-shadow: 0 0 0 1px var(--ea-border-strong) inset;
}

.login-form :deep(.el-input__wrapper.is-focus) {
  box-shadow: 0 0 0 1px var(--ea-primary) inset;
}

.login-btn {
  height: 48px;
  font-size: 15px;
  font-weight: 600;
  border-radius: var(--ea-radius-control);
}

.login-card__footer {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  margin-top: 24px;
}

.login-card__footer-text {
  font-size: 14px;
  color: var(--ea-text-tertiary);
}
</style>
