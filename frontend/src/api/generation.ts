import { api } from './request'
import { isMockEnabled } from './mock-switch'
import { generationMockAdapter, type GenerationPageContext } from './mock-adapter/generation.mock-adapter'
import {
  clearGenerationIdempotencyKey,
  getOrCreateGenerationIdempotencyKey,
} from './generation-idempotency'
import type {
  AgentDecisionArbitration,
  AgentDecisionDispute,
  AgentDecisionScore,
  AgentDecisionVote,
  CourseResult,
} from '@/types/generation'
import type {
  GenerationContentSource,
  GenerationExecutionMode,
  GenerationFailurePublicV1,
  GenerationSourceSummary,
  GenerationStageCode,
} from '@/types/generation-source'
import type { ApiRequestOptions } from './request'

export type GenerationTaskStatus = 'created' | 'running' | 'completed' | 'failed' | 'cancelled'
export type GenerationRuntimeLifecycle = 'queued' | 'running' | 'recovering' | 'terminal'
export type GenerationRuntimeEventType = string
export type AgentProgressStatus =
  | 'waiting'
  | 'running'
  | 'success'
  | 'failed'
  | 'skipped'
  | 'fallback'
  | 'cancelled'
export type AgentProgressSource =
  | 'llm'
  | 'deterministic'
  | 'rule_fallback'
  | 'seed'
  | 'mock'
  | 'unknown'
export type GenerationChatRole = 'user' | 'assistant' | 'ai' | 'system'

export interface GenerationOptions {
  need_courseware: boolean
  need_practice_guide: boolean
  need_test_items: boolean
  need_learning_path: boolean
  need_review_report: boolean
  generation_mode?: 'project_fast' | 'full' | 'fast' | string
  course_variant?: 'preview' | 'personal' | 'formal' | string
  source_preview_course_id?: number | null
}

export interface CreateGenerationTaskPayload {
  learning_goal_id: number
  generation_options: GenerationOptions
}

export interface GenerationTaskCreated {
  task_id: number
  status: GenerationTaskStatus
  current_stage: GenerationStageCode
  generation_mode?: string
  course_variant?: string
  is_preview?: boolean
  source_preview_course_id?: number | null
  can_generate_full?: boolean
  generation_source?: GenerationSourceSummary
}

export interface GenerationRuntimeCheckpointSummary {
  stage_code: string
  sequence: number
  content_hash: string
  created_at: string
}

export interface GenerationRuntimeBudgetCounter {
  used: number
  limit: number
}

export interface GenerationRuntimeBudgetSummary {
  provider_requests: GenerationRuntimeBudgetCounter
  model_repairs: GenerationRuntimeBudgetCounter
}

export interface GenerationRuntimeSummary {
  contract_version: 'generation.runtime.v1'
  lifecycle: GenerationRuntimeLifecycle
  checkpoint: GenerationRuntimeCheckpointSummary | null
  attempt_count: number
  recovery_count: number
  heartbeat_at: string | null
  deadline_at: string | null
  budget: GenerationRuntimeBudgetSummary
  can_cancel: boolean
  can_resume: boolean
}

export interface GenerationKnowledgeGapSummary {
  blocks_learning: boolean
  searched_topics: string[]
  supported_topics: string[]
  missing_topics: string[]
  retrieved_evidence_count: number
}

export interface GenerationTask {
  task_id: number
  learning_goal?: string
  status: GenerationTaskStatus
  current_stage: GenerationStageCode
  progress: number
  created_at: string
  updated_at: string
  generation_mode?: string
  course_variant?: string
  is_preview?: boolean
  source_preview_course_id?: number | null
  formal_course_id?: number | null
  can_generate_full?: boolean
  /** Phase 1.3 (decision A1): Early Publish course id while the task runs. */
  early_publish_course_id?: number | null
  knowledge_gap?: GenerationKnowledgeGapSummary | null
  generation_source: GenerationSourceSummary
  failure: GenerationFailurePublicV1 | null
  runtime?: GenerationRuntimeSummary
}

/** Phase 1.4 live-preview page snapshot (Early Publish materialized slides). */
export interface GenerationLivePreviewPage {
  slide_no: number
  title: string
  content_md: string
  /**
   * Display-ready HTML. Preferred over content_md for rendering: content_md
   * is a storage codec for some course families (Phase 4 RAG handouts embed
   * JSON payloads) and raw Markdown for others, so it is not uniform.
   * Always present in the live-preview payload (empty string when missing).
   */
  content_html: string
  layout_type: string
}

export interface GenerationLivePreview {
  task_id: number
  task_status: GenerationTaskStatus
  available: boolean
  reason: string
  course_id: number | null
  course_title?: string
  review_status?: string
  /** True while later stages still run and pages keep appending. */
  generated_while_waiting?: boolean
  source_note?: string
  pages: GenerationLivePreviewPage[]
}

