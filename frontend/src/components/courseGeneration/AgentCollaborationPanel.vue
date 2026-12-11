<template>
  <section
    class="agent-collaboration-page"
    aria-labelledby="agent-collaboration-title"
  >
    <div class="agent-collaboration-page__inner">
      <header class="agent-collaboration-hero">
        <button
          type="button"
          class="agent-collaboration-hero__back"
          data-testid="back-to-generation"
          @click="emit('back')"
        >
          <el-icon aria-hidden="true">
            <ArrowLeft />
          </el-icon>
          返回生成概览
        </button>

        <h1 id="agent-collaboration-title">
          {{ pageTitle }}
        </h1>
        <p>
          <span class="agent-collaboration-hero__goal-label">目标：</span>
          {{ publicGoal }}
        </p>
      </header>

      <div
        v-if="userAction"
        class="agent-collaboration-notice"
        :data-action="userAction.code"
        role="status"
      >
        <span>{{ userAction.message }}</span>
        <button
          v-if="userAction.retryable"
          type="button"
          @click="emit('retry')"
        >
          重新读取
        </button>
      </div>

      <div
        class="collaboration-dashboard"
        data-testid="collaboration-layout"
      >
        <aside
          class="collaboration-progress-card"
          data-testid="collaboration-rail-progress"
          aria-label="课程生成协作进度"
        >
          <div class="collaboration-progress-card__summary">
            <div
              class="collaboration-progress-ring"
              data-testid="collaboration-progress"
              :aria-label="`课程生成进度 ${progressPercent}%`"
            >
              <el-progress
                type="circle"
                :percentage="progressPercent"
                :width="88"
                :stroke-width="5"
                :show-text="false"
              />
              <strong>{{ progressPercent }}%</strong>
            </div>

            <div class="collaboration-progress-copy">
              <h2>{{ progressHeading }}</h2>
              <p>{{ progressSummary }}</p>
            </div>
          </div>

          <div class="collaboration-stage-scroll" aria-label="课程生成阶段">
            <ol class="collaboration-stage-track">
              <li
                v-for="(stage, index) in displayStages"
                :key="stage.code"
                class="collaboration-stage-step"
                :class="`collaboration-stage-step--${stage.visualState}`"
                data-testid="collaboration-stage"
              >
                <span
                  class="collaboration-stage-step__marker"
                  aria-hidden="true"
                >
                  <el-icon v-if="stage.visualState === 'complete'"><Check /></el-icon>
                  <span v-else>{{ index + 1 }}</span>
                </span>
                <span
                  v-if="index < displayStages.length - 1"
                  class="collaboration-stage-step__connector"
                  aria-hidden="true"
                />
                <div>
                  <strong>{{ stage.title }}</strong>
                  <small>{{ statusLabel(stage.status) }}</small>
                </div>
              </li>
            </ol>
          </div>
        </aside>

        <section
          class="collaboration-detail-card"
          data-testid="collaboration-activity-stream"
        >
          <button
            type="button"
            class="collaboration-detail-card__toggle"
            :aria-expanded="agentDetailsOpen"
            @click="agentDetailsOpen = !agentDetailsOpen"
          >
            <span class="collaboration-detail-card__title">
              <el-icon aria-hidden="true"><UserFilled /></el-icon>
              智能体协作动态
            </span>
            <el-icon aria-hidden="true">
              <ArrowUp v-if="agentDetailsOpen" />
              <ArrowDown v-else />
            </el-icon>
          </button>

          <div
            v-show="agentDetailsOpen"
            ref="agentStreamRef"
            class="collaboration-detail-card__body"
            data-testid="agent-details"
          >
            <p class="collaboration-detail-card__intro">
              以下仅展示当前任务真实返回的阶段和公开状态，不展示内部推理或工程字段。
            </p>

            <div class="collaboration-agent-stream">
              <article
                v-for="entry in agentEntries"
                :key="entry.key"
                class="collaboration-agent-row"
              >
                <span
                  class="collaboration-agent-row__icon"
                  :class="`collaboration-agent-row__icon--${entry.tone}`"
                  aria-hidden="true"
                >
                  <el-icon><component :is="entry.icon" /></el-icon>
                </span>

                <div class="collaboration-agent-row__copy">
                  <strong>{{ entry.name }}</strong>
                  <p>{{ entry.description }}</p>
                </div>

                <span
                  class="collaboration-agent-row__status"
                  :class="`collaboration-agent-row__status--${entry.statusTone}`"
                >
                  {{ entry.statusLabel }}
                </span>
              </article>
            </div>

            <section
              v-if="hasDecisionConclusion"
              class="collaboration-conclusion"
            >
              <button
                type="button"
                class="collaboration-conclusion__toggle"
                data-testid="decision-toggle"
                :aria-expanded="decisionDetailsOpen"
                @click="decisionDetailsOpen = !decisionDetailsOpen"
              >
                <span>
                  <el-icon aria-hidden="true"><CircleCheck /></el-icon>
                  协作结论
                </span>
                <el-icon aria-hidden="true">
                  <ArrowUp v-if="decisionDetailsOpen" />
                  <ArrowDown v-else />
                </el-icon>
              </button>

              <div
                v-if="decisionDetailsOpen"
                class="collaboration-conclusion__details"
                data-testid="decision-details"
              >
                <div
                  v-if="decisionScores.length"
                  class="collaboration-conclusion__group"
                >
                  <h3>智能体评分</h3>
                  <ul>
                    <li
                      v-for="score in decisionScores"
                      :key="`${score.agent_key}-${score.agent_name}`"
                    >
                      <strong>{{ publicAgentName(score.agent_name) }}</strong>
                      <span>{{ formatScore(score.overall_score) }} 分</span>
                    </li>
                  </ul>
                </div>

                <div
                  v-if="decisionDisputes.length"
                  class="collaboration-conclusion__group"
                >
                  <h3>争议结论</h3>
                  <ul>
                    <li
                      v-for="(dispute, index) in decisionDisputes"
                      :key="`${dispute.topic}-${index}`"
                    >
                      <strong>{{ publicParticipants(dispute.participants) }}</strong>
                      <span>{{ dispute.decision }}</span>
                    </li>
                  </ul>
                </div>

                <div
                  v-if="decisionVotes.length"
                  class="collaboration-conclusion__group"
                >
                  <h3>投票意见</h3>
                  <ul>
                    <li
                      v-for="vote in decisionVotes"
                      :key="`${vote.agent_key}-${vote.agent_name}`"
                    >
                      <strong>{{ publicAgentName(vote.agent_name) }} · {{ vote.vote_label }}</strong>
                      <span>{{ vote.reason }}</span>
                    </li>
                  </ul>
                </div>

                <div
                  v-if="decisionArbitration"
                  class="collaboration-conclusion__group collaboration-conclusion__group--final"
                >
                  <h3>最终建议</h3>
                  <p>
                    <strong>{{ decisionArbitration.action_label }}</strong>
                    <span>{{ decisionArbitration.reason }}</span>
                  </p>
                </div>
              </div>
            </section>
          </div>
        </section>

        <aside
          class="collaboration-insight-card"
          data-testid="collaboration-insight-rail"
          aria-label="协作概览"
        >
          <header>
            <span><el-icon aria-hidden="true"><Connection /></el-icon></span>
            <div>
              <h2>协作概览</h2>
              <p>随当前任务状态同步</p>
            </div>
          </header>

          <div class="collaboration-count-card">
            <el-icon aria-hidden="true"><MagicStick /></el-icon>
            <div>
              <strong>{{ collaborationHeading }}</strong>
              <span data-testid="collaboration-agent-count">{{ collaborationCountText }}</span>
            </div>
          </div>

          <dl class="collaboration-insight-list">
            <div>
              <dt>当前阶段</dt>
              <dd>{{ currentDisplayStage?.title || '正在同步' }}</dd>
            </div>
            <div>
              <dt>任务状态</dt>
              <dd>{{ taskStatusLabel }}</dd>
            </div>
            <div>
              <dt>实际进度</dt>
              <dd>{{ progressPercent }}%</dd>
            </div>
          </dl>

          <p class="collaboration-insight-note">
            页面只依据任务进度与智能体状态更新，不使用预设动画模拟生成进度。
          </p>

          <button
            v-if="result?.status === 'completed'"
            type="button"
            class="collaboration-primary-action"
            data-testid="open-generated-course"
            @click="emit('open-result', result.course_id)"
          >
            查看生成课程
          </button>
        </aside>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch, type Component } from 'vue'
