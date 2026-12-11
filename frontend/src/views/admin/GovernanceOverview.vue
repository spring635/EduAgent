<template>
  <section>
    <AdminPageHeader
      title="知识治理总览"
      eyebrow="STAGE 12A READ-ONLY GOVERNANCE"
      description="只读治理视图。每个指标都回链到可复现的数据源表；Seed/Mock/demo 数据按 data_scope 隔离，不并入 production 口径。"
    />
    <AdminStatePanel
      v-if="state !== 'ready'"
      :state="state"
      :message="message"
      @retry="reload"
    />
    <template v-else-if="overview">
      <el-alert
        :closable="false"
        type="info"
        show-icon
        :title="`数据口径：${overview.provenance?.data_scope ?? 'admin_read_only_projection'} · 数据源：${(overview.provenance?.data_sources ?? []).join('、')}`"
      />
      <section class="group">
        <h3>知识</h3>
        <div class="cards">
          <AdminMetricCard :metric="{ key: 'documents_total', label: '文档总数', value: overview.knowledge.documents_total }" />
          <AdminMetricCard :metric="{ key: 'documents_formal', label: '正式文档', value: overview.knowledge.documents_formal }" />
          <AdminMetricCard :metric="{ key: 'chunks_total', label: '规范分块', value: overview.knowledge.chunks_total }" />
          <AdminMetricCard :metric="{ key: 'index_versions_total', label: '索引版本', value: overview.knowledge.index_versions_total }" />
          <AdminMetricCard :metric="{ key: 'index_versions_validated', label: '已验证索引', value: overview.knowledge.index_versions_validated }" />
          <AdminMetricCard :metric="{ key: 'retrieval_runs_total', label: '检索运行', value: overview.knowledge.retrieval_runs_total }" />
          <AdminMetricCard :metric="{ key: 'retrieval_runs_fallback', label: '含兜底检索', value: overview.knowledge.retrieval_runs_fallback }" />
          <AdminMetricCard :metric="{ key: 'lineage_total', label: '来源血缘', value: overview.knowledge.lineage_total }" />
          <AdminMetricCard :metric="{ key: 'lineage_stale_needs_review', label: '待审核血缘', value: overview.knowledge.lineage_stale_needs_review }" />
        </div>
      </section>
      <section class="group">
        <h3>任务</h3>
        <div class="cards">
          <AdminMetricCard :metric="{ key: 'generation_tasks_total', label: '生成任务', value: overview.tasks.generation_tasks_total }" />
          <AdminMetricCard :metric="{ key: 'multi_agent_tasks_total', label: '多智能体任务', value: overview.tasks.multi_agent_tasks_total }" />
          <AdminMetricCard :metric="{ key: 'multi_agent_finalized', label: '已终结多智能体', value: overview.tasks.multi_agent_finalized }" />
        </div>
      </section>
      <section class="group">
        <h3>学习</h3>
        <div class="cards">
          <AdminMetricCard :metric="{ key: 'learner_profiles_total', label: '学习者画像', value: overview.learning.learner_profiles_total }" />
          <AdminMetricCard :metric="{ key: 'mastery_snapshots_total', label: '掌握度快照', value: overview.learning.mastery_snapshots_total }" />
          <AdminMetricCard :metric="{ key: 'review_logs_total', label: '复习日志', value: overview.learning.review_logs_total }" />
          <AdminMetricCard :metric="{ key: 'review_logs_human_authored', label: '真人复习日志', value: overview.learning.review_logs_human_authored }" />
        </div>
      </section>
      <p
        v-if="overview.provenance?.reproducibility"
        class="repro"
      >
        {{ overview.provenance.reproducibility }}
      </p>
    </template>
  </section>
</template>

<script setup lang="ts">
import { onScopeDispose, ref } from 'vue'
import { getAdminGovernanceOverview } from '@/api/admin'
import type { AdminGovernanceOverview } from '@/api/admin/types'
import AdminMetricCard from '@/components/admin/AdminMetricCard.vue'
import AdminPageHeader from '@/components/admin/AdminPageHeader.vue'
import AdminStatePanel from '@/components/admin/AdminStatePanel.vue'

let active = true
let sequence = 0
let controller: AbortController | null = null
const overview = ref<AdminGovernanceOverview | null>(null)
const state = ref<'loading' | 'ready' | 'error'>('loading')
const message = ref<string | null>(null)

async function reload() {
  const current = ++sequence
  controller?.abort()
  controller = new AbortController()
  state.value = 'loading'
  message.value = null
  try {
    const data = await getAdminGovernanceOverview({ signal: controller.signal })
    if (!active || current !== sequence) return
    overview.value = data
    state.value = 'ready'
  } catch (error) {
    if (!active || current !== sequence) return
    overview.value = null
    state.value = 'error'
    message.value = error instanceof Error ? error.message : '治理总览加载失败'
  }
}

reload()
onScopeDispose(() => {
  active = false
  sequence += 1
  controller?.abort()
})
</script>

<style scoped lang="scss">
.group {
  margin-top: 20px;

  h3 {
    font-size: 15px;
    margin: 0 0 10px;
  }
}

.cards {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
  gap: 12px;
}

.repro {
  margin-top: 18px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.6;
}
</style>
