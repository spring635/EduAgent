import {
  MOCK_CHAT_MESSAGES,
  MOCK_COURSE_RESULT,
  MOCK_GENERATION_HISTORY,
  MOCK_LEARNING_STRATEGIES,
  MOCK_USER_PROFILE,
  MOCK_WEAKNESSES,
} from '@/data/generation-mock'
import type {
  GenerationHistory,
  ChatMessage,
  UserProfileSummary,
} from '@/types/generation'
import type { GenerationSourceSummary } from '@/types/generation-source'
import type {
  AgentProgressStatus,
  CreateGenerationTaskPayload,
  GenerationChatPayload,
  GenerationChatResult,
  GenerationAgentProgress,
  GenerationAgentProgressResult,
  GenerationLivePreview,
  GenerationRuntimeEvent,
  GenerationRuntimeEventsResult,
  GenerationTask,
  GenerationTaskCreated,
  GenerationTaskResult,
} from '../generation'
import type {
  ConfirmGoalResult,
  RecognizeGoalPayload,
  RecognizeGoalResult,
  SubmitClarificationPayload,
  SubmitClarificationResult,
} from '../goals'

interface MockTaskState {
  taskId: number
  createdAt: number
  cancelled: boolean
  recoveryCount: number
}

export interface GenerationPageContext {
  userProfile: UserProfileSummary
  learningStrategies: string[]
  weaknesses: { label: string; level: string }[]
  generationHistory: GenerationHistory[]
  chatMessages: ChatMessage[]
}

const MOCK_AGENT_STEPS = [
  {
    stage_code: 'target_recognition',
    agent_key: 'target_recognition',
    agent_name: '目标识别 Agent',
    summary: '已识别学习目标：RAG 应用开发，构建知识库问答系统',
  },
  {
    stage_code: 'profile_diagnosis',
    agent_key: 'profile_diagnosis',
    agent_name: '学情诊断 Agent',
    summary: '诊断完成：Python 基础良好，RAG 相关知识需要系统学习',
    profile_summary: {
      current_level: '入门基础',
      recommended_difficulty: '入门到中级',
      weak_points: ['RAG 流程理解', '向量数据库', '检索效果评估'],
      strong_points: ['Python 基础', 'AI 工具使用'],
      evidence_count: 3,
      diagnosis_summary: '融合画像判断当前基础为入门基础，建议以项目实操方式从入门到中级难度推进。',
    },
    profile_weak_points: ['RAG 流程理解', '向量数据库', '检索效果评估'],
    profile_evidence_sources: ['learner_profile', 'questionnaire', 'learning_record'],
  },
  {
    stage_code: 'retrieval',
    agent_key: 'retrieval',
    agent_name: '知识检索 Agent',
    summary: '检索到 15 篇相关文档，覆盖 RAG 基础、向量数据库、LangChain 等知识点',
  },
  {
    stage_code: 'planning',
    agent_key: 'planning',
    agent_name: '决策规划 Agent',
    summary: '规划学习路径：7 个章节，预计 12 小时完成',
  },
  {
    stage_code: 'content_generation',
    agent_key: 'content_generation',
    agent_name: '课程生成 Agent',
    summary: '已生成完整课程内容，包含课件、实操指南和测试题',
  },
  {
    stage_code: 'assessment',
    agent_key: 'assessment',
    agent_name: '实操与测试 Agent',
    summary: '已设计 4 个实操任务和 3 组测试题',
  },
  {
    stage_code: 'review',
    agent_key: 'review',
    agent_name: '审核纠偏 Agent',
    summary: '审核通过：幻觉风险低，知识覆盖率 95%，难度匹配度良好',
  },
  {
    stage_code: 'decision',
    agent_key: 'decision',
    agent_name: '决策 Agent',
    summary: '仲裁结论：预览课程可确认方向，生成正式课程后进入学习',
    scores: [
      {
        agent_key: 'diagnosis',
        agent_name: '画像诊断 Agent',
        dimensions: { profile_match: 0.82, difficulty_readiness: 0.74 },
        overall_score: 0.78,
        rationale: '画像和薄弱点已进入课程规划。',
      },
      {
        agent_key: 'retrieval',
        agent_name: '知识检索 Agent',
        dimensions: { knowledge_coverage: 0.9, source_traceability: 0.86 },
        overall_score: 0.88,
        rationale: '知识片段可支撑当前课程生成。',
      },
      {
        agent_key: 'review',
        agent_name: '质量审核 Agent',
        dimensions: { knowledge_coverage: 0.95, difficulty_match: 0.84 },
        overall_score: 0.89,
        rationale: '审核未发现阻断风险。',
      },
    ],
    disputes: [
      {
        topic: '预览课程是否可以直接学习',
        severity: 'low',
        participants: ['质量审核 Agent', '决策 Agent'],
        opinions: {
          '质量审核 Agent': '预览可用于确认方向。',
          '决策 Agent': '预览不应直接学习，确认后生成正式课程。',
        },
        decision: '保留预览态，提示用户生成正式课程。',
        evidence: ['review_status=preview_ready'],
      },
    ],
    votes: [
      {
        agent_key: 'diagnosis',
        agent_name: '画像诊断 Agent',
        vote: 'remediate',
        vote_label: '先补救',
        reason: '学习者仍有 RAG 和向量检索薄弱点。',
        confidence: 0.78,
      },
      {
        agent_key: 'retrieval',
        agent_name: '知识检索 Agent',
        vote: 'approve',
        vote_label: '通过',
        reason: '知识片段可支撑当前课程生成。',
        confidence: 0.88,
      },
      {
        agent_key: 'review',
        agent_name: '质量审核 Agent',
        vote: 'hold_preview',
        vote_label: '仅确认方向',
        reason: '当前为预览检查，不能直接进入正式学习。',
        confidence: 0.82,
      },
    ],
    arbitration: {
      final_action: 'generate_formal_course',
      action_label: '生成正式课程',
      reason: '当前结果是预览版，可用于确认方向；正式学习前应生成正式课程。',
      rule_basis: ['预览课程不直接进入学习；确认方向后生成正式课程。'],
      evidence: ['画像诊断 Agent:先补救', '知识检索 Agent:通过'],
      quality_status: 'preview_ready',
      can_start_learning: false,
    },
    collaboration_summary:
      '记录 1 个争议点；投票摘要：画像诊断 Agent:先补救、知识检索 Agent:通过；仲裁结论：生成正式课程。',
    decision_status: 'resolved',
    evidence_status: 'complete',
    missing_fields: [],
  },
] as const