import {
  Aim,
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  Check,
  CircleCheck,
  Connection,
  DocumentChecked,
  EditPen,
  Finished,
  MagicStick,
  RefreshRight,
  Search,
  Share,
  Tickets,
  User,
  UserFilled,
} from '@element-plus/icons-vue'
import type { AgentProgressStatus } from '@/api/generation'
import type { GenerationUserAction } from '@/composables/useGenerationTask'
import type {
  AgentDecisionArbitration,
  AgentDecisionDispute,
  AgentDecisionScore,
  AgentDecisionVote,
} from '@/types/generation'
import type {
  GenerationAgentSnapshot,
  GenerationResultSnapshot,
  GenerationTaskSnapshot,
} from './generation-panel-types'

interface StageDefinition {
  code: string
  title: string
  description: string
  runningSummary: string
  icon: Component
  tone: 'blue' | 'green' | 'cyan' | 'purple' | 'orange'
}

interface DisplayStage extends StageDefinition {
  agent: GenerationAgentSnapshot | null
  status: AgentProgressStatus
  visualState: 'complete' | 'running' | 'waiting' | 'failed' | 'cancelled'
}

interface AgentEntry {
  key: string
  name: string
  description: string
  icon: Component
  tone: StageDefinition['tone']
  statusLabel: string
  statusTone: 'success' | 'running' | 'neutral' | 'danger' | 'cancelled'
}

const props = withDefaults(defineProps<{
  task: GenerationTaskSnapshot
  agentProgress: GenerationAgentSnapshot[]
  result: GenerationResultSnapshot | null
  userAction?: GenerationUserAction | null
  goal: string
}>(), {
  userAction: null,
})

const emit = defineEmits<{
  back: []
  retry: []
  'open-result': [courseId: number]
}>()

const agentDetailsOpen = ref(true)
const decisionDetailsOpen = ref(false)

const agentStreamRef = ref<HTMLElement | null>(null)
let scrollSaveTimer: number | undefined

const scrollStorageKey = computed(() => `collab_scroll_${props.task.task_id}`)
const outlineStorageKey = computed(() => `collab_outline_${props.task.task_id}`)

