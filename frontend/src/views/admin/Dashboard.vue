<template>
  <section>
    <AdminPageHeader
      title="运营总览"
      eyebrow="EVIDENCE OPERATIONS"
      description="所有指标来自当前数据库或标注的历史正式验收快照；没有数据时不会补造展示值。"
    >
      <template #actions>
        <el-button
          plain
          :icon="Refresh"
          @click="reload"
        >
          刷新
        </el-button>
      </template>
    </AdminPageHeader>
    <AdminStatePanel
      v-if="state !== 'ready'"
      :state="state"
      :message="message"
      @retry="reload"
    />
    <template v-else-if="dashboard">
      <div
        v-if="dashboard.includes_demo"
        class="demo-banner"
      >
        演示数据：当前响应包含明确标识的 Seed 记录，不代表现场真实生成。
      </div>
      <div class="metric-grid">
        <AdminMetricCard
          v-for="metric in metrics"
          :key="metric.key"
          :metric="metric"
        />
      </div>
      <section class="gate-card">
        <div class="gate-head">
          <div><p>FORMAL ACCEPTANCE / HISTORICAL</p><h3>正式验收状态轨</h3></div><AdminStatusTag
            :value="formalGate?.overall_gate || formalGate?.statuses?.PHASE4_6_EXIT_GATE"
            fallback="不可用"
          />
        </div>
        <div
          v-if="formalGate"
          class="gate-list"
        >
          <span
            v-for="key in gateKeys"
            :key="key"
          ><b>{{ key }}</b><em>{{ formalGate.statuses?.[key] || 'UNAVAILABLE' }}</em></span>
        </div>
        <p v-else>
          历史正式验收快照当前不可用，未以默认“通过”状态替代。
        </p>
      </section>
      <section class="lower-grid">
        <div class="panel">
          <div class="panel-head">
            <h3>最近失败或阻塞任务</h3><router-link to="/admin/generation-tasks">
              查看任务
            </router-link>
          </div><AdminDataTable
            v-if="recentFailures.length"
            :rows="recentFailures"
            :columns="taskColumns"
            @row-click="openTask"
          /><p
            v-else
            class="empty-copy"
          >
            当前没有安全可展示的失败任务记录。
          </p>
        </div>
        <div class="panel">
          <div class="panel-head">
            <h3>最近管理审计</h3><router-link to="/admin/audit-logs">
              查看审计
            </router-link>
          </div><AdminDataTable
            v-if="recentAudits.length"
            :rows="recentAudits"
            :columns="auditColumns"
            @row-click="openAudit"
          /><p
            v-else
            class="empty-copy"
          >
            管理操作审计尚未可用或当前无记录。
          </p>
        </div>
        <div class="panel">
          <div class="panel-head">
            <h3>最近 Agent 运行</h3><router-link to="/admin/agent-runs">
              查看运行
            </router-link>
          </div><AdminDataTable
            v-if="recentAgentRuns.length"
            :rows="recentAgentRuns"
            :columns="agentColumns"
            @row-click="openAgentRun"
          /><p
            v-else
            class="empty-copy"
          >
            当前没有安全可展示的 Agent 运行记录。
          </p>
        </div>
      </section>
      <section class="distribution-grid">
        <div class="panel">
          <h3>内容来源分布</h3><p
            v-if="sourceDistribution.length"
            class="distribution-list"
          >
            <span
              v-for="item in sourceDistribution"
              :key="item.content_source"
            >{{ item.content_source }} · {{ item.count }}</span>
          </p><p
            v-else
            class="empty-copy"
          >
            无可展示的来源统计。
          </p>
        </div>
        <div class="panel">
          <h3>质量门状态分布</h3><p
            v-if="qualityDistribution.length"
            class="distribution-list"
          >
            <span
              v-for="item in qualityDistribution"
              :key="item.status"
            >{{ item.status }} · {{ item.count }}</span>
          </p><p
            v-else
            class="empty-copy"
          >
            无可展示的质量门统计。
          </p>
        </div>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { useRouter } from 'vue-router'
