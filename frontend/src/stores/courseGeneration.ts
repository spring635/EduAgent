import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import type {
  GenerationAgentProgress,
  GenerationTask,
  GenerationTaskResult,
} from '@/api/generation'
import type { GenerationStageCode } from '@/types/generation-source'
import type {
  AgentDecisionArbitration,
  AgentDecisionDispute,
  AgentDecisionScore,
  AgentDecisionVote,
} from '@/types/generation'

export type ProgressStatus = 'completed' | 'active' | 'pending' | 'failed' | 'cancelled'
export type AgentStatus = 'completed' | 'active' | 'pending' | 'failed' | 'fallback' | 'cancelled'
export type AgentAvatarType = 'user' | 'target' | 'diagnosis' | 'planning' | 'resource' | 'quality'
export type CourseStatus = 'completed' | 'active' | 'pending' | 'failed' | 'cancelled'
export type ResourceTone = 'blue' | 'green' | 'orange' | 'purple' | 'teal' | 'indigo'
export type MobileWorkbenchTab = 'agent' | 'curriculum' | 'profile'

export interface LearnerProfile {
  level: string
  style: string
  strengths: string[]
  weaknesses: string[]
}

export interface ProgressStep {
  id: string
  name: string
  status: ProgressStatus
  time?: string
  desc?: string
}

export interface AgentLog {
  id: string
  agentName: string
  avatarType: AgentAvatarType
  time: string
  text: string
  status: AgentStatus
  scores?: AgentDecisionScore[]
  disputes?: AgentDecisionDispute[]
  votes?: AgentDecisionVote[]
  arbitration?: AgentDecisionArbitration | null
  decisionStatus?: 'not_applicable' | 'resolved' | 'unresolved'
  evidenceStatus?: 'complete' | 'incomplete'
  missingFields?: string[]
  // 11A: 决策产物真值标签（可选，旧数据缺省时前端不渲染）
  decisionExecutionMode?: string
  decisionProviderRole?: string
  decisionDataScope?: string
  collaborationMode?: 'rule_derived' | 'single_llm_synthesis' | 'mock' | 'multi_agent_independent' | 'unknown'
  formalGateRefs?: string[]
  truthLabel?: string
}

export interface CourseModule {
  id: string
  indexStr: string
  title: string
  desc: string
}

export interface ResourceItem {
  id: string
  name: string
  desc: string
  type: 'pdf' | 'book' | 'exercise' | 'code' | 'project' | 'graph'
  tone: ResourceTone
  countStr: string
}

export interface CourseGenerationRecord {
  id: string
  name: string
  recentTime: string
  status: CourseStatus
  progress: number
  profile: LearnerProfile
  steps: ProgressStep[]
  agentLogs: AgentLog[]
  outline: CourseModule[]
  resources: ResourceItem[]
}

export interface RecommendationItem {
  label: string
  prompt: string
}

export interface WorkbenchUser {
  name: string
  role: string
  avatar: string
}

const LAST_TASK_STORAGE_KEY = 'eduagent:last_generation_task'

const STAGES: Array<{ code: GenerationStageCode; name: string }> = [
  { code: 'target_recognition', name: '目标识别' },
  { code: 'profile_diagnosis', name: '画像诊断' },
  { code: 'retrieval', name: '知识检索' },
  { code: 'planning', name: '课程规划' },
  { code: 'content_generation', name: '内容生成' },
  { code: 'assessment', name: '练习与测评' },
  { code: 'review', name: '质量审核' },
  { code: 'decision', name: '质量决策' },
  { code: 'correction', name: '必要修正' },
]

const recommendationPool: RecommendationItem[] = [
  {
    label: '零基础 RAG 问答',
    prompt: '我没有编程经验，希望理解 RAG，并按步骤运行一个带引用和空检索提示的最小知识库问答 Demo。',
  },
  {
    label: '后端 RAG API',
    prompt: '我熟悉 Python 和 FastAPI，希望实现可测试、可观测、能处理超时与空检索的 RAG 知识库问答 API。',
  },
  {
    label: '企业知识运营',
    prompt: '我负责企业知识运营，希望建立文档治理、引用验收、知识缺口复盘的 RAG 知识库问答流程。',
  },
  {
    label: 'RAG 引用与评估',
    prompt: '我希望系统学习 RAG 的检索依据、引用追溯、回答忠实度和失败处理。',
  },
]