function saveScrollPosition() {
  if (!agentStreamRef.value || typeof window === 'undefined') return
  try {
    sessionStorage.setItem(
      scrollStorageKey.value,
      String(window.scrollY),
    )
  } catch {
    // ignore storage errors
  }
}

function handleScroll() {
  if (scrollSaveTimer !== undefined) {
    window.clearTimeout(scrollSaveTimer)
  }
  scrollSaveTimer = window.setTimeout(saveScrollPosition, 150)
}

function restoreScrollPosition() {
  if (typeof window === 'undefined') return
  try {
    const raw = sessionStorage.getItem(scrollStorageKey.value)
    const pos = raw ? Number(raw) : 0
    if (Number.isFinite(pos) && pos > 0) {
      window.scrollTo({ top: pos, behavior: 'auto' })
    }
  } catch {
    // ignore storage errors
  }
}

function saveOutlineState() {
  if (typeof window === 'undefined') return
  try {
    sessionStorage.setItem(
      outlineStorageKey.value,
      JSON.stringify({
        agentDetailsOpen: agentDetailsOpen.value,
        decisionDetailsOpen: decisionDetailsOpen.value,
      }),
    )
  } catch {
    // ignore storage errors
  }
}

function restoreOutlineState() {
  if (typeof window === 'undefined') return
  try {
    const raw = sessionStorage.getItem(outlineStorageKey.value)
    if (!raw) return
    const parsed = JSON.parse(raw) as { agentDetailsOpen?: unknown; decisionDetailsOpen?: unknown }
    if (typeof parsed.agentDetailsOpen === 'boolean') {
      agentDetailsOpen.value = parsed.agentDetailsOpen
    }
    if (typeof parsed.decisionDetailsOpen === 'boolean') {
      decisionDetailsOpen.value = parsed.decisionDetailsOpen
    }
  } catch {
    // ignore parse errors
  }
}

watch([agentDetailsOpen, decisionDetailsOpen], saveOutlineState)

onMounted(() => {
  restoreOutlineState()
  if (typeof window !== 'undefined') {
    window.addEventListener('scroll', handleScroll, { passive: true })
    // restore scroll after layout settles
    window.requestAnimationFrame(() => {
      restoreScrollPosition()
    })
  }
})

onBeforeUnmount(() => {
  saveScrollPosition()
  saveOutlineState()
  if (typeof window !== 'undefined') {
    window.removeEventListener('scroll', handleScroll)
    if (scrollSaveTimer !== undefined) {
      window.clearTimeout(scrollSaveTimer)
      scrollSaveTimer = undefined
    }
  }
})

const standardStages: StageDefinition[] = [
  {
    code: 'target_recognition',
    title: '目标理解',
    description: '解析你的学习目标，明确课程边界与核心能力要求。',
    runningSummary: '正在解析你的学习目标，明确课程范围与能力要求…',
    icon: Aim,
    tone: 'blue',
  },
  {
    code: 'profile_diagnosis',
    title: '学习画像分析',
    description: '分析你的背景与需求，识别知识基础与学习偏好。',
    runningSummary: '正在分析你的背景与需求，确定适合的学习路径…',
    icon: User,
    tone: 'green',
  },
  {
    code: 'retrieval',
    title: '知识检索',
    description: '从课程知识库中匹配与当前章节相关的有效知识。',
    runningSummary: '正在从知识库中匹配与课程相关的高质量内容…',
    icon: Search,
    tone: 'blue',
  },
  {
    code: 'planning',
    title: '课程规划',
    description: '规划课程结构与章节顺序，设计学习路径与重点分配。',
    runningSummary: '正在规划课程结构、章节顺序与学习重点…',
    icon: Tickets,
    tone: 'purple',
  },
  {
    code: 'content_generation',
    title: '内容生成',
    description: '基于优质知识生成讲解内容、案例与图示学习材料。',
    runningSummary: '正在生成课程讲解、案例与配套学习材料…',
    icon: EditPen,
    tone: 'orange',
  },
  {
    code: 'assessment',
    title: '练习与测评',
    description: '生成随堂练习与阶段测评，帮助检验并巩固知识。',
    runningSummary: '正在设计随堂练习与阶段测评…',
    icon: DocumentChecked,
    tone: 'blue',
  },
  {
    code: 'review',
    title: '质量审核',
    description: '审核内容的准确性、完整性与一致性，确保课程质量。',
    runningSummary: '正在审核课程内容的准确性、完整性与一致性…',
    icon: Finished,
    tone: 'purple',
  },
  {
    code: 'decision',
    title: '学习决策',
    description: '综合评估后优化课程难度与呈现，形成最终学习方案。',
    runningSummary: '正在综合评估课程质量并形成最终学习方案…',
    icon: Share,
    tone: 'green',
  },
]

const correctionStage: StageDefinition = {
  code: 'correction',
  title: '必要修正',
  description: '根据审核结论修正必要内容，确保课程满足学习要求。',
  runningSummary: '正在根据审核结论修正必要的课程内容…',
  icon: RefreshRight,
  tone: 'orange',
}

const terminalStageCodes = new Set(['completed', 'failed', 'cancelled'])
const standardStageCodes = new Set(standardStages.map((stage) => stage.code))

