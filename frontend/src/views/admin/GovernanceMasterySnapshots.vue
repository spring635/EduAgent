<template>
  <AdminCollectionPage
    title="掌握度快照"
    eyebrow="STAGE 12A READ-ONLY GOVERNANCE"
    description="只读展示确定性掌握度投影快照与证据级别。不提供任何写操作。"
    :columns="columns"
    :loader="load"
  />
</template>

<script setup lang="ts">
import { getAdminGovernanceMasterySnapshots } from '@/api/admin'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'

const columns: AdminTableColumn[] = [
  { key: 'id', label: '快照 ID', minWidth: 80 },
  { key: 'user_id', label: '用户', minWidth: 70 },
  { key: 'course_id', label: '课程', minWidth: 70 },
  { key: 'knowledge_point_id', label: '知识点', minWidth: 90 },
  { key: 'status', label: '状态', kind: 'status', minWidth: 90 },
  { key: 'evidence_level', label: '证据级别', kind: 'status', minWidth: 110 },
  { key: 'weighted_accuracy', label: '加权准确率', minWidth: 90 },
  { key: 'eligible_observation_count', label: '观察数', minWidth: 90 },
  { key: 'data_scope', label: '数据作用域', kind: 'status', minWidth: 110 },
  { key: 'created_at', label: '创建时间', kind: 'date', minWidth: 150 },
]
function load(params: { page: number; page_size: number }, signal: AbortSignal) {
  return getAdminGovernanceMasterySnapshots(params, { signal })
}
</script>
