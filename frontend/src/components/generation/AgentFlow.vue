<template>
  <ContentCard title="智能体协作流程">
    <div class="agent-flow">
      <div class="agent-flow-header">
        <span class="agent-flow-count">共 {{ agents.length }} 个 Agent 协同处理</span>
        <span v-if="overallStatus" class="agent-flow-status">
          <span class="status-dot" :class="`status-dot--${overallStatus}`" />
          {{ overallStatusLabel }}
        </span>
      </div>

      <div class="agent-flow-timeline">
        <div
          v-for="(agent, index) in agents"
          :key="agent.id"
          class="agent-flow-node"
          :class="[
            `agent-flow-node--${agent.status}`,
            { 'agent-flow-node--high-risk': isHighRisk(agent) },
          ]"
        >
          <div v-if="index > 0" class="agent-flow-connector" />

          <div class="agent-node-card">
            <div class="agent-node-header">
              <div class="agent-node-icon">
                <el-icon v-if="agent.status === 'completed'"><CircleCheckFilled /></el-icon>
                <el-icon v-else-if="agent.status === 'processing'"><Loading /></el-icon>
                <el-icon v-else-if="agent.status === 'failed'"><WarningFilled /></el-icon>
                <el-icon v-else-if="agent.status === 'fallback'"><WarningFilled /></el-icon>
                <span v-else class="agent-node-dot" />
              </div>

              <div class="agent-node-title">
                <span class="agent-node-name">{{ agent.name }}</span>
                <StatusTag
                  :label="statusLabel(agent.status)"
                  :type="statusType(agent.status)"
                  size="sm"
                  dot
                />
                <StatusTag
                  v-if="agent.source"
                  :label="sourceLabel(agent.source)"
                  :type="sourceType(agent.source, agent.fallbackUsed)"
                  size="sm"
                />
                <StatusTag
                  v-if="agent.fallbackUsed"
                  label="Fallback"
                  type="warning"
                  size="sm"
                />
                <StatusTag
                  v-if="agent.riskLevel"
                  :label="riskLabel(agent.riskLevel)"
                  :type="riskType(agent.riskLevel)"
                  size="sm"
                />
              </div>

              <span v-if="agent.duration !== undefined" class="agent-node-duration">
                {{ durationLabel(agent.duration) }}
              </span>
            </div>

            <div class="agent-node-body">
              <p v-if="agent.summary" class="agent-node-summary">{{ agent.summary }}</p>

              <div v-if="agent.profileSummary" class="agent-profile-summary">
                <div class="agent-profile-row">
                  <span>画像</span>
                  <strong>
                    {{ agent.profileSummary.current_level || '基础待确认' }}
                    ·
                    {{ agent.profileSummary.recommended_difficulty || '难度待确认' }}
                  </strong>
                </div>
                <div v-if="profileWeakPoints(agent).length > 0" class="agent-profile-tags">
                  <span>短板</span>
                  <b v-for="point in profileWeakPoints(agent)" :key="point">{{ point }}</b>
                </div>
                <div v-if="profileEvidenceSources(agent).length > 0" class="agent-profile-tags">
                  <span>依据</span>
                  <b v-for="source in profileEvidenceSources(agent)" :key="source">
                    {{ evidenceSourceLabel(source) }}
                  </b>
                </div>
                <p v-if="agent.profileSummary.diagnosis_summary" class="agent-profile-note">
                  {{ agent.profileSummary.diagnosis_summary }}
                </p>
              </div>

              <div v-if="hasCollaboration(agent)" class="agent-collaboration">
                <p v-if="agent.collaborationSummary" class="agent-collaboration-summary">
                  {{ agent.collaborationSummary }}
                </p>

                <div v-if="agent.arbitration" class="agent-arbitration">
                  <span>仲裁</span>
                  <strong>{{ agent.arbitration.action_label || agent.arbitration.final_action }}</strong>
                  <p>{{ agent.arbitration.reason }}</p>
                </div>

                <p
                  v-if="agent.truthLabel || agent.collaborationMode"
                  class="agent-collaboration-truth-label"
                  data-testid="agent-truth-label"
                >
                  形态：{{ agent.truthLabel || collaborationModeLabel(agent) }}
                </p>

                <div v-if="scoreItems(agent).length > 0" class="agent-collaboration-row">
                  <span>评分</span>
                  <b v-for="score in scoreItems(agent)" :key="score.agent_key">
                    {{ shortAgentName(score.agent_name) }} {{ percentLabel(score.overall_score) }}
                  </b>
                </div>

                <div v-if="voteItems(agent).length > 0" class="agent-collaboration-row">
                  <span>投票</span>
                  <b v-for="vote in voteItems(agent)" :key="vote.agent_key">
                    {{ shortAgentName(vote.agent_name) }}：{{ vote.vote_label || vote.vote }}
                  </b>
                </div>

                <div v-if="disputeItems(agent).length > 0" class="agent-disputes">
                  <div
                    v-for="dispute in disputeItems(agent)"
                    :key="dispute.topic"
                    class="agent-dispute"
                  >
                    <StatusTag
                      :label="disputeSeverityLabel(dispute.severity)"
                      :type="disputeSeverityType(dispute.severity)"
                      size="sm"
                    />
                    <strong>{{ dispute.topic }}</strong>
                    <p>{{ dispute.decision }}</p>
                  </div>
                </div>
              </div>

              <dl class="agent-node-details">
                <template v-if="agent.modelProvider || agent.modelName">
                  <dt>模型</dt>
                  <dd>{{ modelLabel(agent) }}</dd>
                </template>

                <template v-if="agent.input">
                  <dt>输入</dt>
                  <dd>{{ agent.input }}</dd>
                </template>

                <template v-if="agent.outputSummary || agent.output">
                  <dt>输出</dt>
                  <dd>{{ agent.outputSummary || agent.output }}</dd>
                </template>

                <template v-if="agent.fallbackReason">
                  <dt>Fallback 原因</dt>
                  <dd>{{ agent.fallbackReason }}</dd>
                </template>

                <template v-if="agent.errorMessage">
                  <dt>错误</dt>
                  <dd class="agent-node-error">{{ agent.errorMessage }}</dd>
                </template>
              </dl>
            </div>
          </div>
        </div>
      </div>
    </div>
  </ContentCard>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { CircleCheckFilled, Loading, WarningFilled } from '@element-plus/icons-vue'