function blankCourse(): CourseGenerationRecord {
  return {
    id: 'new-task',
    name: '新的 RAG 课程生成',
    recentTime: '尚未创建任务',
    status: 'pending',
    progress: 0,
    profile: {
      level: '等待画像诊断',
      style: '由当前画像决定',
      strengths: [],
      weaknesses: [],
    },
    steps: STAGES.map((stage) => ({
      id: stage.code,
      name: stage.name,
      status: 'pending',
      desc: '等待后端任务状态',
    })),
    agentLogs: [],
    outline: [],
    resources: [],
  }
}

export const useCourseGenerationStore = defineStore('courseGeneration', () => {
  const courses = ref<CourseGenerationRecord[]>([blankCourse()])
  const currentCourseId = ref('new-task')
  const inputValue = ref('')
  const activeMobileTab = ref<MobileWorkbenchTab>('agent')
  const recommendations = ref<RecommendationItem[]>([...recommendationPool])
  const currentUser = ref<WorkbenchUser>({
    name: 'EduAGent 学习者',
    role: 'RAG 学习路径',
    avatar: '',
  })
  const lastActiveTaskId = ref<number | null>(null)
  const lastActiveTaskStatus = ref<string | null>(null)

  restoreLastActiveTask()

  const currentCourse = computed(
    () => courses.value.find((course) => course.id === currentCourseId.value) ?? courses.value[0],
  )
  const isGenerating = computed(() => currentCourse.value?.status === 'active')

  function selectCourse(courseId: string) {
    if (isGenerating.value) return false
    currentCourseId.value = courseId
    return true
  }

  function setInput(value: string) {
    inputValue.value = value.slice(0, 200)
  }

  function useRecommendation(item: RecommendationItem) {
    if (!isGenerating.value) inputValue.value = item.prompt
  }

  function swapRecommendations() {
    const [first, ...rest] = recommendations.value
    recommendations.value = first ? [...rest, first] : []
  }

  function setMobileTab(tab: MobileWorkbenchTab) {
    activeMobileTab.value = tab
  }

  function setLastActiveTask(taskId: number, status: string) {
    lastActiveTaskId.value = taskId
    lastActiveTaskStatus.value = status
    try {
      localStorage.setItem(
        LAST_TASK_STORAGE_KEY,
        JSON.stringify({ taskId, status }),
      )
    } catch {
      // ignore storage errors
    }
  }

  function clearLastActiveTask() {
    lastActiveTaskId.value = null
    lastActiveTaskStatus.value = null
    try {
      localStorage.removeItem(LAST_TASK_STORAGE_KEY)
    } catch {
      // ignore storage errors
    }
  }

  function restoreLastActiveTask() {
    try {
      const raw = localStorage.getItem(LAST_TASK_STORAGE_KEY)
      if (!raw) return
      const parsed = JSON.parse(raw) as { taskId?: unknown; status?: unknown }
      if (typeof parsed.taskId === 'number' && typeof parsed.status === 'string') {
        lastActiveTaskId.value = parsed.taskId
        lastActiveTaskStatus.value = parsed.status
      }
    } catch {
      // ignore parse errors
    }
  }

  function syncBackendState(
    task: BackendTaskSnapshot | null,
    agents: GenerationAgentProgress[] = [],
  ) {
    if (!task) {
      currentCourseId.value = 'new-task'
      return
    }
    const courseId = `task-${task.task_id}`
    const existing = courses.value.find((course) => course.id === courseId)
    const record: CourseGenerationRecord = {
      ...(existing ?? blankCourse()),
      id: courseId,
      name: existing?.name ?? `RAG 生成任务 #${task.task_id}`,
      recentTime: formatTime(task.updated_at),
      status: courseStatus(task.status),
      progress: Number(task.progress) || 0,
      steps: buildSteps(task, agents),
      agentLogs: agents.map(toAgentLog),
    }
    courses.value = [record, ...courses.value.filter((course) => course.id !== courseId)]
    currentCourseId.value = courseId

    if (task.status === 'running' || task.status === 'created') {
      setLastActiveTask(task.task_id, task.status)
    } else if (task.status === 'completed' || task.status === 'failed' || task.status === 'cancelled') {
      clearLastActiveTask()
    }
  }

  function syncBackendResult(result: BackendTaskResult | null) {
    if (!result) return
    const courseId = `task-${result.task_id}`
    const existing = courses.value.find((course) => course.id === courseId) ?? blankCourse()
    const updated: CourseGenerationRecord = {
      ...existing,
      id: courseId,
      name: result.course_title,
      status: result.status === 'completed' ? 'completed' : courseStatus(result.status),
      progress: result.status === 'completed' ? 100 : existing.progress,
      steps: result.status === 'completed'
        ? buildResultSteps(existing.steps, result.generation_source)
        : existing.steps,
    }
    courses.value = [updated, ...courses.value.filter((course) => course.id !== courseId)]
    currentCourseId.value = courseId
  }

  return {
    courses,
    currentCourseId,
    currentCourse,
    currentUser,
    inputValue,
    isGenerating,
    activeMobileTab,
    recommendations,
    lastActiveTaskId,
    lastActiveTaskStatus,
    selectCourse,
    setInput,
    useRecommendation,
    swapRecommendations,
    setMobileTab,
    setLastActiveTask,
    clearLastActiveTask,
    restoreLastActiveTask,
    syncBackendState,
    syncBackendResult,
  }
})

