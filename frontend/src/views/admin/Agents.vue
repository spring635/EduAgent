<template>
  <section>
    <AdminPageHeader
      title="Agent 运行"
      eyebrow="ACTUAL AGENT REGISTRY"
      description="清单来自实际注册的 Agent 与持久化运行日志；首期不提供配置、Prompt 或模型参数编辑。"
    />
    <AdminStatePanel
      v-if="agentState !== 'ready'"
      :state="agentState"
      :message="agentMessage"
      @retry="reloadAgents"
    />
    <template v-else>
      <div
        v-if="agents.length"
        class="agent-grid"
      >
        <article
          v-for="agent in agents"
          :key="agent.agent_key"
        >
          <div><p>{{ agent.stage || 'stage unavailable' }}</p><h3>{{ agent.agent_name }}</h3><span>{{ agent.agent_key }}</span></div><dl><div><dt>运行</dt><dd>{{ agent.run_count ?? '—' }}</dd></div><div><dt>失败</dt><dd>{{ agent.failed_count ?? '—' }}</dd></div></dl>
        </article>
      </div>
      <AdminStatePanel
        v-else
        state="empty"
        empty-title="当前没有实际 Agent 清单"
        @retry="reloadAgents"
      />
      <div class="runs">
        <AdminCollectionPage
          title="最近安全运行记录"
          eyebrow="RUN PROJECTION"
          description="仅显示状态、阶段、耗时及安全错误码。"
          :columns="columns"
          :loader="loadRuns"
          @row-click="openRun"
        />
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { getAdminAgents, getAdminAgentRuns } from '@/api/admin'
import type { AdminAgent, AdminAvailability } from '@/api/admin/types'
import { isAdminAvailability, useAdminQuery } from '@/composables/useAdminQuery'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'
import AdminPageHeader from '@/components/admin/AdminPageHeader.vue'
import AdminStatePanel from '@/components/admin/AdminStatePanel.vue'

const router = useRouter()
const { value, state: agentState, message: agentMessage, reload: reloadAgents } = useAdminQuery<AdminAvailability<AdminAgent[]>>((signal) => getAdminAgents({ signal }))
const agents = computed(() => isAdminAvailability<AdminAgent[]>(value.value) ? value.value.data || [] : [])
const columns: AdminTableColumn[] = [{ key: 'run_id', label: '运行 ID', minWidth: 88 }, { key: 'agent_name', label: 'Agent' }, { key: 'stage', label: '阶段' }, { key: 'status', label: '状态', kind: 'status' }, { key: 'duration_ms', label: '耗时(ms)' }, { key: 'created_at', label: '创建时间', kind: 'date', minWidth: 168 }]
function loadRuns(params: { page: number; page_size: number }, signal: AbortSignal) { return getAdminAgentRuns(params, { signal }) }
function openRun(row: Record<string, unknown>) { if (typeof row.run_id === 'number') void router.push(`/admin/agent-runs/${row.run_id}`) }
onMounted(() => { void reloadAgents() })
</script>

<style scoped lang="scss">
.agent-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}.agent-grid article{display:flex;justify-content:space-between;gap:16px;min-height:130px;padding:18px;border-top:3px solid #0058be;background:#fff;box-shadow:0 7px 22px rgba(28,56,93,.05)}p{margin:0;color:#718197;font-size:11px;letter-spacing:.07em}h3{margin:9px 0 4px;color:#1d3855;font-size:16px}.agent-grid span{color:#7a899b;font-size:12px}.agent-grid dl{display:flex;gap:14px;margin:0}.agent-grid dt{color:#8190a2;font-size:11px}.agent-grid dd{margin:6px 0;color:#2c4662;font-weight:700}.runs{margin-top:28px}
</style>