const progressPercent = computed(() => {
  const value = Number(props.task.progress)
  if (!Number.isFinite(value)) return 0
  return Math.min(100, Math.max(0, Math.round(value)))
})

const publicGoal = computed(() => (
  props.goal.trim() || '正在根据你的学习目标生成个性化课程'
))

const pageTitle = computed(() => {
  if (props.task.status === 'completed') return '课程生成完成'
  if (props.task.status === 'failed') return '课程生成需要处理'
  if (props.task.status === 'cancelled') return '课程生成已取消'
  return '正在为你生成课程'
})

const progressHeading = computed(() => {
  if (props.task.status === 'completed') return '课程已生成'
  if (props.task.status === 'failed') return '课程生成未完成'
  if (props.task.status === 'cancelled') return '课程生成已取消'
  return '课程生成中'
})

const taskStatusLabel = computed(() => ({
  created: '等待开始',
  running: '进行中',
  completed: '已完成',
  failed: '需处理',
  cancelled: '已取消',
}[props.task.status] || '同步中'))

const collaborationHeading = computed(() => {
  if (props.task.status === 'completed') return '多智能体协作完成'
  if (props.task.status === 'failed') return '协作需要处理'
  if (props.task.status === 'cancelled') return '协作已取消'
  return '多智能体协作中'
})

const collaborationCountText = computed(() => {
  if (!props.agentProgress.length) return '0 个智能体，协作信息正在同步'
  return `${props.agentProgress.length} 个智能体协同工作，确保课程质量`
})

const displayStages = computed<DisplayStage[]>(() => {
  const rawCodes = props.agentProgress
    .map((agent) => String(agent.stage_code || '').trim())
    .filter(Boolean)
  const currentCode = String(props.task.current_stage || '').trim()
  const hasCorrection = rawCodes.includes('correction') || currentCode === 'correction'
  const definitions = [...standardStages]
  if (hasCorrection) definitions.splice(definitions.length - 1, 0, correctionStage)

  const knownCodes = new Set([...standardStageCodes, 'correction'])
  const unknownCodes = [...new Set([
    ...rawCodes,
    ...(currentCode ? [currentCode] : []),
  ])].filter((code) => !knownCodes.has(code) && !terminalStageCodes.has(code))

  for (const code of unknownCodes) {
    const agent = props.agentProgress.find((item) => String(item.stage_code) === code)
    definitions.push({
      code,
      title: publicUnknownStageName(agent, code),
      description: '参与课程生成协作，完成当前任务所需的专业处理。',
      runningSummary: '正在协同处理当前课程生成任务…',
      icon: Connection,
      tone: 'blue',
    })
  }

  return definitions.map((definition) => {
    const agent = props.agentProgress.find(
      (item) => String(item.stage_code) === definition.code,
    ) ?? null
    const status = resolveStageStatus(definition.code, agent)
    return {
      ...definition,
      agent,
      status,
      visualState: visualState(status),
    }
  })
})

const currentDisplayStage = computed(() => (
  displayStages.value.find((stage) => stage.code === String(props.task.current_stage))
    ?? displayStages.value.find((stage) => stage.status === 'running')
    ?? null
))

const progressSummary = computed(() => {
  if (props.task.status === 'completed') return '所有协作阶段已结束，课程内容已经整理完成。'
  if (props.task.status === 'failed') return '生成流程未能完成，请根据页面提示处理后再继续。'
  if (props.task.status === 'cancelled') return '本次生成已取消，你可以返回生成概览重新开始。'
  if (!currentDisplayStage.value) return '正在同步最新协作进度，请稍候…'
  return `正在进行「${currentDisplayStage.value.title}」阶段，${currentDisplayStage.value.runningSummary}`
})

const agentEntries = computed<AgentEntry[]>(() => displayStages.value.map((stage, index) => ({
  key: `${stage.code}-${stage.agent?.agent_key || index}`,
  name: publicStageAgentName(stage),
  description: stage.description,
  icon: stage.icon,
  tone: stage.tone,
  statusLabel: statusLabel(stage.status),
  statusTone: statusTone(stage.status),
})))

const decisionAgent = computed(() => props.agentProgress.find(
  (agent) => String(agent.stage_code) === 'decision',
) ?? null)
const decisionScores = computed<AgentDecisionScore[]>(() => decisionAgent.value?.scores ?? [])
const decisionDisputes = computed<AgentDecisionDispute[]>(() => decisionAgent.value?.disputes ?? [])
const decisionVotes = computed<AgentDecisionVote[]>(() => decisionAgent.value?.votes ?? [])
const decisionArbitration = computed<AgentDecisionArbitration | null>(
  () => decisionAgent.value?.arbitration ?? null,
)
const hasDecisionConclusion = computed(() => Boolean(
  decisionScores.value.length
  || decisionDisputes.value.length
  || decisionVotes.value.length
  || decisionArbitration.value,
))

function resolveStageStatus(
  code: string,
  agent: GenerationAgentSnapshot | null,
): AgentProgressStatus {
  if (agent?.status) return agent.status
  if (String(props.task.current_stage) !== code) return 'waiting'
  if (props.task.status === 'failed') return 'failed'
  if (props.task.status === 'cancelled') return 'cancelled'
  if (props.task.status === 'running' || props.task.status === 'created') return 'running'
  return 'waiting'
}