export interface GenerationRuntimeEvent {
  event_id: number
  event_type: GenerationRuntimeEventType
  stage_code: string | null
  reason_code: string | null
  created_at: string
  metadata: Record<string, unknown>
}

export interface GenerationRuntimeEventsResult {
  task_id: number
  events: GenerationRuntimeEvent[]
  next_after_event_id: number
  has_more: boolean
}

export interface GenerationAgentProgress {
  contract_version: '1.0'
  stage_code: GenerationStageCode
  agent_key: string
  agent_name: string
  display_name: string
  status: AgentProgressStatus
  summary: string
  source: AgentProgressSource
  fallback_used: boolean
  fallback_reason: string
  started_at: string
  ended_at: string
  duration_ms: number
  input_summary: string
  output_summary: string
  error_message: string
  model_provider: string
  model_name: string
  execution_mode: GenerationExecutionMode
  attempt_count: number
  retry_count: number
  repair_count: number
  partial_output: boolean
  partial_recovered: boolean
  output_complete: boolean
  origin_task_id: number | null
  origin_source: GenerationContentSource | null
  origin_content_sha256: string | null
  profile_summary: {
    current_level?: string
    recommended_difficulty?: string
    weak_points?: string[]
    strong_points?: string[]
    evidence_count?: number
    diagnosis_summary?: string
  } | null
  profile_weak_points: string[]
  profile_evidence_sources: string[]
  scores: AgentDecisionScore[]
  disputes: AgentDecisionDispute[]
  votes: AgentDecisionVote[]
  arbitration: AgentDecisionArbitration | null
  collaboration_summary: string
  decision_status: 'not_applicable' | 'resolved' | 'unresolved'
  evidence_status: 'complete' | 'incomplete'
  missing_fields: string[]
  // 11A: 决策产物真值四维 + 协同形态（与 agent 级 execution_mode 区分命名）
  // 后端合同全字段必填（类型契约测试断言），非决策 stage 为空字符串/空数组
  decision_execution_mode: string
  decision_provider_role: string
  decision_data_scope: string
  collaboration_mode: 'rule_derived' | 'single_llm_synthesis' | 'mock' | 'multi_agent_independent' | 'unknown' | ''
  formal_gate_refs: string[]
  truth_label: string
}

export interface GenerationAgentProgressResult {
  task_id: number
  agents: GenerationAgentProgress[]
}

export interface GenerationTaskResult {
  task_id: number
  learning_goal?: string
  status: GenerationTaskStatus
  course_id: number
  course_title: string
  learning_goal_id?: number
  generation_mode?: string
  course_variant?: string
  is_preview?: boolean
  source_preview_course_id?: number | null
  formal_course_id?: number | null
  can_generate_full?: boolean
  quality_status?: 'passed' | 'warning' | 'rejected' | string
  quality_risk_level?: string
  quality_message?: string
  can_start_learning?: boolean
  knowledge_gap?: GenerationKnowledgeGapSummary | null
  course?: CourseResult
  generation_source: GenerationSourceSummary
}

export interface GenerationChatMessage {
  role: GenerationChatRole
  content: string
}

export interface GenerationChatPayload {
  message: string
  history: GenerationChatMessage[]
}

export interface GenerationChatResult {
  reply: string
  model: string
  provider: string
  simulated?: boolean
  fallback_reason?: string
}

export interface CreateGenerationTaskRequestOptions extends ApiRequestOptions {
  idempotencyKey?: string
}

export function createGenerationTask(
  payload: CreateGenerationTaskPayload,
  options?: CreateGenerationTaskRequestOptions,
) {
  if (isMockEnabled('generation')) {
    return generationMockAdapter.createMockGenerationTask(payload)
  }

  const { idempotencyKey, ...requestOptions } = options ?? {}
  return api.post<GenerationTaskCreated>('/generation/tasks', payload, {
    ...requestOptions,
    headers: {
      ...requestOptions.headers,
      ...(idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : {}),
    },
    timeout: 60000,
  })
}

export function getGenerationTask(taskId: number, options?: ApiRequestOptions) {
  if (isMockEnabled('generation')) {
    return generationMockAdapter.getMockGenerationTask(taskId)
  }

  return api.get<GenerationTask>(`/generation/tasks/${taskId}`, undefined, options)
}

export function getGenerationAgentProgress(taskId: number, options?: ApiRequestOptions) {
  if (isMockEnabled('generation')) {
    return generationMockAdapter.getMockGenerationAgentProgress(taskId)
  }

  return api.get<GenerationAgentProgressResult>(
    `/generation/tasks/${taskId}/agent-progress`,
    undefined,
    options,
  )
}