const MOCK_SOURCE_SUMMARY: GenerationSourceSummary = {
  contract_version: '1.0',
  content_source: 'mock',
  execution_mode: 'test_double',
  profile_source: 'unknown',
  profile_seed_family: null,
  profile_seed_key: null,
  profile_seed_version: null,
  required_llm_stages: [
    'profile_diagnosis',
    'planning',
    'content_generation',
    'assessment',
    'review',
    'decision',
  ],
  current_stage: 'target_recognition',
  source_breakdown: {},
  fallback_used: false,
  fallback_stages: [],
  fallback_reason: null,
  fallback_reasons: [],
  provider: null,
  model: null,
  attempt_count: 0,
  retry_count: 0,
  repair_count: 0,
  partial_output: false,
  partial_recovered: false,
  output_complete: false,
  seed_involved: false,
  seed_family: null,
  seed_key: null,
  seed_version: null,
  source_notice: '隔离测试环境的模拟结果',
  metrics_status: 'not_measured',
  synthetic_trace: true,
  origin_task_id: null,
  origin_source: null,
  origin_content_sha256: null,
  error_code: null,
  recoverable: false,
  resource_contract_version: null,
  quality_gate_version: null,
}

const TASK_DURATION_MS = 5600
const STEP_DURATION_MS = TASK_DURATION_MS / MOCK_AGENT_STEPS.length
const mockTasks = new Map<number, MockTaskState>()
let nextTaskId = 1001
let nextGoalId = 1

function cloneMock<T>(data: T): T {
  return JSON.parse(JSON.stringify(data)) as T
}

function resolveMock<T>(data: T): Promise<T> {
  return Promise.resolve(cloneMock(data))
}

function getTaskState(taskId: number) {
  const state = mockTasks.get(taskId)
  if (!state) {
    throw new Error(`Mock generation task ${taskId} does not exist`)
  }
  return state
}

