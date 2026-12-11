<template>
  <AdminCollectionPage
    title="复习决策日志"
    eyebrow="STAGE 12A READ-ONLY GOVERNANCE"
    description="只读展示复习日志与决策真值四维（execution_mode / provider_role / data_scope）。日志不含答案与 Prompt 原文。"
    :columns="columns"
    :loader="load"
  />
</template>

<script setup lang="ts">
import { getAdminGovernanceReviewLogs } from '@/api/admin'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'

const columns: AdminTableColumn[] = [
  { key: 'id', label: '日志 ID', minWidth: 80 },
  { key: 'user_id', label: '用户', minWidth: 70 },
  { key: 'course_id', label: '课程', minWidth: 70 },
  { key: 'knowledge_point_id', label: '知识点', minWidth: 90 },
  { key: 'rating', label: '评级', kind: 'status', minWidth: 80 },
  { key: 'attempt_count', label: '尝试', minWidth: 70 },
  { key: 'qualification_status', label: '资格', kind: 'status', minWidth: 100 },
  { key: 'execution_mode', label: '执行方式', kind: 'status', minWidth: 110 },
  { key: 'provider_role', label: 'Provider 角色', minWidth: 110 },
  { key: 'data_scope', label: '数据作用域', kind: 'status', minWidth: 110 },
  { key: 'reviewed_at', label: '复习时间', kind: 'date', minWidth: 150 },
]
function load(params: { page: number; page_size: number }, signal: AbortSignal) {
  return getAdminGovernanceReviewLogs(params, { signal })
}
</script>
