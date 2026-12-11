<template>
  <AdminCollectionPage
    title="索引版本"
    eyebrow="STAGE 12A READ-ONLY GOVERNANCE"
    description="只读展示索引版本、签名与真值四维（execution_mode / provider_role / data_scope）。重建/激活属于 Stage 12B。"
    :columns="columns"
    :loader="load"
  />
</template>

<script setup lang="ts">
import { getAdminGovernanceIndexVersions } from '@/api/admin'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'

const columns: AdminTableColumn[] = [
  { key: 'id', label: '索引 ID', minWidth: 80 },
  { key: 'index_key', label: 'index key', minWidth: 160 },
  { key: 'knowledge_base_id', label: '知识库', minWidth: 140 },
  { key: 'version_key', label: '版本键', minWidth: 140 },
  { key: 'status', label: '状态', kind: 'status', minWidth: 100 },
  { key: 'execution_mode', label: '执行方式', kind: 'status', minWidth: 110 },
  { key: 'provider_role', label: 'Provider 角色', minWidth: 110 },
  { key: 'data_scope', label: '数据作用域', kind: 'status', minWidth: 110 },
  { key: 'signature_sha256', label: '签名哈希', minWidth: 180 },
  { key: 'validated_at', label: '验证时间', kind: 'date', minWidth: 150 },
]
function load(params: { page: number; page_size: number }, signal: AbortSignal) {
  return getAdminGovernanceIndexVersions(params, { signal })
}
</script>
