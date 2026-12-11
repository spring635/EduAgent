<template>
  <AdminCollectionPage
    title="学习者画像"
    eyebrow="STAGE 12A READ-ONLY GOVERNANCE"
    description="只读展示学习者画像投影。profile_source 标识 Seed/诊断来源；不提供画像编辑。"
    :columns="columns"
    :loader="load"
  />
</template>

<script setup lang="ts">
import { getAdminGovernanceLearnerProfiles } from '@/api/admin'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'

const columns: AdminTableColumn[] = [
  { key: 'id', label: '画像 ID', minWidth: 80 },
  { key: 'user_id', label: '用户', minWidth: 80 },
  { key: 'education_level', label: '教育水平', minWidth: 110 },
  { key: 'major', label: '专业', minWidth: 120 },
  { key: 'current_level', label: '当前水平', minWidth: 100 },
  { key: 'target_level', label: '目标水平', minWidth: 100 },
  { key: 'profile_source', label: '来源', kind: 'status', minWidth: 110 },
  { key: 'last_diagnosis_at', label: '最近诊断', kind: 'date', minWidth: 150 },
  { key: 'updated_at', label: '更新时间', kind: 'date', minWidth: 150 },
]
function load(params: { page: number; page_size: number }, signal: AbortSignal) {
  return getAdminGovernanceLearnerProfiles(params, { signal })
}
</script>