import { ContentCard, StatusTag } from '@/components/common'
import type { AgentNode, AgentStatus } from '@/types/generation'
import type { StatusType } from '@/types/common'

const props = defineProps<{
  agents: AgentNode[]
}>()

const statusLabelMap: Record<AgentStatus, string> = {
  waiting: '等待中',
  processing: '处理中',
  completed: '已完成',
  failed: '失败',
  fallback: '已降级',
}

const statusTypeMap: Record<AgentStatus, StatusType> = {
  waiting: 'default',
  processing: 'info',
  completed: 'success',
  failed: 'danger',
  fallback: 'warning',
}

const sourceLabelMap: Record<string, string> = {
  llm: 'LLM',
  rules: '规则',
  mock: 'Mock',
  fallback: 'Fallback',
}

const statusLabel = (status: AgentStatus) => statusLabelMap[status]
const statusType = (status: AgentStatus) => statusTypeMap[status]

const sourceLabel = (source: string) => sourceLabelMap[source] ?? source

// 11A: 协同形态人类可读标签（与 AgentCollaborationPanel 口径一致）。
function collaborationModeLabel(agent: AgentNode): string {
  const mode = agent.collaborationMode
  if (!mode) return '协同决策记录'
  const labelMap: Record<string, string> = {
    rule_derived: '规则推导',
    single_llm_synthesis: '单模型综合',
    mock: 'Mock 数据',
    multi_agent_independent: '真实多智能体独立辩论',
    unknown: '形态未知',
  }
  return labelMap[mode] ?? '协同决策记录'
}

const sourceType = (source: string, fallbackUsed?: boolean): StatusType => {
  if (fallbackUsed || source === 'fallback') return 'warning'
  if (source === 'llm') return 'success'
  if (source === 'mock') return 'info'
  return 'default'
}

const riskLabelMap: Record<string, string> = {
  low: '低风险',
  medium: '中风险',
  high: '高风险',
}

const riskLabel = (riskLevel: string) => riskLabelMap[riskLevel] ?? riskLevel

const riskType = (riskLevel: string): StatusType => {
  if (riskLevel === 'low') return 'success'
  if (riskLevel === 'high') return 'danger'
  return 'warning'
}

const isHighRisk = (agent: AgentNode) => agent.riskLevel === 'high'

const durationLabel = (duration: number) => {
  if (duration < 1) return `${Math.round(duration * 1000)}ms`
  return `${duration}s`
}

const modelLabel = (agent: AgentNode) => {
  return [agent.modelProvider, agent.modelName].filter(Boolean).join(' / ')
}

const profileWeakPoints = (agent: AgentNode) => {
  return (agent.profileWeakPoints?.length ? agent.profileWeakPoints : agent.profileSummary?.weak_points ?? []).slice(0, 5)
}