function getTaskElapsed(state: MockTaskState) {
  return Math.max(0, Date.now() - state.createdAt)
}

function getTaskSnapshot(taskId: number): GenerationTask {
  const state = getTaskState(taskId)
  const elapsed = getTaskElapsed(state)
  const completed = elapsed >= TASK_DURATION_MS
  const currentIndex = Math.min(
    MOCK_AGENT_STEPS.length - 1,
    Math.floor(elapsed / STEP_DURATION_MS),
  )
  const now = new Date().toISOString()
  const status = state.cancelled ? 'cancelled' : completed ? 'completed' : 'running'
  const stage = status === 'completed'
    ? 'completed'
    : status === 'cancelled'
      ? 'cancelled'
      : MOCK_AGENT_STEPS[currentIndex].stage_code

  return {
    task_id: state.taskId,
    status,
    current_stage: stage,
    progress: state.cancelled
      ? 0
      : completed
        ? 100
        : Math.min(99, Math.floor((elapsed / TASK_DURATION_MS) * 100)),
    created_at: new Date(state.createdAt).toISOString(),
    updated_at: now,
    generation_source: {
      ...MOCK_SOURCE_SUMMARY,
      current_stage: stage,
      output_complete: completed,
    },
    failure: null,
    runtime: {
      contract_version: 'generation.runtime.v1',
      lifecycle: completed || state.cancelled
        ? 'terminal'
        : state.recoveryCount > 0
          ? 'recovering'
          : 'running',
      checkpoint: currentIndex > 0
        ? {
            stage_code: MOCK_AGENT_STEPS[currentIndex - 1].stage_code,
            sequence: currentIndex,
            content_hash: currentIndex.toString(16).padStart(64, '0'),
            created_at: new Date(
              state.createdAt + currentIndex * STEP_DURATION_MS,
            ).toISOString(),
          }
        : null,
      attempt_count: 1 + state.recoveryCount,
      recovery_count: state.recoveryCount,
      heartbeat_at: completed || state.cancelled ? null : now,
      deadline_at: new Date(state.createdAt + TASK_DURATION_MS * 2).toISOString(),
      budget: {
        provider_requests: { used: currentIndex, limit: MOCK_AGENT_STEPS.length },
        model_repairs: { used: 0, limit: 2 },
      },
      can_cancel: !completed && !state.cancelled,
      can_resume: false,
    },
  }
}

function getMockProfileSummary(agent: (typeof MOCK_AGENT_STEPS)[number]) {
  if (!('profile_summary' in agent)) return null
  return {
    ...agent.profile_summary,
    weak_points: [...agent.profile_summary.weak_points],
    strong_points: [...agent.profile_summary.strong_points],
  }
}

function getMockProfileWeakPoints(agent: (typeof MOCK_AGENT_STEPS)[number]) {
  return 'profile_weak_points' in agent ? [...agent.profile_weak_points] : []
}

function getMockProfileEvidenceSources(agent: (typeof MOCK_AGENT_STEPS)[number]) {
  return 'profile_evidence_sources' in agent ? [...agent.profile_evidence_sources] : []
}

export function getMockGenerationPageContext(): Promise<GenerationPageContext> {
  return resolveMock({
    userProfile: MOCK_USER_PROFILE,
    learningStrategies: MOCK_LEARNING_STRATEGIES,
    weaknesses: MOCK_WEAKNESSES,
    generationHistory: MOCK_GENERATION_HISTORY,
    chatMessages: MOCK_CHAT_MESSAGES,
  })
}

export function recognizeMockGoal(payload: RecognizeGoalPayload): Promise<RecognizeGoalResult> {
  const goalId = nextGoalId++

  return resolveMock({
    learning_goal_id: goalId,
    domain: 'AI 应用开发',
    topic: payload.raw_input.includes('RAG') ? 'RAG 应用开发' : '个性化学习主题',
    target_depth: '完成一个可运行 Demo',
    intent_type: '项目实操',
    clarification_needed: false,
    clarification_questions: [],
    confidence: 0.86,
  })
}

export function submitMockGoalClarification(
  goalId: number,
  payload: SubmitClarificationPayload,
): Promise<SubmitClarificationResult> {
  return resolveMock({
    goal_id: goalId,
    clarification_needed: false,
    clarification_answers: { ...payload.answers },
  })
}

