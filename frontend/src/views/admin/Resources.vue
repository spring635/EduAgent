<template>
  <AdminCollectionPage
    title="资料资源"
    eyebrow="MANIFESTED RESOURCES"
    description="只读取已登记的资源清单及安全相对路径；上传、删除、解析与向量化均未在首期开放。"
    :columns="columns"
    :loader="load"
    :query-key="keyword"
  >
    <template #filters>
      <el-input
        v-model="keyword"
        clearable
        placeholder="资料标题或相对路径"
        style="width:260px"
      />
    </template>
  </AdminCollectionPage>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { getAdminResources } from '@/api/admin'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'
const keyword = ref('')
const columns: AdminTableColumn[] = [{ key: 'resource_id', label: '资源 ID', minWidth: 140 }, { key: 'title', label: '标题', minWidth: 220 }, { key: 'resource_type', label: '类型', kind: 'status' }, { key: 'relative_path', label: '相对路径', minWidth: 240 }, { key: 'status', label: '状态', kind: 'status' }, { key: 'source_hash', label: '来源哈希', minWidth: 150 }]
function load(params: { page: number; page_size: number }, signal: AbortSignal) { return getAdminResources({ ...params, keyword: keyword.value || undefined }, { signal }) }
</script>
