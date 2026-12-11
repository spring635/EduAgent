<template>
  <section>
    <AdminPageHeader
      title="生成任务详情"
      eyebrow="SAFE EXECUTION PROJECTION"
      description="此页面不展示 Prompt、模型原文、Agent 输入输出或原始错误。"
    >
      <template #actions>
        <el-button
          v-if="canCancel"
          type="danger"
          :loading="cancelling"
          @click="cancelTask"
        >
          取消任务
        </el-button>
        <el-button
          plain
          @click="router.push('/admin/generation-tasks')"
        >
          返回列表
        </el-button>
      </template>
    </AdminPageHeader>
    <AdminStatePanel
      v-if="state !== 'ready'"
      :state="state"
      :message="message"
      @retry="reload"
    />
    <template v-else-if="task">
      <div class="detail-grid">
        <article
          v-for="field in fields"
          :key="field.label"
        >
          <span>{{ field.label }}</span>
          <AdminStatusTag
            v-if="field.status"
            :value="field.value"
          />
          <b v-else>{{ field.value ?? '—' }}</b>
        </article>
      </div>
      <section class="timeline">
        <h3>安全阶段时间线</h3>
        <el-timeline v-if="task.stages?.length">
          <el-timeline-item
            v-for="stage in task.stages"
            :key="`${stage.stage}-${stage.started_at}`"
            :timestamp="stage.started_at || '时间不可用'"
            :type="stage.status === 'failed' ? 'danger' : stage.status === 'completed' ? 'success' : 'warning'"
          >
            <strong>{{ stage.stage }}</strong>
            <span>
              {{ stage.status }}
              <template v-if="stage.duration_ms !== null && stage.duration_ms !== undefined">
                · {{ stage.duration_ms }} ms
              </template>
            </span>
          </el-timeline-item>
        </el-timeline>
        <p v-else>
          无可安全展示的阶段记录。
        </p>
      </section>
      <AdminEvidenceSections :evidence="task.evidence" />
      <section class="receipt">
        <h3>Task7 Grounding Receipt</h3>
        <AdminStatusTag
          :value="task.task7_receipt?.availability"
          fallback="unavailable"
        />
        <p>{{ task.task7_receipt?.reason_code || '未提供正式 receipt 投影。' }}</p>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'
import { cancelAdminGenerationTask, getAdminGenerationTask } from '@/api/admin'
import type { AdminGenerationTaskDetail } from '@/api/admin/types'
import { useAdminQuery } from '@/composables/useAdminQuery'
import AdminEvidenceSections from '@/components/admin/AdminEvidenceSections.vue'
import AdminPageHeader from '@/components/admin/AdminPageHeader.vue'
import AdminStatePanel from '@/components/admin/AdminStatePanel.vue'
import AdminStatusTag from '@/components/admin/AdminStatusTag.vue'

const route = useRoute()
const router = useRouter()
const taskId = computed(() => String(route.params.taskId))
const cancelling = ref(false)
const { value: task, state, message, reload } = useAdminQuery<AdminGenerationTaskDetail>(
  (signal) => getAdminGenerationTask(taskId.value, { signal }),
)

const canCancel = computed(() => task.value?.status === 'created' || task.value?.status === 'running')

async function cancelTask() {
  if (!task.value || !canCancel.value) return
  try {
    await ElMessageBox.confirm(
      `将取消任务 #${task.value.task_id}。已提交的最终结果不会被改写，操作会写入管理审计。是否继续？`,
      '取消生成任务（Stage 12B 受控操作）',
      { confirmButtonText: '确认取消', cancelButtonText: '返回', type: 'warning' },
    )
  } catch {
    return
  }
  cancelling.value = true
  try {
    const result = await cancelAdminGenerationTask(task.value.task_id)
    ElMessage.success(result.changed ? '任务已取消，并已记录管理审计。' : '任务此前已取消。')
    await reload()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '任务取消失败，请刷新后重试。')
    await reload()
  } finally {
    cancelling.value = false
  }
}

const fields = computed(() => task.value ? [
  { label: '任务 ID', value: task.value.task_id },
  { label: '任务状态', value: task.value.status, status: true },
  { label: '当前阶段', value: task.value.current_stage },
  { label: '内容来源', value: task.value.content_source, status: true },
  { label: 'Provider', value: task.value.provider },
  { label: '模型', value: task.value.model },
  { label: '质量门', value: task.value.quality_gate, status: true },
  { label: '用量状态', value: task.value.usage_status, status: true },
] : [])

watch(taskId, () => {
  void reload()
}, { immediate: true })
</script>

<style scoped lang="scss">
.detail-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.detail-grid article {
  min-height: 84px;
  padding: 14px;
  border: 1px solid #dce6f1;
  background: #fff;
}

.detail-grid span {
  display: block;
  margin-bottom: 10px;
  color: #75869a;
  font-size: 11px;
}

.detail-grid b {
  color: #263f5b;
  font-size: 14px;
  word-break: break-word;
}

.timeline,
.receipt {
  margin-top: 18px;
  padding: 20px;
  border: 1px solid #dce6f1;
  background: #fff;
}

.timeline h3,
.receipt h3 {
  margin: 0 0 18px;
  color: #1c3551;
  font-size: 15px;
}

.timeline span {
  display: block;
  margin-top: 4px;
  color: #76869a;
  font-size: 12px;
}

.receipt p {
  margin: 10px 0 0;
  color: #708095;
  font-size: 13px;
}
</style>