type BackendTaskSnapshot = Partial<GenerationTask>
  & Pick<GenerationTask, 'task_id' | 'status' | 'current_stage' | 'progress'>
type BackendTaskResult = Partial<GenerationTaskResult>
  & Pick<GenerationTaskResult, 'task_id' | 'status' | 'course_id' | 'course_title'>

function buildSteps(task: BackendTaskSnapshot, agents: GenerationAgentProgress[]): ProgressStep[] {
  const agentByStage = new Map(agents.map((agent) => [agent.stage_code, agent]))
  const currentIndex = STAGES.findIndex((stage) => stage.code === task.current_stage)
  return STAGES.map((stage, index) => {
    const agent = agentByStage.get(stage.code)
    if (agent?.status === 'failed') {
      return { id: stage.code, name: stage.name, status: 'failed', desc: agent.error_message || '阶段失败' }
    }
    if (task.status === 'cancelled' && stage.code === task.current_stage) {
      return { id: stage.code, name: stage.name, status: 'cancelled', desc: '任务已取消' }
    }
    if (agent?.status === 'running' || (task.status === 'running' && index === currentIndex)) {
      return { id: stage.code, name: stage.name, status: 'active', desc: agent?.summary || '后端处理中' }
    }
    if (['success', 'fallback', 'skipped'].includes(agent?.status || '') || index < currentIndex) {
      return { id: stage.code, name: stage.name, status: 'completed', desc: agent?.summary || '已完成' }
    }
    return { id: stage.code, name: stage.name, status: 'pending', desc: '等待后端任务状态' }
  })
}

function buildResultSteps(
  existingSteps: ProgressStep[],
  sourceSummary: GenerationTaskResult['generation_source'] | undefined,
): ProgressStep[] {
  return existingSteps.map((step) => {
    const stage = sourceSummary?.source_breakdown[step.id as GenerationStageCode]
    if (!stage) {
      return step.status === 'active'
        ? { ...step, status: 'pending', desc: '最终结果未记录该阶段' }
        : step
    }
    if (stage.output_complete) {
      return {
        ...step,
        status: 'completed',
        desc: stage.fallback_used ? '后端已通过回退完成' : '后端已确认完成',
      }
    }
    return {
      ...step,
      status: stage.error_code ? 'failed' : 'pending',
      desc: stage.error_code || '后端未确认阶段完成',
    }
  })
}

