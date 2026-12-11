<template>
  <AdminCollectionPage
    title="课程资源"
    eyebrow="READ-ONLY COURSE PACKAGE"
    description="课程包以实际持久化记录为准；首期不开放重新生成、删除、状态编辑或内容改写。"
    :columns="columns"
    :loader="load"
    :query-key="keyword"
    @row-click="openCourse"
  >
    <template #filters>
      <el-input
        v-model="keyword"
        clearable
        placeholder="课程标题或 ID"
        style="width:250px"
      />
    </template>
  </AdminCollectionPage>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { getAdminCourses } from '@/api/admin'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'
const router = useRouter(); const keyword = ref('')
const columns: AdminTableColumn[] = [{ key: 'course_id', label: '课程 ID', minWidth: 88 }, { key: 'title', label: '课程标题', minWidth: 220 }, { key: 'status', label: '状态', kind: 'status' }, { key: 'review_status', label: '审核状态', kind: 'status' }, { key: 'difficulty', label: '难度' }, { key: 'updated_at', label: '更新时间', kind: 'date', minWidth: 168 }]
function load(params: { page: number; page_size: number }, signal: AbortSignal) { return getAdminCourses({ ...params, keyword: keyword.value || undefined }, { signal }) }
function openCourse(row: Record<string, unknown>) { if (typeof row.course_id === 'number') void router.push(`/admin/courses/${row.course_id}`) }
</script>