import { getAdminDashboard } from '@/api/admin'
import type { AdminDashboard, AdminMetric } from '@/api/admin/types'
import { useAdminQuery } from '@/composables/useAdminQuery'
import AdminDataTable, { type AdminTableColumn } from '@/components/admin/AdminDataTable.vue'
import AdminMetricCard from '@/components/admin/AdminMetricCard.vue'
import AdminPageHeader from '@/components/admin/AdminPageHeader.vue'
import AdminStatePanel from '@/components/admin/AdminStatePanel.vue'
import AdminStatusTag from '@/components/admin/AdminStatusTag.vue'

const router = useRouter()
const { value, state, message, reload } = useAdminQuery<AdminDashboard>((signal) => getAdminDashboard({ signal }))
const dashboard = computed(() => value.value)
const metrics = computed<AdminMetric[]>(() => dashboard.value?.metrics || [])
const formalGate = computed(() => dashboard.value?.formal_gate || null)
const recentFailures = computed(() => (dashboard.value?.recent_failures || []).map((item) => item as unknown as Record<string, unknown>))
const recentAgentRuns = computed(() => (dashboard.value?.recent_agent_runs || []).map((item) => item as unknown as Record<string, unknown>))
const recentAudits = computed(() => (dashboard.value?.recent_audit_events || []).map((item) => item as unknown as Record<string, unknown>))
const sourceDistribution = computed(() => dashboard.value?.generation_sources || [])
const qualityDistribution = computed(() => dashboard.value?.review_statuses || [])
const gateKeys = ['GOAL_MODE', 'BLOCK_REASON', 'REAL_LLM', 'PHASE4_6_EXIT_GATE', 'TASK7_FORMAL_GATE']
const taskColumns: AdminTableColumn[] = [{ key: 'task_id', label: '任务 ID', minWidth: 88 }, { key: 'status', label: '状态', kind: 'status' }, { key: 'current_stage', label: '阶段' }, { key: 'updated_at', label: '更新时间', kind: 'date', minWidth: 168 }]
const auditColumns: AdminTableColumn[] = [{ key: 'event_source', label: '来源', kind: 'status' }, { key: 'action', label: '动作' }, { key: 'result', label: '结果', kind: 'status' }, { key: 'created_at', label: '时间', kind: 'date', minWidth: 168 }]
const agentColumns: AdminTableColumn[] = [{ key: 'run_id', label: '运行 ID', minWidth: 88 }, { key: 'agent_name', label: 'Agent' }, { key: 'status', label: '状态', kind: 'status' }, { key: 'created_at', label: '时间', kind: 'date', minWidth: 168 }]
function openTask(row: Record<string, unknown>) { if (typeof row.task_id === 'number') void router.push(`/admin/generation-tasks/${row.task_id}`) }
function openAudit(row: Record<string, unknown>) { if (typeof row.event_id === 'string') void router.push(`/admin/audit-logs/${encodeURIComponent(row.event_id)}`) }
function openAgentRun(row: Record<string, unknown>) { if (typeof row.run_id === 'number') void router.push(`/admin/agent-runs/${row.run_id}`) }
onMounted(() => { void reload() })
</script>

<style scoped lang="scss">
.demo-banner{margin-bottom:16px;padding:11px 14px;border-left:3px solid #9b6500;color:#7d5c14;background:#fff7e5;font-size:13px}.metric-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}.gate-card,.panel{margin-top:18px;padding:20px;border:1px solid #dce6f1;border-radius:14px;background:#fff}.gate-head,.panel-head{display:flex;align-items:center;justify-content:space-between;gap:14px}.gate-head p{margin:0 0 5px;color:#7e8da0;font-size:10px;font-weight:800;letter-spacing:.12em}.gate-head h3,.panel-head h3,.panel>h3{margin:0;color:#1c3551;font-size:15px}.gate-list{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:17px}.gate-list span{padding:10px;border:1px solid #e4ebf2;background:#f8fafc}.gate-list b{display:block;color:#718196;font-size:10px;letter-spacing:.05em}.gate-list em{display:block;margin-top:5px;color:#273f59;font-size:12px;font-style:normal;font-weight:700}.gate-card>p,.empty-copy{margin:15px 0 0;color:#78889a;font-size:13px}.lower-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px}.distribution-grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}.panel-head{margin-bottom:13px}.panel-head a{color:#286ab5;font-size:12px;text-decoration:none}.distribution-list{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0 0}.distribution-list span{padding:6px 8px;border:1px solid #e4ebf2;color:#536a82;background:#f8fafc;font-size:12px}
</style>
