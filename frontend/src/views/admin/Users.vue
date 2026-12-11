<template>
  <AdminCollectionPage
    title="用户"
    eyebrow="MASKED ACCOUNT DIRECTORY"
    description="列表保持安全只读投影；邮箱和手机号持续脱敏。受控的账户状态与固定角色更新仅在详情页、二次确认和管理审计下开放。"
    :columns="columns"
    :loader="load"
    :query-key="keyword"
    @row-click="openUser"
  >
    <template #filters>
      <el-input
        v-model="keyword"
        clearable
        placeholder="用户名或昵称"
        style="width:240px"
      />
    </template>
  </AdminCollectionPage>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { getAdminUsers } from '@/api/admin'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'
const router = useRouter(); const keyword = ref('')
const columns: AdminTableColumn[] = [{ key: 'user_id', label: '用户 ID', minWidth: 88 }, { key: 'username', label: '用户名', minWidth: 150 }, { key: 'nickname', label: '昵称' }, { key: 'role', label: '角色', kind: 'status' }, { key: 'status', label: '账户状态', kind: 'status' }, { key: 'email_masked', label: '邮箱' }, { key: 'phone_masked', label: '手机号' }, { key: 'last_login_at', label: '最近登录', kind: 'date', minWidth: 168 }]
function load(params: { page: number; page_size: number }, signal: AbortSignal) { return getAdminUsers({ ...params, keyword: keyword.value || undefined }, { signal }) }
function openUser(row: Record<string, unknown>) { if (typeof row.user_id === 'number') void router.push(`/admin/users/${row.user_id}`) }
</script>