function visualState(status: AgentProgressStatus): DisplayStage['visualState'] {
  if (status === 'success' || status === 'fallback' || status === 'skipped') return 'complete'
  if (status === 'running') return 'running'
  if (status === 'failed') return 'failed'
  if (status === 'cancelled') return 'cancelled'
  return 'waiting'
}

function statusLabel(status: AgentProgressStatus) {
  const labels: Record<AgentProgressStatus, string> = {
    success: '已完成',
    running: '进行中',
    waiting: '待开始',
    fallback: '稳定完成',
    skipped: '无需执行',
    failed: '需处理',
    cancelled: '已取消',
  }
  return labels[status] ?? '待开始'
}

function statusTone(status: AgentProgressStatus): AgentEntry['statusTone'] {
  if (status === 'success' || status === 'fallback') return 'success'
  if (status === 'running') return 'running'
  if (status === 'failed') return 'danger'
  if (status === 'cancelled') return 'cancelled'
  return 'neutral'
}

function publicUnknownStageName(agent: GenerationAgentSnapshot | undefined, code: string) {
  const candidate = agent?.display_name?.trim() || agent?.agent_name?.trim()
  if (candidate && !candidate.includes('_')) return candidate
  return `协作阶段 ${code.replace(/_/g, ' ')}`
}

function publicStageAgentName(stage: DisplayStage) {
  const candidate = stage.agent?.display_name?.trim() || stage.agent?.agent_name?.trim()
  if (candidate && !candidate.includes('_')) return candidate
  return stage.title
}

function publicAgentName(name: string) {
  const candidate = name.trim()
  const definition = standardStages.find((stage) => stage.code === candidate)
  return definition?.title || (candidate.includes('_') ? candidate.replace(/_/g, ' ') : candidate)
}

function publicParticipants(participants: readonly string[]) {
  if (!participants.length) return '相关智能体'
  return participants.map(publicAgentName).join('、')
}

function formatScore(score: number) {
  if (!Number.isFinite(score)) return '—'
  return Number.isInteger(score) ? String(score) : score.toFixed(1)
}
</script>