const profileEvidenceSources = (agent: AgentNode) => {
  return (agent.profileEvidenceSources ?? []).slice(0, 6)
}

const evidenceSourceLabelMap: Record<string, string> = {
  learner_profile: '画像',
  questionnaire: '问卷',
  learning_record: '学习记录',
  test_submission: '测评',
  practice_submission: '实操',
  user_feedback: '反馈',
}

const evidenceSourceLabel = (source: string) => evidenceSourceLabelMap[source] ?? source

const hasCollaboration = (agent: AgentNode) => Boolean(
  agent.collaborationSummary
  || agent.arbitration
  || agent.scores?.length
  || agent.votes?.length
  || agent.disputes?.length,
)

const scoreItems = (agent: AgentNode) => (agent.scores ?? []).slice(0, 6)
const voteItems = (agent: AgentNode) => (agent.votes ?? []).slice(0, 6)
const disputeItems = (agent: AgentNode) => (agent.disputes ?? []).slice(0, 3)

const percentLabel = (value: number) => `${Math.round(Math.max(0, Math.min(value, 1)) * 100)}%`

const shortAgentName = (name: string) => {
  return name.replace(/\s*Agent\s*/i, '').replace('智能体', '')
}

const disputeSeverityLabel = (severity: string) => {
  if (severity === 'high') return '高争议'
  if (severity === 'low') return '低争议'
  return '中争议'
}

const disputeSeverityType = (severity: string): StatusType => {
  if (severity === 'high') return 'danger'
  if (severity === 'low') return 'info'
  return 'warning'
}

const overallStatus = computed(() => {
  const statuses = props.agents.map((agent) => agent.status)
  if (statuses.includes('failed')) return 'failed'
  if (statuses.includes('processing')) return 'processing'
  if (statuses.includes('fallback')) return 'fallback'
  if (statuses.length > 0 && statuses.every((status) => status === 'completed')) return 'completed'
  if (statuses.length === 0 || statuses.every((status) => status === 'waiting')) return 'waiting'
  return 'processing'
})

const overallStatusLabel = computed(() => {
  const map: Record<string, string> = {
    waiting: '等待开始',
    processing: '正在生成中...',
    completed: '生成完成',
    failed: '生成失败',
    fallback: '部分步骤已降级',
  }
  return map[overallStatus.value] || ''
})
</script>

<style scoped lang="scss">
.agent-flow {
  padding: var(--space-sm) 0;
}

.agent-flow-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-base);
  margin-bottom: var(--space-md);
}

.agent-flow-count {
  font-size: 14px;
  color: var(--text-tertiary);
}

.agent-flow-status {
  display: flex;
  align-items: center;
  gap: var(--space-xs);
  font-size: 14px;
  font-weight: 600;
  color: var(--text-secondary);
}

.status-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  display: inline-block;

  &--waiting { background: var(--border-normal); }
  &--processing {
    background: var(--primary-color);
    animation: pulse 1.5s ease-in-out infinite;
  }
  &--completed { background: var(--success-color); }
  &--failed { background: var(--danger-color); }
  &--fallback { background: var(--warning-color); }
}

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.4; }
}

.agent-flow-timeline {
  display: flex;
  flex-direction: column;
  gap: var(--space-base);
}

.agent-flow-node {
  display: flex;
  align-items: flex-start;
  gap: var(--space-base);
}

.agent-flow-connector {
  width: 2px;
  height: 16px;
  background: var(--border-light);
  margin-left: 23px;
  flex-shrink: 0;
}

.agent-node-card {
  flex: 1;
  min-width: 0;
  padding: var(--space-base) var(--space-md);
  background: var(--bg-subtle);
  border-radius: var(--radius-base);
  border-left: 3px solid var(--border-light);
  transition: all 0.2s ease;
}

.agent-flow-node--processing .agent-node-card {
  background: var(--bg-light-blue);
  border-left-color: var(--primary-color);
}

.agent-flow-node--completed .agent-node-card {
  background: #dcfce7;
  border-left-color: var(--success-color);
}

.agent-flow-node--fallback .agent-node-card {
  background: #fff7ed;
  border-left-color: var(--warning-color);
}

.agent-flow-node--high-risk .agent-node-card {
  background: #fff7ed;
  border-left-color: var(--warning-color);
}

.agent-flow-node--failed .agent-node-card {
  background: #fee2e2;
  border-left-color: var(--danger-color);
}

