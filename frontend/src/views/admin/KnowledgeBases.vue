<template>
  <AdminCollectionPage
    title="知识库"
    eyebrow="FILE-BACKED KNOWLEDGE"
    description="知识库状态来自当前文件清单；Embedding 和索引不具备实现时会明确返回 unsupported 或 not_configured。"
    :columns="columns"
    :loader="load"
    @row-click="openBase"
  />
</template>

<script setup lang="ts">
import { useRouter } from 'vue-router'
import { getAdminKnowledgeBases } from '@/api/admin'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'
const router = useRouter()
const columns: AdminTableColumn[] = [{ key: 'knowledge_base_id', label: '知识库 ID', minWidth: 160 }, { key: 'name', label: '名称', minWidth: 180 }, { key: 'document_count', label: '资料数' }, { key: 'chunk_count', label: '切片数' }, { key: 'manifest_status', label: '清单状态', kind: 'status' }, { key: 'embedding_status', label: 'Embedding', kind: 'status' }, { key: 'index_status', label: '索引', kind: 'status' }]
function load(params: { page: number; page_size: number }, signal: AbortSignal) { return getAdminKnowledgeBases(params, { signal }) }
function openBase(row: Record<string, unknown>) { if (typeof row.knowledge_base_id === 'string') void router.push(`/admin/knowledge-bases/${encodeURIComponent(row.knowledge_base_id)}`) }
</script>