<style scoped lang="scss">
.agent-collaboration-page {
  min-height: calc(100vh - var(--ea-header-height) - var(--ea-footer-min-height));
  color: var(--ea-text-primary);
  background: linear-gradient(180deg, #f5f8ff 0, #fff 360px);
}

.agent-collaboration-page__inner {
  width: min(var(--ea-user-page-max-width), calc(100% - 40px));
  margin: 0 auto;
  padding: 31px 0 14px;
}

.agent-collaboration-hero {
  position: relative;
  text-align: left;
}

.agent-collaboration-hero__back {
  position: static;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: var(--ea-text-tertiary);
  font-size: 13px;
  line-height: 22px;
  transition: color 0.18s ease;
}

.agent-collaboration-hero__back:hover {
  color: var(--ea-primary);
}

.agent-collaboration-hero h1 {
  margin: 9px 0 0;
  color: #0b1224;
  font-size: 34px;
  font-weight: 700;
  line-height: 47px;
}

.agent-collaboration-hero p {
  margin: 3px 0 0;
  overflow: hidden;
  color: var(--ea-text-secondary);
  font-size: 15px;
  line-height: 27px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.agent-collaboration-hero__goal-label {
  color: #52627a;
}

.agent-collaboration-notice {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 40px;
  margin-top: 14px;
  padding: 8px 14px;
  color: #7c4a03;
  font-size: 13px;
  border: 1px solid #f6c96b;
  border-radius: var(--ea-radius-control);
  background: #fff8e7;
}

.agent-collaboration-notice button {
  color: var(--ea-primary);
  font-weight: 600;
}

.collaboration-progress-card,
.collaboration-detail-card {
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-md);
  background: #fff;
  box-shadow: var(--ea-shadow-card);
}

.collaboration-progress-card {
  height: 214px;
  margin-top: 23px;
  padding: 24px 23px 17px;
}

.collaboration-progress-card__summary {
  display: grid;
  grid-template-columns: 92px minmax(0, 1fr) auto;
  align-items: center;
  gap: 24px;
}

.collaboration-progress-ring {
  position: relative;
  display: grid;
  width: 88px;
  height: 88px;
  place-items: center;
}

.collaboration-progress-ring :deep(.el-progress) {
  position: absolute;
  inset: 0;
}

.collaboration-progress-ring :deep(.el-progress-circle__track) {
  stroke: #e7ebf1;
}

.collaboration-progress-ring :deep(.el-progress-circle__path) {
  stroke: var(--ea-primary);
}

.collaboration-progress-ring strong {
  position: relative;
  z-index: 1;
  color: #172033;
  font-size: 22px;
  font-weight: 500;
  line-height: 1;
}

.collaboration-progress-copy h2 {
  margin: 0;
  color: #111827;
  font-size: 20px;
  font-weight: 700;
  line-height: 30px;
}

.collaboration-progress-copy p {
  margin-top: 4px;
  color: var(--ea-text-secondary);
  font-size: 15px;
  line-height: 22px;
}

.collaboration-progress-actions {
  display: flex;
  align-items: flex-end;
  flex-direction: column;
  gap: 8px;
}

.collaboration-count-card {
  display: flex;
  align-items: flex-start;
  width: 282px;
  min-height: 74px;
  gap: 13px;
  padding: 14px 17px;
  color: var(--ea-primary);
  border-radius: var(--ea-radius-control);
  background: linear-gradient(110deg, #edf3ff, #f4f7ff);
}

.collaboration-count-card > .el-icon {
  margin-top: 1px;
  font-size: 22px;
}

.collaboration-count-card div {
  min-width: 0;
}

.collaboration-count-card strong,
.collaboration-count-card span {
  display: block;
}

.collaboration-count-card strong {
  font-size: 15px;
  font-weight: 650;
  line-height: 22px;
}

.collaboration-count-card span {
  margin-top: 2px;
  overflow: hidden;
  color: #6b7b94;
  font-size: 12px;
  line-height: 19px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.collaboration-primary-action {
  height: 34px;
  padding: 0 16px;
  color: #fff;
  font-size: 13px;
  font-weight: 600;
  border-radius: var(--ea-radius-control);
  background: var(--ea-primary);
}

.collaboration-primary-action:hover {
  background: var(--ea-primary-hover);
}

.collaboration-stage-scroll {
  margin-top: 19px;
  overflow-x: auto;
  scrollbar-width: thin;
  scrollbar-color: #d8dee8 transparent;
}

.collaboration-stage-scroll:focus-visible {
  outline: 2px solid #a8c2ff;
  outline-offset: 3px;
}

.collaboration-stage-track {
  display: flex;
  margin: 0;
}

.collaboration-stage-step {
  position: relative;
  min-width: 151px;
  flex: 1 0 151px;
  color: #637189;
  text-align: center;
}

.collaboration-stage-step__marker {
  position: relative;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  color: #718096;
  font-size: 11px;
  border: 1px solid #d4dbe5;
  border-radius: 50%;
  background: #fff;
}

.collaboration-stage-step__marker .el-icon {
  font-size: 14px;
}

.collaboration-stage-step__connector {
  position: absolute;
  top: 11px;
  left: calc(50% + 19px);
  z-index: 1;
  width: calc(100% - 38px);
  height: 1px;
  background: #dce2ea;
}

.collaboration-stage-step strong {
  display: block;
  margin-top: 8px;
  font-size: 12px;
  font-weight: 500;
  line-height: 19px;
  white-space: nowrap;
}

.collaboration-stage-step--complete .collaboration-stage-step__marker,
.collaboration-stage-step--running .collaboration-stage-step__marker {
  color: #fff;
  border-color: var(--ea-primary);
  background: var(--ea-primary);
}

.collaboration-stage-step--complete .collaboration-stage-step__connector {
  background: var(--ea-primary);
}

.collaboration-stage-step--complete,
.collaboration-stage-step--running {
  color: #24324a;
}

.collaboration-stage-step--failed .collaboration-stage-step__marker {
  color: #fff;
  border-color: var(--ea-danger);
  background: var(--ea-danger);
}

.collaboration-stage-step--cancelled .collaboration-stage-step__marker {
  color: #fff;
  border-color: #94a3b8;
  background: #94a3b8;
}

.collaboration-detail-card {
  min-height: 392px;
  margin-top: 20px;
  padding: 19px 23px 22px;
}

.collaboration-detail-card__toggle,
.collaboration-conclusion__toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  color: #111827;
  text-align: left;
}

.collaboration-detail-card__title {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  font-size: 18px;
  font-weight: 700;
  line-height: 27px;
}

.collaboration-detail-card__title .el-icon {
  color: #4f8cff;
  font-size: 25px;
}

.collaboration-detail-card__intro {
  margin: 3px 0 22px 35px;
  color: var(--ea-text-secondary);
  font-size: 12px;
  line-height: 20px;
}

.collaboration-agent-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 26px;
}

.collaboration-agent-column {
  display: grid;
  align-content: start;
  gap: 7px;
}

.collaboration-agent-row {
  display: grid;
  grid-template-columns: 48px minmax(0, 1fr) auto;
  align-items: center;
  min-height: 64px;
  gap: 13px;
  padding: 7px 16px 7px 8px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
  background: #fff;
}

.collaboration-agent-row__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  font-size: 25px;
  border-radius: 10px;
}

.collaboration-agent-row__icon--blue {
  color: #2373ff;
  background: #eaf2ff;
}

.collaboration-agent-row__icon--green {
  color: #14a97b;
  background: #e8f8f1;
}

.collaboration-agent-row__icon--cyan {
  color: #0891b2;
  background: #e8f8fb;
}

.collaboration-agent-row__icon--purple {
  color: #8851d6;
  background: #f3edff;
}

.collaboration-agent-row__icon--orange {
  color: #f28a27;
  background: #fff2e4;
}

.collaboration-agent-row__copy {
  min-width: 0;
}