.agent-node-header {
  display: flex;
  align-items: flex-start;
  gap: var(--space-base);
}

.agent-node-icon {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  font-size: 16px;
  color: white;
  background: var(--border-normal);
}

.agent-flow-node--processing .agent-node-icon {
  background: var(--primary-color);
}

.agent-flow-node--completed .agent-node-icon {
  background: var(--success-color);
}

.agent-flow-node--fallback .agent-node-icon {
  background: var(--warning-color);
}

.agent-flow-node--high-risk .agent-node-icon {
  background: var(--warning-color);
}

.agent-flow-node--failed .agent-node-icon {
  background: var(--danger-color);
}

.agent-node-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: white;
}

.agent-node-title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-xs);
  flex: 1;
  min-width: 0;
}

.agent-node-name {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
  overflow-wrap: anywhere;
}

.agent-node-duration {
  font-size: 12px;
  color: var(--text-tertiary);
  flex-shrink: 0;
  white-space: nowrap;
  padding-top: 3px;
}

.agent-node-body {
  margin: var(--space-xs) 0 0 40px;
}

.agent-node-summary {
  font-size: 13px;
  color: var(--text-secondary);
  margin: 0 0 var(--space-xs);
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.agent-profile-summary {
  display: flex;
  flex-direction: column;
  gap: var(--space-xs);
  margin-bottom: var(--space-sm);
  padding: var(--space-sm) var(--space-base);
  border: 1px solid #bfdbfe;
  border-radius: var(--radius-base);
  background: #eff6ff;
}

.agent-profile-row,
.agent-profile-tags {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-xs);
  font-size: 12px;
  color: var(--text-secondary);
}

.agent-profile-row span,
.agent-profile-tags span {
  color: var(--text-tertiary);
}

.agent-profile-row strong {
  color: var(--text-primary);
  font-weight: 600;
}

.agent-profile-tags b {
  padding: 2px 6px;
  border-radius: var(--radius-pill);
  background: white;
  color: var(--primary-color);
  font-weight: 500;
}

.agent-profile-note {
  margin: 0;
  color: var(--text-secondary);
  font-size: 12px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.agent-collaboration {
  display: flex;
  flex-direction: column;
  gap: var(--space-xs);
  margin-bottom: var(--space-sm);
  padding: var(--space-sm) var(--space-base);
  border: 1px solid #bbf7d0;
  border-radius: var(--radius-base);
  background: #f0fdf4;
}

.agent-collaboration-summary {
  margin: 0;
  color: var(--text-secondary);
  font-size: 12px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.agent-arbitration {
  display: grid;
  grid-template-columns: 44px minmax(0, 1fr);
  gap: 2px var(--space-xs);
  font-size: 12px;
  color: var(--text-secondary);
}

.agent-arbitration span,
.agent-collaboration-row span {
  color: var(--text-tertiary);
}

.agent-arbitration strong {
  color: var(--success-color);
  font-weight: 700;
  overflow-wrap: anywhere;
}

.agent-arbitration p {
  grid-column: 2;
  margin: 0;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.agent-collaboration-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-xs);
  font-size: 12px;
  color: var(--text-secondary);
}

.agent-collaboration-row b {
  padding: 2px 6px;
  border-radius: var(--radius-pill);
  background: white;
  color: #15803d;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.agent-disputes {
  display: flex;
  flex-direction: column;
  gap: var(--space-xs);
}

.agent-dispute {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: start;
  gap: 4px var(--space-xs);
  font-size: 12px;
  color: var(--text-secondary);
}

.agent-dispute strong {
  color: var(--text-primary);
  font-weight: 600;
  overflow-wrap: anywhere;
}

.agent-dispute p {
  grid-column: 2;
  margin: 0;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.agent-node-details {
  display: grid;
  grid-template-columns: 76px minmax(0, 1fr);
  gap: 4px var(--space-sm);
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
}

.agent-node-details dt {
  color: var(--text-tertiary);
}

.agent-node-details dd {
  margin: 0;
  color: var(--text-secondary);
  overflow-wrap: anywhere;
}

.agent-node-error {
  color: var(--danger-color);
}

@media (max-width: 640px) {
  .agent-flow-header,
  .agent-node-header {
    align-items: flex-start;
    flex-direction: column;
  }

  .agent-node-body {
    margin-left: 0;
  }

  .agent-node-details {
    grid-template-columns: 1fr;
  }

  .agent-arbitration,
  .agent-dispute {
    grid-template-columns: 1fr;
  }

  .agent-arbitration p,
  .agent-dispute p {
    grid-column: 1;
  }
}
</style>