export function getGenerationTaskResult(taskId: number, options?: ApiRequestOptions) {
  if (isMockEnabled('generation')) {
    return generationMockAdapter.getMockGenerationTaskResult(taskId)
  }

  return api.get<GenerationTaskResult>(`/generation/tasks/${taskId}/result`, undefined, options)
}

export function getGenerationTaskLivePreview(taskId: number, options?: ApiRequestOptions) {
  if (isMockEnabled('generation')) {
    return generationMockAdapter.getMockGenerationTaskLivePreview(taskId)
  }

  return api.get<GenerationLivePreview>(
    `/generation/tasks/${taskId}/live-preview`,
    undefined,
    options,
  )
}

export function getGenerationTaskEvents(
  taskId: number,
  afterEventId = 0,
  options?: ApiRequestOptions,
) {
  if (isMockEnabled('generation')) {
    return generationMockAdapter.getMockGenerationTaskEvents(taskId, afterEventId)
  }

  return api.get<GenerationRuntimeEventsResult>(
    `/generation/tasks/${taskId}/events`,
    { after_event_id: afterEventId },
    options,
  )
}

export function resumeGenerationTask(taskId: number, options?: ApiRequestOptions) {
  if (isMockEnabled('generation')) {
    return generationMockAdapter.resumeMockGenerationTask(taskId)
  }

  return api.post<GenerationTask>(`/generation/tasks/${taskId}/resume`, undefined, options)
}

export function cancelGenerationTask(taskId: number, options?: ApiRequestOptions) {
  if (isMockEnabled('generation')) {
    return generationMockAdapter.cancelMockGenerationTask(taskId)
  }

  return api.post<GenerationTask>(`/generation/tasks/${taskId}/cancel`, undefined, options)
}

function generateFullCourse(previewCourseId: number) {
  const scope = `generate-full:${previewCourseId}`
  const idempotencyKey = getOrCreateGenerationIdempotencyKey(scope)
  return api.post<GenerationTaskCreated>(
    `/courses/${previewCourseId}/generate-full`,
    undefined,
    { headers: { 'Idempotency-Key': idempotencyKey } },
  ).then((created) => {
    clearGenerationIdempotencyKey(scope, idempotencyKey)
    return created
  })
}

export function sendGenerationChat(payload: GenerationChatPayload) {
  if (isMockEnabled('generation')) {
    return generationMockAdapter.sendMockGenerationChat(payload)
  }

  return api.post<GenerationChatResult>('/generation/chat', payload, { timeout: 60000 })
}

export function getGenerationPageContext(): Promise<GenerationPageContext> {
  if (isMockEnabled('generation')) {
    return generationMockAdapter.getMockGenerationPageContext()
  }

  return Promise.resolve({
    userProfile: {
      goal: '',
      level: '',
      strengths: [],
      weaknesses: [],
      preference: '',
      recommendation: '',
    },
    learningStrategies: [],
    weaknesses: [],
    generationHistory: [],
    chatMessages: [],
  })
}

export function toCourseResult(result: GenerationTaskResult): CourseResult {
  if (result.course) {
    return {
      ...result.course,
      courseId: result.course_id,
      generationMode: result.course.generationMode ?? result.generation_mode,
      courseVariant: result.course.courseVariant ?? result.course_variant,
      isPreview: result.course.isPreview ?? result.is_preview,
      sourcePreviewCourseId: result.course.sourcePreviewCourseId ?? result.source_preview_course_id,
      formalCourseId: result.course.formalCourseId ?? result.formal_course_id,
      canGenerateFull: result.course.canGenerateFull ?? result.can_generate_full,
    }
  }

  return {
    courseId: result.course_id,
    generationMode: result.generation_mode,
    courseVariant: result.course_variant,
    isPreview: result.is_preview,
    sourcePreviewCourseId: result.source_preview_course_id,
    formalCourseId: result.formal_course_id,
    canGenerateFull: result.can_generate_full,
    title: result.course_title,
    description: result.quality_message || '课程已生成完成，详细内容将在课程详情页中展示。',
    targetAudience: '已确认学习目标的学习者',
    learningGoals: [],
    chapters: [],
    resources: [],
    tasks: [],
    qualityStatus: result.quality_status,
    qualityRiskLevel: result.quality_risk_level,
    qualityMessage: result.quality_message,
    canStartLearning: result.can_start_learning,
  }
}

export const generationApi = {
  getGenerationPageContext,
  toCourseResult,
  createGenerationTask,
  getGenerationTask,
  getGenerationAgentProgress,
  getGenerationTaskResult,
  getGenerationTaskLivePreview,
  getGenerationTaskEvents,
  resumeGenerationTask,
  cancelGenerationTask,
  generateFullCourse,
  sendGenerationChat,
}