export function confirmMockGoal(goalId: number): Promise<ConfirmGoalResult> {
  return resolveMock({
    goal_id: goalId,
    confirmed: true,
  })
}

export function createMockGenerationTask(
  _payload: CreateGenerationTaskPayload,
): Promise<GenerationTaskCreated> {
  const taskId = nextTaskId++
  mockTasks.set(taskId, {
    taskId,
    createdAt: Date.now(),
    cancelled: false,
    recoveryCount: 0,
  })

  return resolveMock({
    task_id: taskId,
    status: 'created',
    current_stage: 'target_recognition',
  })
}

export function getMockGenerationTask(taskId: number): Promise<GenerationTask> {
  return resolveMock(getTaskSnapshot(taskId))
}

export function getMockGenerationAgentProgress(
  taskId: number,
): Promise<GenerationAgentProgressResult> {
  const state = getTaskState(taskId)
  const snapshot = getTaskSnapshot(taskId)
  const elapsed = getTaskElapsed(state)
  const currentIndex = Math.min(
    MOCK_AGENT_STEPS.length - 1,
    Math.floor(elapsed / STEP_DURATION_MS),
  )

  const agents: GenerationAgentProgress[] = MOCK_AGENT_STEPS.map((agent, index): GenerationAgentProgress => {
    const isCompleted = snapshot.status === 'completed' || index < currentIndex
    const isRunning = snapshot.status === 'running' && index === currentIndex
    const status: AgentProgressStatus = state.cancelled
      ? 'skipped'
      : isCompleted
        ? 'success'
        : isRunning
          ? 'running'
          : 'waiting'

    return {
      ...agent,
      contract_version: '1.0' as const,
      display_name: agent.agent_name,
      status,
      summary: isCompleted || isRunning ? agent.summary : '',
      source: index === 2 ? 'deterministic' as const : 'mock' as const,
      fallback_used: false,
      fallback_reason: '',
      started_at: isCompleted || isRunning
        ? new Date(state.createdAt + index * STEP_DURATION_MS).toISOString()
        : '',
      ended_at: isCompleted
        ? new Date(state.createdAt + (index + 1) * STEP_DURATION_MS).toISOString()
        : '',
      duration_ms: isCompleted ? Math.round(STEP_DURATION_MS) : 0,
      input_summary: isCompleted || isRunning ? `mock step ${index + 1}` : '',
      output_summary: isCompleted ? agent.summary : '',
      error_message: '',
      model_provider: '',
      model_name: '',
      execution_mode: 'test_double' as const,
      attempt_count: 0,
      retry_count: 0,
      repair_count: 0,
      partial_output: false,
      partial_recovered: false,
      output_complete: isCompleted,
      origin_task_id: null,
      origin_source: null,
      origin_content_sha256: null,
      profile_summary: getMockProfileSummary(agent),
      profile_weak_points: getMockProfileWeakPoints(agent),
      profile_evidence_sources: getMockProfileEvidenceSources(agent),
      scores: 'scores' in agent ? [...agent.scores] : [],
      disputes: 'disputes' in agent ? [...agent.disputes] : [],
      votes: 'votes' in agent ? [...agent.votes] : [],
      arbitration: 'arbitration' in agent ? { ...agent.arbitration } : null,
      collaboration_summary: 'collaboration_summary' in agent ? agent.collaboration_summary : '',
      decision_status: agent.agent_key === 'decision' ? 'resolved' : 'not_applicable',
      evidence_status: 'complete',
      missing_fields: [],
      // 11A: Mock 数据必须标识为 Mock 形态（decision stage 带真值标签，
      // 非 decision stage 为合同必填的空值）
      decision_execution_mode: agent.agent_key === 'decision' ? 'offline_rule' : '',
      decision_provider_role: agent.agent_key === 'decision' ? 'none' : '',
      decision_data_scope: agent.agent_key === 'decision' ? 'demo' : '',
      collaboration_mode: agent.agent_key === 'decision' ? 'mock' : '',
      formal_gate_refs: [],
      truth_label: agent.agent_key === 'decision' ? 'Mock 数据·协同决策记录' : '',
    }
  })

  return resolveMock({
    task_id: taskId,
    agents,
  })
}