function toAgentLog(agent: GenerationAgentProgress): AgentLog {
  return {
    id: `${agent.stage_code}-${agent.started_at || agent.ended_at || 'pending'}`,
    agentName: agent.display_name || agent.agent_name,
    avatarType: avatarForStage(agent.stage_code),
    time: formatTime(agent.ended_at || agent.started_at),
    text: [
      agent.summary,
      executionModeText(agent),
      agent.fallback_used && agent.fallback_reason ? `回退原因：${agent.fallback_reason}` : '',
      agent.model_provider || agent.model_name
        ? `来源：${agent.model_provider || '未提供'} / ${agent.model_name || '未提供'}`
        : '',
      agent.attempt_count || agent.retry_count || agent.repair_count
        ? `请求 ${agent.attempt_count} 次；重试 ${agent.retry_count} 次；修复 ${agent.repair_count} 次`
        : '',
      agent.partial_output
        ? (agent.partial_recovered ? '部分输出已恢复' : '部分输出未恢复')
        : '',
    ].filter(Boolean).join('\n'),
    status: agentStatus(agent.status),
    scores: agent.scores,
    disputes: agent.disputes,
    votes: agent.votes,
    arbitration: agent.arbitration,
    decisionStatus: agent.decision_status ?? (
      agent.disputes.length > 0 ? 'unresolved' : 'not_applicable'
    ),
    evidenceStatus: agent.evidence_status ?? (
      agent.disputes.length > 0 ? 'incomplete' : 'complete'
    ),
    missingFields: (agent.missing_fields ?? []).filter((item): item is string => (
      typeof item === 'string' && item.length > 0
    )),
    // 11A: 决策产物真值标签透传（空值不覆盖）
    decisionExecutionMode: agent.decision_execution_mode || undefined,
    decisionProviderRole: agent.decision_provider_role || undefined,
    decisionDataScope: agent.decision_data_scope || undefined,
    collaborationMode: agent.collaboration_mode || undefined,
    formalGateRefs: agent.formal_gate_refs ?? undefined,
    truthLabel: agent.truth_label || undefined,
  }
}

function executionModeText(agent: GenerationAgentProgress): string {
  if (agent.execution_mode === 'reused') {
    const origin = agent.origin_task_id ? `来源任务 ${agent.origin_task_id}` : '来源任务未提供'
    return `执行方式：复用（${origin}；原始来源 ${agent.origin_source || 'unknown'}）`
  }
  if (agent.execution_mode === 'seed_fixture') return '执行方式：Seed 固定数据'
  if (agent.execution_mode === 'test_double') return '执行方式：测试替身'
  if (agent.execution_mode === 'deterministic') return '执行方式：确定性处理'
  return ''
}

function courseStatus(status: GenerationTask['status']): CourseStatus {
  if (status === 'completed') return 'completed'
  if (status === 'failed') return 'failed'
  if (status === 'cancelled') return 'cancelled'
  return status === 'running' || status === 'created' ? 'active' : 'pending'
}

function agentStatus(status: GenerationAgentProgress['status']): AgentStatus {
  if (status === 'running') return 'active'
  if (status === 'failed') return 'failed'
  if (status === 'cancelled') return 'cancelled'
  if (status === 'fallback') return 'fallback'
  if (status === 'success' || status === 'skipped') return 'completed'
  return 'pending'
}

function avatarForStage(stage: string): AgentAvatarType {
  if (stage === 'target_recognition') return 'target'
  if (stage === 'profile_diagnosis') return 'diagnosis'
  if (stage === 'planning') return 'planning'
  if (stage === 'review' || stage === 'decision' || stage === 'correction') return 'quality'
  return 'resource'
}

function formatTime(value?: string) {
  if (!value) return '-'
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? '-'
    : date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
}
