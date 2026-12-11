<template>
  <div class="register-page">
    <div class="register-card">
      <div class="register-card__brand">
        <svg class="register-card__logo" viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <rect width="40" height="40" rx="10" fill="var(--ea-primary)"/>
          <path d="M12 20L18 26L28 14" stroke="white" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
        <h1>EduAgent</h1>
      </div>
      <p class="register-card__subtitle">创建你的学习账户</p>

      <el-form ref="formRef" :model="form" :rules="rules" label-position="top" class="register-form" @submit.prevent="handleRegister">
        <el-form-item label="用户名" prop="username">
          <el-input v-model="form.username" placeholder="请输入用户名" :prefix-icon="User" />
        </el-form-item>
        <el-form-item label="邮箱" prop="email">
          <el-input v-model="form.email" placeholder="请输入邮箱（选填）" type="email" />
        </el-form-item>
        <el-form-item label="手机号" prop="phone">
          <el-input v-model="form.phone" placeholder="请输入手机号（选填）" />
        </el-form-item>
        <el-form-item label="密码" prop="password">
          <el-input v-model="form.password" placeholder="请输入密码（至少 6 位）" type="password" show-password />
        </el-form-item>
        <el-form-item label="确认密码" prop="confirmPassword">
          <el-input v-model="form.confirmPassword" placeholder="请再次输入密码" type="password" show-password />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="loading" native-type="submit" block round>注册</el-button>
        </el-form-item>
      </el-form>

      <div class="register-card__footer">
        <span class="register-card__footer-text">已有账户？</span>
        <el-button link type="primary" @click="goLogin">立即登录</el-button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, type FormInstance, type FormRules } from 'element-plus'
import { User } from '@element-plus/icons-vue'
import { authApi, type RegisterPayload } from '@/api/auth'

const router = useRouter()

interface RegisterForm {
  username: string
  email: string
  phone: string
  password: string
  confirmPassword: string
}

const formRef = ref<FormInstance>()
const loading = ref(false)

const form = reactive<RegisterForm>({
  username: '',
  email: '',
  phone: '',
  password: '',
  confirmPassword: '',
})

const validateConfirmPassword = (
  _rule: unknown,
  value: string,
  callback: (error?: Error) => void,
) => {
  if (value !== form.password) {
    callback(new Error('两次输入的密码不一致'))
    return
  }

  callback()
}

const rules = reactive<FormRules<RegisterForm>>({
  username: [{ required: true, message: '请输入用户名', trigger: 'blur' }],
  email: [{ type: 'email', message: '请输入正确的邮箱', trigger: 'blur' }],
  password: [
    { required: true, message: '请输入密码', trigger: 'blur' },
    { min: 6, message: '密码至少 6 位', trigger: 'blur' },
  ],
  confirmPassword: [
    { required: true, message: '请再次输入密码', trigger: 'blur' },
    { validator: validateConfirmPassword, trigger: 'blur' },
  ],
})

function buildRegisterPayload(): RegisterPayload {
  const payload: RegisterPayload = {
    username: form.username.trim(),
    password: form.password,
  }

  const email = form.email.trim()
  const phone = form.phone.trim()

  if (email) {
    payload.email = email
  }

  if (phone) {
    payload.phone = phone
  }

  return payload
}

function getErrorMessage(error: unknown) {
  return error instanceof Error && error.message ? error.message : '注册失败，请稍后重试'
}

const handleRegister = async () => {
  if (!formRef.value) return

  const isValid = await formRef.value.validate().catch(() => false)
  if (!isValid) return

  loading.value = true

  try {
    await authApi.register(buildRegisterPayload())
    ElMessage.success('注册成功，请登录')
    await router.push('/login')
  } catch (error) {
    ElMessage.error(getErrorMessage(error))
  } finally {
    loading.value = false
  }
}

const goLogin = () => {
  router.push('/login')
}
</script>

<style scoped lang="scss">
.register-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: linear-gradient(135deg, #f0f5ff 0%, #fafbff 50%, #f0f5ff 100%);
  padding: 20px;
}

.register-card {
  width: 420px;
  max-width: 100%;
  padding: 48px 40px 40px;
  text-align: center;
  background: var(--ea-bg-white);
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-lg);
  box-shadow: var(--ea-shadow-card);
}

.register-card__brand {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  margin-bottom: 8px;
}

.register-card__logo {
  width: 36px;
  height: 36px;
  flex-shrink: 0;
}

.register-card__brand h1 {
  margin: 0;
  font-size: 28px;
  font-weight: 700;
  color: var(--ea-text-primary);
  letter-spacing: -0.01em;
}

.register-card__subtitle {
  margin: 0 0 28px;
  font-size: 15px;
  color: var(--ea-text-tertiary);
}

.register-form :deep(.el-form-item) {
  margin-bottom: 20px;
}

.register-form :deep(.el-form-item__label) {
  font-size: 13px;
  font-weight: 600;
  color: var(--ea-text-primary);
  padding-bottom: 6px;
}

.register-form :deep(.el-input__wrapper) {
  border-radius: var(--ea-radius-control);
  box-shadow: 0 0 0 1px var(--ea-border) inset;
}

.register-form :deep(.el-input__wrapper:hover) {
  box-shadow: 0 0 0 1px var(--ea-border-strong) inset;
}

.register-form :deep(.el-input__wrapper.is-focus) {
  box-shadow: 0 0 0 1px var(--ea-primary) inset;
}

.register-card__footer {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  margin-top: 24px;
}

.register-card__footer-text {
  font-size: 14px;
  color: var(--ea-text-tertiary);
}
</style>