export function getMockGenerationTaskResult(taskId: number): Promise<GenerationTaskResult> {
  return resolveMock({
    task_id: taskId,
    status: 'completed',
    course_id: 2001,
    course_title: MOCK_COURSE_RESULT.title,
    course: MOCK_COURSE_RESULT,
    generation_source: {
      ...MOCK_SOURCE_SUMMARY,
      current_stage: 'completed',
      output_complete: true,
    },
  })
}

export function getMockGenerationTaskEvents(
  taskId: number,
  afterEventId = 0,
): Promise<GenerationRuntimeEventsResult> {
  const state = getTaskState(taskId)
  const snapshot = getTaskSnapshot(taskId)
  const createdAt = new Date(state.createdAt).toISOString()
  const allEvents: GenerationRuntimeEvent[] = [{
    event_id: 1,
    event_type: 'task_claimed',
    stage_code: 'target_recognition',
    reason_code: null,
    created_at: createdAt,
    metadata: {},
  }]
  if (snapshot.runtime?.checkpoint) {
    allEvents.push({
      event_id: 2,
      event_type: 'checkpoint_saved',
      stage_code: snapshot.runtime.checkpoint.stage_code,
      reason_code: null,
      created_at: snapshot.runtime.checkpoint.created_at,
      metadata: { sequence: snapshot.runtime.checkpoint.sequence },
    })
  }
  const events = allEvents.filter((event) => event.event_id > afterEventId)
  const nextAfterEventId = events[events.length - 1]?.event_id ?? afterEventId
  return resolveMock({
    task_id: taskId,
    events,
    next_after_event_id: nextAfterEventId,
    has_more: false,
  })
}

export function getMockGenerationTaskLivePreview(taskId: number): Promise<GenerationLivePreview> {
  const snapshot = getTaskSnapshot(taskId)
  if (snapshot.status === 'completed') {
    return resolveMock({
      task_id: taskId,
      task_status: 'completed',
      available: true,
      reason: '',
      course_id: 2001,
      course_title: MOCK_COURSE_RESULT.title,
      review_status: 'passed',
      generated_while_waiting: false,
      source_note: 'early_publish',
      pages: [
        {
          slide_no: 1,
          title: '课程导入与学习目标',
          content_md: '本页为模拟的 Early Publish 首页内容。',
          content_html: '<section><h2>课程导入与学习目标</h2><p>本页为模拟的 Early Publish 首页内容。</p></section>',
          layout_type: 'cover',
        },
      ],
    })
  }
  return resolveMock({
    task_id: taskId,
    task_status: snapshot.status,
    available: false,
    reason: 'content_stage_pending',
    course_id: null,
    pages: [],
  })
}

export function resumeMockGenerationTask(taskId: number): Promise<GenerationTask> {
  const state = getTaskState(taskId)
  const snapshot = getTaskSnapshot(taskId)
  if (snapshot.status === 'completed' || snapshot.status === 'cancelled') {
    return Promise.reject(
      Object.assign(new Error('Mock generation task is terminal'), { status: 409 }),
    )
  }
  state.recoveryCount += 1
  return resolveMock(getTaskSnapshot(taskId))
}

export function cancelMockGenerationTask(taskId: number): Promise<GenerationTask> {
  const state = getTaskState(taskId)
  state.cancelled = true
  return resolveMock(getTaskSnapshot(taskId))
}

export function sendMockGenerationChat(
  payload: GenerationChatPayload,
): Promise<GenerationChatResult> {
  return resolveMock({
    reply: `收到你的反馈：“${payload.message}”。模拟模式下我会按这个方向调整课程结构；切换到真实后端并配置 LLM 后，这里会调用大模型生成回复。`,
    model: 'mock',
    provider: 'mock',
  })
}

export const generationMockAdapter = {
  getMockGenerationPageContext,
  recognizeMockGoal,
  submitMockGoalClarification,
  confirmMockGoal,
  createMockGenerationTask,
  getMockGenerationTask,
  getMockGenerationAgentProgress,
  getMockGenerationTaskResult,
  getMockGenerationTaskLivePreview,
  getMockGenerationTaskEvents,
  resumeMockGenerationTask,
  cancelMockGenerationTask,
  sendMockGenerationChat,
}
