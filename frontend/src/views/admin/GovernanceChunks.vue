<template>
  <AdminCollectionPage
    title="规范分块"
    eyebrow="STAGE 12A READ-ONLY GOVERNANCE"
    description="只读展示 canonical chunk 元数据与摘要，不提供全文导出与任何写操作。"
    :columns="columns"
    :loader="load"
  />
</template>

<script setup lang="ts">
import { getAdminGovernanceChunks } from '@/api/admin'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'

const columns: AdminTableColumn[] = [
  { key: 'id', label: '分块 ID', minWidth: 80 },
  { key: 'knowledge_base_id', label: '知识库', minWidth: 140 },
  { key: 'chunk_id', label: 'chunk id', minWidth: 200 },
  { key: 'sequence_no', label: '序号', minWidth: 70 },
  { key: 'heading_path', label: '标题路径', minWidth: 160 },
  { key: 'verification_status', label: '校验状态', kind: 'status', minWidth: 110 },
  { key: 'data_scope', label: '数据作用域', kind: 'status', minWidth: 110 },
]
function load(params: { page: number; page_size: number }, signal: AbortSignal) {
  return getAdminGovernanceChunks(params, { signal })
}
</script>