.collaboration-agent-row__copy strong,
.collaboration-agent-row__copy p {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.collaboration-agent-row__copy strong {
  display: block;
  color: #172033;
  font-size: 15px;
  font-weight: 650;
  line-height: 21px;
}

.collaboration-agent-row__copy p {
  margin-top: 1px;
  color: var(--ea-text-secondary);
  font-size: 12px;
  line-height: 18px;
}

.collaboration-agent-row__status {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 56px;
  height: 26px;
  padding: 0 9px;
  font-size: 12px;
  font-weight: 600;
  border: 1px solid transparent;
  border-radius: 7px;
  white-space: nowrap;
}

.collaboration-agent-row__status--success {
  color: #19945d;
  border-color: #bcebd4;
  background: #ecfbf4;
}

.collaboration-agent-row__status--running {
  color: var(--ea-primary);
  border-color: #c6d7ff;
  background: #eef4ff;
}

.collaboration-agent-row__status--neutral {
  color: #6c788d;
  border-color: #e0e5ec;
  background: #f6f7f9;
}

.collaboration-agent-row__status--danger {
  color: #d63d3d;
  border-color: #f6c9c9;
  background: #fff1f1;
}

.collaboration-agent-row__status--cancelled {
  color: #69758a;
  border-color: #d8dee8;
  background: #f1f3f6;
}

.collaboration-conclusion {
  margin-top: 14px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
  background: #fbfcff;
}

.collaboration-conclusion__toggle {
  min-height: 44px;
  padding: 0 14px;
  font-size: 13px;
  font-weight: 650;
}

.collaboration-conclusion__toggle > span {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.collaboration-conclusion__toggle > span .el-icon {
  color: var(--ea-primary);
  font-size: 17px;
}

.collaboration-conclusion__details {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  padding: 0 14px 14px;
}

.collaboration-conclusion__group {
  padding: 12px;
  border: 1px solid var(--ea-border-light);
  border-radius: var(--ea-radius-control);
  background: #fff;
}

.collaboration-conclusion__group h3 {
  margin: 0 0 8px;
  color: #29344a;
  font-size: 12px;
  font-weight: 650;
}

.collaboration-conclusion__group ul {
  display: grid;
  gap: 7px;
}

.collaboration-conclusion__group li,
.collaboration-conclusion__group--final p {
  display: grid;
  grid-template-columns: minmax(90px, 0.32fr) minmax(0, 1fr);
  gap: 10px;
  margin: 0;
  color: var(--ea-text-secondary);
  font-size: 11px;
  line-height: 18px;
}

.collaboration-conclusion__group li strong,
.collaboration-conclusion__group--final strong {
  color: #344258;
  font-weight: 600;
}

.collaboration-dashboard {
  display: grid;
  grid-template-columns: 252px minmax(0, 1fr) 246px;
  /* 三栏等高：以最高的卡片（协作动态）为基准，左右两栏拉伸补齐 */
  align-items: stretch;
  gap: 16px;
  margin-top: 22px;
}

.collaboration-insight-card {
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-md);
  background: #fff;
  box-shadow: var(--ea-shadow-card);
}

.collaboration-dashboard .collaboration-progress-card {
  display: flex;
  height: auto;
  flex-direction: column;
  margin-top: 0;
  padding: 20px 18px;
}

.collaboration-dashboard .collaboration-progress-card__summary {
  display: flex;
  align-items: center;
  flex-direction: column;
  gap: 14px;
  text-align: center;
}

.collaboration-dashboard .collaboration-progress-copy h2 {
  font-size: 17px;
  line-height: 25px;
}

.collaboration-dashboard .collaboration-progress-copy p {
  margin-top: 5px;
  font-size: 12px;
  line-height: 19px;
}

.collaboration-dashboard .collaboration-stage-scroll {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 0;
  margin-top: 22px;
  overflow: visible;
}

.collaboration-dashboard .collaboration-stage-track {
  display: grid;
  flex: 1 1 auto;
  gap: 0;
}

.collaboration-dashboard .collaboration-stage-step {
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr);
  align-items: start;
  min-width: 0;
  min-height: 58px;
  gap: 10px;
  flex: none;
  text-align: left;
}

.collaboration-dashboard .collaboration-stage-step__marker {
  width: 24px;
  height: 24px;
}

.collaboration-dashboard .collaboration-stage-step__connector {
  top: 28px;
  bottom: 0;
  left: 11px;
  width: 1px;
  height: auto;
}

.collaboration-dashboard .collaboration-stage-step strong {
  margin-top: 1px;
  color: #344258;
  font-size: 12px;
  line-height: 18px;
  white-space: normal;
}

.collaboration-dashboard .collaboration-stage-step small {
  display: block;
  margin-top: 1px;
  color: var(--ea-text-tertiary);
  font-size: 10px;
  line-height: 16px;
}

.collaboration-dashboard .collaboration-stage-step--complete .collaboration-stage-step__connector {
  background: var(--ea-primary);
}

.collaboration-dashboard .collaboration-detail-card {
  /* 保持自然高度：折叠后不应被拉伸成一张空白高卡片 */
  align-self: start;
  min-height: 0;
  margin-top: 0;
  padding: 20px;
}

.collaboration-dashboard .collaboration-detail-card__intro {
  margin: 5px 0 18px 35px;
}

.collaboration-agent-stream {
  position: relative;
  display: grid;
  gap: 9px;
  padding-left: 12px;
}

.collaboration-agent-stream::before {
  position: absolute;
  top: 28px;
  bottom: 28px;
  left: 36px;
  width: 1px;
  background: #d9e3f3;
  content: '';
}

.collaboration-agent-stream .collaboration-agent-row {
  position: relative;
  z-index: 1;
  min-height: 72px;
  padding: 9px 12px 9px 8px;
  box-shadow: 0 3px 12px rgba(30, 64, 175, 0.035);
}

.collaboration-agent-stream .collaboration-agent-row__copy p {
  text-overflow: clip;
  white-space: normal;
}

