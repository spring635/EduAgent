<template>
  <AdminCollectionPage
    title="多智能体任务"
    eyebrow="STAGE 12A READ-ONLY GOVERNANCE"
    description="只读展示 11B 多智能体争议协议任务状态、预算与真值四维。模拟/真实执行均按 execution_mode 标识。"
    :columns="columns"
    :loader="load"
  />
</template>

<script setup lang="ts">
import { getAdminGovernanceMultiAgentTasks } from '@/api/admin'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'

const columns: AdminTableColumn[] = [
  { key: 'id', label: '任务 ID', minWidth: 80 },
  { key: 'generation_task_id', label: '生成任务', minWidth: 90 },
  { key: 'state', label: '状态', kind: 'status', minWidth: 120 },
  { key: 'current_round', label: '轮次', minWidth: 70 },
  { key: 'budget_used', label: '预算用量', minWidth: 80 },
  { key: 'budget_limit', label: '预算上限', minWidth: 80 },
  { key: 'execution_mode', label: '执行方式', kind: 'status', minWidth: 110 },
  { key: 'provider_role', label: 'Provider 角色', minWidth: 110 },
  { key: 'data_scope', label: '数据作用域', kind: 'status', minWidth: 110 },
  { key: 'created_at', label: '创建时间', kind: 'date', minWidth: 150 },
]
function load(params: { page: number; page_size: number }, signal: AbortSignal) {
  return getAdminGovernanceMultiAgentTasks(params, { signal })
}
</script>
