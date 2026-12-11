<template>
  <section>
    <AdminPageHeader
      title="Agent 运行详情"
      eyebrow="SAFE RUN DETAIL"
      description="仅返回安全运行投影，不包含模型上下文、输入、输出或原始异常。"
    >
      <template #actions>
        <el-button
          plain
          @click="goAgents"
        >
          返回 Agent
        </el-button>
      </template>
    </AdminPageHeader>
    <AdminStatePanel
      v-if="state !== 'ready'"
      :state="state"
      :message="message"
      @retry="reload"
    />
    <div
      v-else-if="run"
      class="run-card"
    >
      <dl>
        <div
          v-for="field in fields"
          :key="field.label"
        >
          <dt>{{ field.label }}</dt><dd>
            <AdminStatusTag
              v-if="field.status"
              :value="field.value"
            /><template v-else>
              {{ field.value ?? '—' }}
            </template>
          </dd>
        </div>
      </dl>
      <p>此记录的原始 input、output、error_message 均不会显示。</p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getAdminAgentRun } from '@/api/admin'
import type { AdminAgentRun } from '@/api/admin/types'
import { useAdminQuery } from '@/composables/useAdminQuery'
import { formatDateTime } from '@/utils/datetime'
import AdminPageHeader from '@/components/admin/AdminPageHeader.vue'
import AdminStatePanel from '@/components/admin/AdminStatePanel.vue'
import AdminStatusTag from '@/components/admin/AdminStatusTag.vue'

const route = useRoute()
const router = useRouter()
const { value: run, state, message, reload } = useAdminQuery<AdminAgentRun>((signal) => getAdminAgentRun(String(route.params.runId), { signal }))
const fields = computed(() => run.value ? [
  { label: '运行 ID', value: run.value.run_id }, { label: 'Agent', value: run.value.agent_name || run.value.agent_key },
  { label: '阶段', value: run.value.stage }, { label: '状态', value: run.value.status, status: true },
  { label: '耗时(ms)', value: run.value.duration_ms }, { label: '创建时间', value: formatDateTime(run.value.created_at) },
  { label: '安全错误码', value: run.value.safe_error_code }, { label: '来源', value: run.value.content_source, status: true },
] : [])
function goAgents() { void router.push('/admin/agents') }
onMounted(() => { void reload() })
</script>

<style scoped lang="scss">
.run-card{padding:24px;border:1px solid #dce6f1;background:#fff}.run-card dl{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px;margin:0}.run-card dt{color:#748499;font-size:11px}.run-card dd{margin:7px 0 0;color:#2b4561;font-size:14px}.run-card p{margin:28px 0 0;padding-top:14px;border-top:1px solid #e6edf4;color:#728297;font-size:12px}
</style>