.collaboration-insight-card {
  display: flex;
  flex-direction: column;
  padding: 18px;
}

.collaboration-insight-card > header {
  display: flex;
  align-items: center;
  gap: 10px;
}

.collaboration-insight-card > header > span {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  color: var(--ea-primary);
  font-size: 20px;
  border-radius: 10px;
  background: var(--ea-primary-soft);
}

.collaboration-insight-card h2,
.collaboration-insight-card p {
  margin: 0;
}

.collaboration-insight-card h2 {
  color: #172033;
  font-size: 16px;
}

.collaboration-insight-card header p {
  margin-top: 2px;
  color: var(--ea-text-tertiary);
  font-size: 11px;
}

.collaboration-insight-card .collaboration-count-card {
  width: 100%;
  flex: 1 1 auto;
  max-height: 190px;
  min-height: 82px;
  align-items: center;
  margin-top: 18px;
  padding: 13px;
}

.collaboration-insight-card .collaboration-count-card span {
  overflow: visible;
  text-overflow: clip;
  white-space: normal;
}

.collaboration-insight-list {
  display: grid;
  flex: 1 1 auto;
  align-content: stretch;
  gap: 0;
  margin: 18px 0 0;
  padding-bottom: 16px;
  border-top: 1px solid var(--ea-border-light);
}

.collaboration-insight-list > div {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  max-height: 96px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ea-border-light);
}

.collaboration-insight-list dt {
  color: var(--ea-text-tertiary);
  font-size: 11px;
}

.collaboration-insight-list dd {
  margin: 0;
  color: #344258;
  font-size: 12px;
  font-weight: 600;
  text-align: right;
}

.collaboration-insight-card .collaboration-insight-note {
  /* 底部脚注：自动吸收剩余空间，与等高卡片底边对齐 */
  margin-top: auto;
  padding: 11px;
  color: #6b7b94;
  font-size: 11px;
  line-height: 18px;
  border-radius: 8px;
  background: #f7f9fc;
}

.collaboration-insight-card .collaboration-primary-action {
  width: 100%;
  height: 40px;
  margin-top: 14px;
}

@media (max-width: 900px) {
  .agent-collaboration-page__inner {
    width: calc(100% - 32px);
    padding-bottom: 28px;
  }

  .agent-collaboration-hero__back {
    position: static;
    margin-bottom: 8px;
  }

  .agent-collaboration-hero h1 {
    font-size: 34px;
    line-height: 46px;
  }

  .agent-collaboration-hero p {
    margin-right: 0;
    margin-left: 0;
    white-space: normal;
  }

  .collaboration-progress-card {
    height: auto;
  }

  .collaboration-progress-card__summary {
    grid-template-columns: 88px minmax(0, 1fr);
  }

  .collaboration-progress-actions {
    grid-column: 1 / -1;
    align-items: stretch;
  }

  .collaboration-count-card {
    width: 100%;
  }

  .collaboration-agent-grid,
  .collaboration-conclusion__details {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 560px) {
  .agent-collaboration-page__inner {
    width: calc(100% - 24px);
    padding-top: 22px;
  }

  .agent-collaboration-hero {
    text-align: left;
  }

  .agent-collaboration-hero h1 {
    font-size: 29px;
    line-height: 40px;
  }

  .agent-collaboration-hero p {
    font-size: 15px;
    line-height: 24px;
  }

  .collaboration-progress-card__summary {
    grid-template-columns: 1fr;
  }

  .collaboration-progress-ring {
    margin: 0 auto;
  }

  .collaboration-progress-copy {
    text-align: center;
  }

  .collaboration-detail-card {
    padding-right: 12px;
    padding-left: 12px;
  }

  .collaboration-detail-card__intro {
    margin-left: 0;
  }

  .collaboration-agent-row {
    grid-template-columns: 42px minmax(0, 1fr);
  }

  .collaboration-agent-row__icon {
    width: 42px;
    height: 42px;
    font-size: 22px;
  }

  .collaboration-agent-row__status {
    grid-column: 2;
    justify-self: start;
  }
}

@media (max-width: 1080px) {
  .collaboration-dashboard {
    grid-template-columns: 236px minmax(0, 1fr);
  }

  .collaboration-insight-card {
    grid-column: 1 / -1;
  }

  .collaboration-insight-list {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .collaboration-insight-list > div {
    align-items: flex-start;
    flex-direction: column;
  }
}

@media (max-width: 760px) {
  .collaboration-dashboard {
    grid-template-columns: 1fr;
  }

  .collaboration-dashboard .collaboration-progress-card__summary {
    flex-direction: row;
    text-align: left;
  }

  .collaboration-dashboard .collaboration-stage-track {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
  }

  .collaboration-dashboard .collaboration-stage-step {
    min-height: 48px;
    padding: 8px;
    border: 1px solid var(--ea-border-light);
    border-radius: 8px;
  }

  .collaboration-dashboard .collaboration-stage-step__connector {
    display: none;
  }

  .collaboration-insight-card {
    grid-column: auto;
  }
}

@media (max-width: 560px) {
  .collaboration-dashboard .collaboration-progress-card__summary {
    align-items: center;
    flex-direction: column;
    text-align: center;
  }

  .collaboration-dashboard .collaboration-stage-track,
  .collaboration-insight-list {
    grid-template-columns: 1fr;
  }
}
</style>
