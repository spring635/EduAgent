<template>
  <section>
    <AdminPageHeader
      title="测试用例（只读）"
      eyebrow="STAGE 12B READ-ONLY TEST-ITEM VIEW"
      description="测试用例仅提供只读运营视图，不提供写操作；数据回链到课程与知识点映射。"
    />
    <AdminStatePanel
      v-if="state !== 'ready'"
      :state="state"
      :message="message"
      @retry="reload"
    />
    <template v-else>
      <el-table :data="items" size="small" style="width: 100%">
        <el-table-column prop="id" label="ID" width="70" />
        <el-table-column prop="course_id" label="课程 ID" width="90" />
        <el-table-column prop="question_type" label="题型" width="100" />
        <el-table-column prop="question" label="题目" min-width="260" show-overflow-tooltip />
        <el-table-column prop="difficulty" label="难度" width="90" />
        <el-table-column prop="score" label="分值" width="70" />
        <el-table-column label="知识点标签" min-width="140">
          <template #default="{ row }">
            <span v-for="tag in (row.knowledge_tags || [])" :key="tag" class="tag">{{ tag }}</span>
          </template>
        </el-table-column>
      </el-table>
      <p v-if="items.length === 0" class="empty">暂无测试用例数据。</p>
    </template>
  </section>
</template>

<script setup lang="ts">
import { useAdminQuery } from '@/composables/useAdminQuery'
import { getAdminGovernanceTestItems } from '@/api/admin'
import type { AdminPage, AdminGovernanceTestItem } from '@/api/admin/types'
import AdminPageHeader from '@/components/admin/AdminPageHeader.vue'
import AdminStatePanel from '@/components/admin/AdminStatePanel.vue'

const { value, state, message, reload } = useAdminQuery<AdminPage<AdminGovernanceTestItem>>(
  (signal) => getAdminGovernanceTestItems({ page: 1, page_size: 100 }, { signal }),
)
const items = () => value.value?.items ?? []
</script>

<style scoped lang="scss">
.tag {
  display: inline-block;
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
  border-radius: 4px;
  padding: 0 6px;
  margin-right: 4px;
  font-size: 12px;
}

.empty {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
</style>
