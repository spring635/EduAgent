<template>
  <AdminCollectionPage
    title="检索运行"
    eyebrow="STAGE 12A READ-ONLY GOVERNANCE"
    description="只读展示混合检索运行事实：fallback、外部调用数与成本、真值四维。"
    :columns="columns"
    :loader="load"
  />
</template>

<script setup lang="ts">
import { getAdminGovernanceRetrievalRuns } from '@/api/admin'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'

const columns: AdminTableColumn[] = [
  { key: 'id', label: '运行 ID', minWidth: 80 },
  { key: 'purpose', label: '用途', minWidth: 100 },
  { key: 'knowledge_base_id', label: '知识库', minWidth: 140 },
  { key: 'status', label: '状态', kind: 'status', minWidth: 90 },
  { key: 'candidate_count', label: '候选数', minWidth: 80 },
  { key: 'latency_ms', label: '延迟(ms)', minWidth: 90 },
  { key: 'fallback_used', label: '兜底', kind: 'status', minWidth: 80 },
  { key: 'external_call_count', label: '外部调用', minWidth: 90 },
  { key: 'execution_mode', label: '执行方式', kind: 'status', minWidth: 110 },
  { key: 'provider_role', label: 'Provider 角色', minWidth: 110 },
  { key: 'data_scope', label: '数据作用域', kind: 'status', minWidth: 110 },
  { key: 'created_at', label: '创建时间', kind: 'date', minWidth: 150 },
]
function load(params: { page: number; page_size: number }, signal: AbortSignal) {
  return getAdminGovernanceRetrievalRuns(params, { signal })
}
</script>
