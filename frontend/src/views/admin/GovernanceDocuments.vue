<template>
  <AdminCollectionPage
    title="知识文档"
    eyebrow="STAGE 12A READ-ONLY GOVERNANCE"
    description="只读展示知识库文档及其版本。data_scope 标识 Seed/Mock/demo 与 production 行，不提供任何写操作。"
    :columns="columns"
    :loader="load"
    @row-click="openDetail"
  />
</template>

<script setup lang="ts">
import { useRouter } from 'vue-router'
import { getAdminGovernanceDocuments } from '@/api/admin'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'

const router = useRouter()
const columns: AdminTableColumn[] = [
  { key: 'id', label: '文档 ID', minWidth: 80 },
  { key: 'knowledge_base_id', label: '知识库', minWidth: 140 },
  { key: 'document_key', label: '文档键', minWidth: 200 },
  { key: 'source_format', label: '格式', minWidth: 80 },
  { key: 'data_scope', label: '数据作用域', kind: 'status', minWidth: 110 },
  { key: 'status', label: '状态', kind: 'status', minWidth: 90 },
  { key: 'updated_at', label: '更新时间', kind: 'date', minWidth: 150 },
]
function load(params: { page: number; page_size: number }, signal: AbortSignal) {
  return getAdminGovernanceDocuments(params, { signal })
}
function openDetail(row: Record<string, unknown>) {
  if (typeof row.id === 'number') void router.push(`/admin/governance/documents/${row.id}`)
}
</script>
