<template>
  <section>
    <AdminPageHeader
      title="用户详情"
      eyebrow="MASKED ACCOUNT PROJECTION"
      description="隐私字段已脱敏，头像、密码、登录 Token、完整联系方式及学习内容原文不会显示。"
    >
      <template #actions>
        <el-button
          plain
          @click="goUsers"
        >
          返回用户
        </el-button>
      </template>
    </AdminPageHeader>
    <AdminStatePanel
      v-if="state !== 'ready'"
      :state="state"
      :message="message"
      @retry="reload"
    />
    <template v-else-if="user">
      <article class="user-card">
        <header>
          <div class="avatar">
            {{ user.username.slice(0, 1).toUpperCase() }}
          </div>
          <div>
            <h3>{{ user.nickname || user.username }}</h3>
            <p>@{{ user.username }}</p>
          </div>
          <div class="tags">
            <AdminStatusTag :value="user.role" />
            <AdminStatusTag :value="user.status" />
          </div>
        </header>
        <dl>
          <div
            v-for="field in fields"
            :key="field.label"
          >
            <dt>{{ field.label }}</dt>
            <dd>{{ field.value ?? '—' }}</dd>
          </div>
        </dl>
      </article>

      <el-alert
        :closable="false"
        type="info"
        show-icon
        title="Stage 12B 受控操作：修改会写入管理审计；不能禁用/降级自身，也不能移除最后一名有效系统管理员。"
      />
      <section class="management-panel">
        <h3>账户状态与固定角色</h3>
        <div class="edit-grid">
          <label>
            <span>账户状态</span>
            <el-select v-model="nextStatus" :disabled="!user.updated_at || saving">
              <el-option label="active" value="active" />
              <el-option label="disabled" value="disabled" />
            </el-select>
          </label>
          <label>
            <span>角色</span>
            <el-select v-model="nextRole" :disabled="!user.updated_at || saving">
              <el-option label="admin" value="admin" />
              <el-option label="user" value="user" />
            </el-select>
          </label>
        </div>
        <p class="version-copy">并发版本：{{ user.updated_at || '当前记录没有可用版本，不执行写入。' }}</p>
        <el-button
          type="primary"
          :loading="saving"
          :disabled="!canSubmit"
          @click="submitPatch"
        >
          确认受控修改
        </el-button>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'
import { getAdminUser, updateAdminUser } from '@/api/admin'
import type { AdminUserDetail, AdminUserPatch } from '@/api/admin/types'
import { useAdminQuery } from '@/composables/useAdminQuery'
import { formatDateTime } from '@/utils/datetime'
import AdminPageHeader from '@/components/admin/AdminPageHeader.vue'
import AdminStatePanel from '@/components/admin/AdminStatePanel.vue'
import AdminStatusTag from '@/components/admin/AdminStatusTag.vue'

const route = useRoute()
const router = useRouter()
const saving = ref(false)
const nextStatus = ref<'active' | 'disabled'>('active')
const nextRole = ref<'admin' | 'user'>('user')
const { value: user, state, message, reload } = useAdminQuery<AdminUserDetail>(
  (signal) => getAdminUser(String(route.params.userId), { signal }),
)

const fields = computed(() => user.value ? [
  { label: '用户 ID', value: user.value.user_id },
  { label: '脱敏邮箱', value: user.value.email_masked },
  { label: '脱敏手机号', value: user.value.phone_masked },
  { label: '创建时间', value: formatDateTime(user.value.created_at) },
  { label: '最近登录', value: formatDateTime(user.value.last_login_at) },
  { label: '画像状态', value: user.value.profile_status },
  { label: '课程数', value: user.value.course_count },
  { label: '任务数', value: user.value.task_count },
] : [])

const patch = computed<AdminUserPatch | null>(() => {
  if (!user.value?.updated_at) return null
  const payload: AdminUserPatch = { expected_updated_at: user.value.updated_at }
  if (nextStatus.value !== user.value.status) payload.status = nextStatus.value
  if (nextRole.value !== user.value.role) payload.role = nextRole.value
  return payload.status || payload.role ? payload : null
})

const canSubmit = computed(() => Boolean(patch.value) && !saving.value)

watch(user, (value) => {
  if (!value) return
  nextStatus.value = value.status
  nextRole.value = value.role
}, { immediate: true })

function goUsers() {
  void router.push('/admin/users')
}

async function submitPatch() {
  if (!user.value || !patch.value) return
  const changes = [
    patch.value.status ? `状态：${user.value.status} → ${patch.value.status}` : null,
    patch.value.role ? `角色：${user.value.role} → ${patch.value.role}` : null,
  ].filter(Boolean).join('；')
  try {
    await ElMessageBox.confirm(
      `即将执行以下受控修改：${changes}。该操作会写入管理审计。`,
      '确认修改用户账户（Stage 12B）',
      { confirmButtonText: '确认修改', cancelButtonText: '返回', type: 'warning' },
    )
  } catch {
    return
  }
  saving.value = true
  try {
    await updateAdminUser(String(user.value.user_id), patch.value)
    ElMessage.success('用户状态已更新，并已记录管理审计。')
    await reload()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '用户更新失败，请刷新后重试。')
    await reload()
  } finally {
    saving.value = false
  }
}

watch(() => String(route.params.userId), () => {
  void reload()
}, { immediate: true })
</script>

<style scoped lang="scss">
.user-card {
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 12px;
  padding: 20px;
  margin-bottom: 16px;

  header {
    display: flex;
    align-items: center;
    gap: 14px;
    margin-bottom: 16px;
  }

  .avatar {
    width: 48px;
    height: 48px;
    border-radius: 50%;
    background: var(--el-color-primary-light-8);
    color: var(--el-color-primary);
    display: grid;
    place-items: center;
    font-size: 20px;
    font-weight: 600;
  }

  h3 {
    margin: 0;
    font-size: 16px;
  }

  p {
    margin: 2px 0 0;
    color: var(--el-text-color-secondary);
    font-size: 13px;
  }

  .tags {
    margin-left: auto;
    display: flex;
    gap: 8px;
  }

  dl {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px 24px;
    margin: 0;

    div {
      display: flex;
      justify-content: space-between;
      gap: 12px;
      border-bottom: 1px dashed var(--el-border-color-lighter);
      padding: 6px 0;
    }

    dt {
      color: var(--el-text-color-secondary);
      font-size: 13px;
    }

    dd {
      margin: 0;
      font-size: 13px;
      text-align: right;
    }
  }
}
</style>

<style scoped lang="scss">
.management-panel {
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 12px;
  padding: 16px;
  margin-bottom: 16px;

  h3 {
    margin: 0 0 12px;
    font-size: 15px;
  }
}

.edit-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 12px;

  label {
    display: flex;
    flex-direction: column;
    gap: 6px;
    font-size: 13px;
  }
}

.version-copy {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  margin: 0 0 12px;
}
</style>