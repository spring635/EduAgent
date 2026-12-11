<template>
  <AdminCollectionPage
    title="Agent 运行列表"
    eyebrow="SAFE RUN PROJECTION"
    description="保留独立运行查询入口；只显示持久化日志的安全字段。"
    :columns="columns"
    :loader="load"
    :query-key="keyword"
    @row-click="openRun"
  >
    <template #actions>
      <el-button
        plain
        @click="router.push('/admin/agents')"
      >
        返回 Agent
      </el-button>
    </template>
    <template #filters>
      <el-input
        v-model="keyword"
        clearable
        placeholder="运行 ID / Agent 名称"
        style="width:240px"
      />
    </template>
  </AdminCollectionPage>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { getAdminAgentRuns } from '@/api/admin'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'

const router = useRouter()
const keyword = ref('')
const columns: AdminTableColumn[] = [
  { key: 'run_id', label: '运行 ID', minWidth: 88 },
  { key: 'agent_name', label: 'Agent', minWidth: 170 },
  { key: 'stage', label: '阶段' },
  { key: 'status', label: '状态', kind: 'status' },
  { key: 'duration_ms', label: '耗时(ms)' },
  { key: 'created_at', label: '创建时间', kind: 'date', minWidth: 168 },
]

function load(params: { page: number; page_size: number }, signal: AbortSignal) {
  return getAdminAgentRuns({ ...params, keyword: keyword.value || undefined }, { signal })
}
function openRun(row: Record<string, unknown>) {
  if (typeof row.run_id === 'number') void router.push(`/admin/agent-runs/${row.run_id}`)
}
</script>
