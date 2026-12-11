import { api } from './request'
import { isMockEnabled } from './mock-switch'
import { learningMockAdapter } from './mock-adapter/learning.mock-adapter'
import type { PaginatedData, PaginationParams } from './types'
import type {
  CourseDifficulty,
  RagLearnerSegment,
  RagResourceContractVersion,
  RagResourceSource,
} from './course'
import type { GenerationSourceSummary } from '@/types/generation-source'

export type MyCourseStatus = 'saved' | 'learning' | 'completed' | 'archived'
export type PracticeCompletionStatus = 'not_started' | 'in_progress' | 'completed'
export type DifficultyFeedback = 'too_easy' | 'suitable' | 'too_hard'

export interface MyCourse {
  course_id: number
  title: string
  domain: string
  topic: string
  difficulty: CourseDifficulty
  summary: string
  status: MyCourseStatus
  progress: number
  current_slide_no?: number
  updated_at: string
  generation_mode?: string
  course_variant?: 'preview' | 'personal' | 'formal' | string
  is_preview?: boolean
  source_preview_course_id?: number | null
  formal_course_id?: number | null
  can_generate_full?: boolean
  review_status?: 'pending' | 'passed' | 'warning' | 'rejected' | string
  quality_status?: 'passed' | 'warning' | 'rejected' | string
  quality_risk_level?: string
  quality_message?: string
  can_start_learning?: boolean
  generation_source: GenerationSourceSummary
}

export interface MyCourseListItem {
  id: number
  title: string
  domain: string
  topic: string
  difficulty: string
  difficultyLabel: string
  summary: string
  status: MyCourseStatus | 'learning' | 'completed' | 'archived'
  statusLabel: string
  progress: number
  createdAt: string
  updatedAt: string
  isFavorite: boolean
  tags: string[]
  generationMode?: string
  courseVariant?: 'preview' | 'personal' | 'formal' | string
  isPreview?: boolean
  sourcePreviewCourseId?: number | null
  formalCourseId?: number | null
  canGenerateFull?: boolean
  reviewStatus?: string
  qualityStatus?: string
  qualityRiskLevel?: string
  qualityMessage?: string
  canStartLearning?: boolean
  generationSource?: GenerationSourceSummary
}

export interface GetMyCoursesParams extends PaginationParams {
  status?: MyCourseStatus
}

export interface AddMyCoursePayload {
  course_id: number
}

export interface UpdateCourseProgressPayload {
  progress: number
  current_slide_no?: number
  status?: MyCourseStatus
}

export type LearningRecordStatus = 'not_started' | 'in_progress' | 'completed'

export interface LearningRecord {
  record_id: number
  course_id: number
  course_title: string
  domain?: string
  learning_time?: number
  completion_status?: LearningRecordStatus | 'learning'
  progress?: number
  test_score?: number | null
  practice_status?: LearningRecordStatus | 'learning' | 'partial'
  weak_points?: string[]
  feedback?: string | null
  system_suggestion?: string
  created_at?: string
  updated_at: string
}

export interface LearningRecordListItem {
  id: number
  courseId: number
  courseTitle: string
  domain: string
  learningTime: number
  completionStatus: LearningRecordStatus
  completionStatusLabel: string
  testScore: number | null
  testCorrectRate: number | null
  practiceStatus: LearningRecordStatus
  practiceStatusLabel: string
  weakPoints: string[]
  feedback: string | null
  systemSuggestion: string
  createdAt: string
  updatedAt: string
  createdTimestamp?: string
  updatedTimestamp?: string
}

export interface GetLearningRecordsParams extends PaginationParams {
  course_id?: number
}

export interface TestSubmissionAnswer {
  item_id: number
  answer: string
}

export interface SubmitTestPayload {
  course_id: number
  answers: TestSubmissionAnswer[]
}

export interface TestSubmissionResult {
  submission_id: number
  score: number
  correct_rate: number
  weak_points: string[]
  next_recommendation: string
}

export interface SubmitPracticePayload {
  course_id: number
  practice_guide_id: number
  completion_status: PracticeCompletionStatus
  submission_text?: string
}

export interface SubmitFeedbackPayload {
  course_id: number
  difficulty_feedback: DifficultyFeedback
  content_rating: number
  usefulness_rating: number
  feedback_text?: string
}

export type FeedbackObservationStatus =
  | 'observed_no_canonical_recommendation'
  | 'unverified'

export type FeedbackKnowledgeStatus = 'grounded' | 'knowledge_insufficient'

export interface FeedbackDecisionReceipt {
  event_ids: number[]
  observation_status: FeedbackObservationStatus
  profile_projection_changed: boolean
  recommendation_id: number | null
  recommendation_status: Task7RecommendationStatus | 'not_created'
  knowledge_status: FeedbackKnowledgeStatus
  next_page: string
}

export interface SubmitFeedbackResult {
  decision_receipt: FeedbackDecisionReceipt
}

export interface NextRecommendation {
  recommendation_type: string
  title: string
  reason: string
  suggested_action: string
}

export type Task7RecommendationStatus =
  | 'pending'
  | 'accepted'
  | 'ignored'
  | 'snoozed'
  | 'completed'
  | 'withdrawn'

export interface Task7RecommendationCitation {
  citation_id: string
  document_title: string
  heading: string
  excerpt: string
  source_label: string
  knowledge_base_version: string
  verification_status: 'verified'
}

export interface Task7RecommendationPayload {
  contract_version: 'task7.recommendation-action.v1'
  recommendation_type: string
  title: string
  target_knowledge_keys: string[]
  learning_objectives: string[]
  estimated_minutes: number
  source_event_ids: number[]
  citations: Task7RecommendationCitation[]
  completion_rule: { rule_type: string }
  [key: string]: unknown
}

export interface Task7Recommendation {
  id: number
  course_id: number
  recommendation_type: string
  status: Task7RecommendationStatus
  reason: string
  version: number
  snoozed_until: string | null
  accepted_at: string | null
  ignored_at: string | null
  completed_at: string | null
  created_at: string
  updated_at: string
  source: string
  execution_mode: string
  fallback_used: boolean
  payload: Task7RecommendationPayload
}

export interface Task7RecommendationActionResult {
  replayed: boolean
  action_request_id: number
  primary_event_id: number | null
  derived_event_ids: number[]
  resulting_version: number | null
  recommendation: Task7Recommendation
}

export type Task7RecommendationAction =
  | { action: 'accept'; client_request_id: string; expected_version: number }
  | { action: 'ignore'; client_request_id: string; expected_version: number; reason?: string }
  | { action: 'later'; client_request_id: string; expected_version: number; snoozed_until: string }
  | { action: 'reopen'; client_request_id: string; expected_version: number }
  | { action: 'undo'; client_request_id: string; expected_version: number; reason?: string }

export interface Task7DecisionEvent {
  id: number
  course_id: number | null
  event_type: string
  reason: string | null
  source: string
  execution_mode: string
  fallback_used: boolean
  payload: Record<string, unknown>
  created_at: string
}

export interface Task7WeakPoint {
  id: number
  course_id: number
  knowledge_key: string
  label: string
  status: 'observed' | 'active' | 'resolved'
  measurement_status: string
  observation_count: number
  version: number
  first_event_id: number | null
  latest_event_id: number | null
  created_at: string
  updated_at: string
}

export interface LearningNote {
  id: number
  course_id: number
  chapter_id: string | null
  slide_no: number | null
  title: string
  content_markdown: string
  created_at: string
  updated_at: string
}

export interface LearningNotePayload {
  course_id: number
  chapter_id?: string | null
  slide_no?: number | null
  title: string
  content_markdown: string
}

export interface WrongAnswer {
  submission_id: number
  course_id: number
  item_id: string
  question: string
  answer: string
  correct_answer: string
  knowledge_tags: string[]
  status: 'unreviewed' | 'reviewing' | 'mastered'
  user_note: string | null
  last_reviewed_at: string | null
  updated_at: string | null
  submitted_at: string
}

export interface WrongAnswerUpdatePayload {
  status?: WrongAnswer['status']
  user_note?: string | null
  expected_updated_at?: string | null
}

export interface LearningReportSummary {
  profile_level: string
  target_level: string
  recommended_difficulty: string
  studied_courses: number
  average_progress: number
  average_score: number
  total_learning_minutes: number
  practice_completion_rate: number
  latest_feedback: string
  strong_points: string[]
}

export interface LearningReportKnowledgeGap {
  name: string
  evidence_count: number
  sources: string[]
  gap_score: number
  severity: 'high' | 'medium' | 'low' | string
  suggestion: string
}

export interface LearningReportDifficultyPoint {
  stage: string
  course_id: number
  learner_ability: number
  resource_difficulty: number
  difficulty_match: number
  review_status: string
}

export interface LearningReportPathNode {
  id: string
  order: number
  title: string
  status: 'completed' | 'current' | 'next' | 'pending' | string
  description: string
}

export interface LearningReportPathEdge {
  source: string
  target: string
  label: string
}

export interface LearningReportPathGraph {
  nodes: LearningReportPathNode[]
  edges: LearningReportPathEdge[]
  current_node: string
  next_recommendation: string
}

export interface LearningReportRecommendationExplanation {
  recommendation_type: string
  title: string
  reason: string
  suggested_action: string
  evidence: string[]
}

/**
 * Read-only Stage 8 context embedded in the learning report. It is always a
 * formal projection and intentionally never materialises cards or substitutes
 * demo data when no formal evidence exists.
 */
export interface LearningReportReviewMemorySummary {
  as_of: string
  data_scope: 'formal'
  review: {
    catalog_status: 'materialized' | 'not_materialized'
    summary: ReviewQueueSummary
    candidate_count: number
    parameter_status: 'default_unoptimized'
  }
  memory: {
    active_fact_count: number
    conflict_count: number
    expired_fact_count: number
    invalidated_fact_count: number
    consents: LearningMemoryConsent[]
  }
}

export interface LegacyLearningReport {
  summary: LearningReportSummary
  knowledge_gaps: LearningReportKnowledgeGap[]
  difficulty_curve: LearningReportDifficultyPoint[]
  path_graph: LearningReportPathGraph
  recommendation_explanation: LearningReportRecommendationExplanation
  data_sources: string[]
  review_memory_summary?: LearningReportReviewMemorySummary
}

export type LearningReportMeasurementStatus = 'measured' | 'partially_measured' | 'not_measured'
export type LearningReportDataSufficiency = 'sufficient' | 'partial' | 'insufficient'
export type LearningReportDifficultyFitStatus = 'too_easy' | 'matched' | 'too_hard' | 'not_measured'

export interface LearningReportWeakPoint {
  contract_version: RagResourceContractVersion
  knowledge_tag: string
  evidence_source: 'test_wrong_answer'
  evidence_count: number
  finding: string
  next_action: string
}

export interface LearningReportDifficultyFit {
  contract_version: RagResourceContractVersion
  status: LearningReportDifficultyFitStatus
  evidence: string[]
}

export interface LearningReportTagCoverage {
  contract_version: RagResourceContractVersion
  covered_tags: string[]
  unobserved_tags: string[]
}

export interface LearningReportSupportingData {
  contract_version: RagResourceContractVersion
  studied_courses: number
  completed_nodes: number
  answered_items: number
  test_submissions: number
  practice_submissions: number
  feedback_count: number
}

export interface Phase4LearningReport extends LegacyLearningReport {
  contract_version: RagResourceContractVersion
  learner_segment: RagLearnerSegment
  resource_source: RagResourceSource
  data_sufficiency: LearningReportDataSufficiency
  measurement_status: LearningReportMeasurementStatus
  weak_points: LearningReportWeakPoint[]
  difficulty_fit: LearningReportDifficultyFit
  course_tag_coverage: LearningReportTagCoverage
  learning_content_coverage: LearningReportTagCoverage
  next_actions: string[]
  supporting_data: LearningReportSupportingData
  unmeasured_items: string[]
}

export type LearningReport = LegacyLearningReport | Phase4LearningReport

export type LearningPathStatus = 'completed' | 'current' | 'next' | 'pending'
export type ResourceEntryType = 'slides' | 'practice' | 'test' | 'path' | 'review'

export interface LearningPathStage {
  id: string
  title: string
  description: string
  status: LearningPathStatus
}

export interface LearningResourceEntry {
  id: ResourceEntryType
  title: string
  description: string
  status: string
  metric: string
  route: string
}

export interface LearningTodo {
  id: string
  title: string
  description: string
  status: Task7RecommendationStatus
  metric: string
  priority?: 'high' | 'medium' | 'low'
  route: string
}

export interface LearningRecommendation {
  id: number
  title: string
  reason: string
  tag: string
  route: string
}

export interface LearningCenterStats {
  totalCourses: number | null
  totalLearningTime: string | null
  avgCorrectRate: number | null
  weakPoints: string[]
}

export type LearningOverviewSectionStatus = 'available' | 'empty' | 'unavailable'
export type LearningMetricStatus = 'measured' | 'not_measured' | 'unavailable'
export type LearningOverviewMetricsStatus = 'measured' | 'partial' | 'not_measured' | 'unavailable'

export interface LearningCenterMetricStatuses {
  totalCourses: LearningMetricStatus
  totalLearningTime: LearningMetricStatus
  avgCorrectRate: LearningMetricStatus
  weakPoints: LearningMetricStatus
}

export interface LearningCenterSectionStatuses {
  metrics: LearningOverviewSectionStatus
  courses: LearningOverviewSectionStatus
  resources: LearningOverviewSectionStatus
  path: LearningOverviewSectionStatus
  todos: LearningOverviewSectionStatus
  recommendations: LearningOverviewSectionStatus
}

export interface LearningCenterOverview {
  courses: MyCourseListItem[]
  stats: LearningCenterStats
  metricsStatus: LearningOverviewMetricsStatus
  metricStatuses: LearningCenterMetricStatuses
  sectionStatuses: LearningCenterSectionStatuses
  sectionMessages?: Partial<Record<keyof LearningCenterSectionStatuses, string>>
  pathStages: LearningPathStage[]
  resourceEntries: LearningResourceEntry[]
  todos: LearningTodo[]
  recommendations: LearningRecommendation[]
}

export type MasteryDataScope = 'formal' | 'demo'
export type MasteryStatus =
  | 'unmeasured'
  | 'exposed'
  | 'learning'
  | 'needs_reassessment'
  | 'mastered'
export type MasteryEvidenceLevel =
  | 'none'
  | 'exposure_only'
  | 'insufficient'
  | 'threshold_met'
  | 'reassessment_required'
export type MasteryCatalogStatus = 'materialized' | 'not_materialized'

/** Public, privacy-safe read contract for the Stage 7 replayable mastery projection. */
export interface MasteryReadItem {
  knowledge_key: string
  label: string
  status: MasteryStatus
  evidence_level: MasteryEvidenceLevel
  eligible_observation_count: number
  required_observation_count: number
  distinct_question_count: number
  distinct_submission_count: number
  weighted_accuracy: number | null
  latest_evidence_at: string | null
  explanation: string
  remedial_hint: string | null
}

export interface MasteryReadSummary {
  unmeasured: number
  exposed: number
  learning: number
  needs_reassessment: number
  mastered: number
}

export interface MasteryReadResponse {
  contract_version: 'mastery.read.v1'
  data_scope: MasteryDataScope
  algorithm_version: string
  catalog_status: MasteryCatalogStatus
  summary: MasteryReadSummary
  items: MasteryReadItem[]
  /** Labels only: no event payload, answer, hash, prompt, or internal log is exposed. */
  weak_points: string[]
}

export interface GetLearningMasteryParams {
  course_id?: number
  data_scope?: MasteryDataScope
}

/**
 * Stage 8 的复习与记忆读模型只允许这两个用户可见作用域。
 * `test` 是后端测试内部作用域，不能由浏览器请求。
 */
export type ReviewMemoryDataScope = 'formal' | 'demo'
export type ReviewQueueStatus = 'overdue' | 'due' | 'upcoming' | 'blocked'
export type ReviewRating = 'Again' | 'Hard' | 'Good' | 'Easy'
export type ReviewSessionStatus = 'open' | 'completed' | 'expired' | 'abandoned'

export interface ReviewParameterSummary {
  parameter_key: 'fsrs-6-default-unoptimized-v1'
  algorithm_version: string
  desired_retention: number
  learning_steps_seconds: number[]
  relearning_steps_seconds: number[]
  enable_fuzzing: false
  timezone_name: 'UTC'
  optimization_status: 'default_unoptimized'
}

export interface ReviewQueueItem {
  card_id: number
  course_id: number
  knowledge_point_key: string
  knowledge_point_label: string
  /** Derived by the server at `as_of`; it is not an FSRS state. */
  state: ReviewQueueStatus
  fsrs_state: 'Learning' | 'Review' | 'Relearning'
  difficulty: number | null
  stability: number | null
  retrievability: number | null
  next_due_at: string
  last_reviewed_at: string | null
  source_status: 'eligible' | 'blocked'
  source_reason_code: string
  default_parameter_set: boolean
}

export interface ReviewQueueSummary {
  overdue: number
  due: number
  upcoming: number
  blocked: number
}

/** `review.queue.v1` is an as-of projection; all timestamps are UTC ISO strings. */
export interface ReviewQueueResponse {
  contract_version: 'review.queue.v1'
  data_scope: ReviewMemoryDataScope
  as_of: string
  timezone_name: 'UTC'
  parameter_set: ReviewParameterSummary
  summary: ReviewQueueSummary
  items: ReviewQueueItem[]
}

export interface GetReviewQueueParams {
  course_id?: number
  status?: ReviewQueueStatus
  data_scope?: ReviewMemoryDataScope
  as_of?: string
}

export interface ReviewSessionStartPayload {
  /** Stable client key makes a create/recover request safe to repeat. */
  client_request_id: string
}

export interface ReviewSession {
  session_id: number
  card_id: number
  data_scope: ReviewMemoryDataScope
  status: ReviewSessionStatus
  opened_at: string
  expires_at: string
  attempt_count: number
  hint_used: boolean
  prompt: {
    question: string
    options: Array<Record<string, unknown>>
    knowledge_point_label: string
    grading_mode: 'automatic_exact' | 'option_match'
  }
}

export interface ReviewHintResponse {
  session_id: number
  hint_used: true
  /** The server only returns the item's pre-existing safe explanation. */
  explanation: string | null
  remaining_attempts: number
}

export interface ReviewAttemptPayload {
  answer?: string
  /** The server assigns Again for an explicit give-up or a final incorrect attempt. */
  give_up: boolean
  /** `easy` is only honored by the server for a first, no-hint correct answer. */
  easy?: boolean
  client_request_id: string
}

export interface ReviewAttemptResult {
  session_id: number
  status: ReviewSessionStatus
  accepted: boolean
  is_correct: boolean | null
  attempt_count: number
  retry_available: boolean
  rating: ReviewRating | null
  rating_reason_code: string
  qualification_status: 'eligible' | 'observation_only' | null
  next_due_at: string | null
  source_reason_code: string | null
}

export interface ReviewLogItem {
  log_id: number
  reviewed_at: string
  rating: ReviewRating | null
  rating_reason_code: string
  qualification_status: 'eligible' | 'observation_only'
  hint_used: boolean
  attempt_count: number
  retrievability_at_review: number | null
  prior_due_at: string | null
  resulting_due_at: string | null
}

export interface ReviewLogResponse {
  contract_version: 'review.log.v1'
  card_id: number
  data_scope: ReviewMemoryDataScope
  logs: ReviewLogItem[]
}

/** L1 stays in the evidence chain; the public memory-fact projection starts at L2. */
export type LearningMemoryLayer = 'L2' | 'L3'
export type LearningMemoryProvenanceType =
  | 'observed'
  | 'rule_derived'
  | 'llm_inferred'
  | 'user_confirmed'
export type LearningMemoryConsentPurpose =
  | 'scene_learning_memory'
  | 'cross_scene_personalization'
export type LearningMemoryConsentDecision = 'granted' | 'withdrawn'

export interface LearningMemoryConsent {
  purpose: LearningMemoryConsentPurpose
  decision: LearningMemoryConsentDecision
  occurred_at: string | null
  /** Absence is represented by a non-active withdrawn read; clients never infer a grant. */
  active: boolean
}

export interface LearningMemoryEvidenceReference {
  role: string
  source_kind: 'learning_event' | 'learning_event_truth' | 'memory_fact'
  source_id: number
  stable_event_key: string | null
  event_kind: string | null
  layer: LearningMemoryLayer | null
}

/** Privacy-safe fact DTO: it never carries answer text, chat text, prompts, or Tutor transcripts. */
export interface LearningMemoryFact {
  id: number
  layer: LearningMemoryLayer
  course_id: number | null
  scene_kind: string | null
  fact_key: string
  value_code: string
  provenance_type: LearningMemoryProvenanceType
  observed_at: string
  expires_at: string
  supersedes_fact_id: number | null
  evidence: LearningMemoryEvidenceReference[]
}

export interface LearningMemoryConflict {
  id: number
  layer: LearningMemoryLayer
  fact_key: string
  priority: number
  left_fact_id: number
  right_fact_id: number
  detected_at: string
}

/** Public `memory.read.v1` projection. Facts are filtered by current consent and `as_of`. */
export interface LearningMemoryReadResponse {
  contract_version: 'memory.read.v1'
  model_contract_version: 'memory.evidence.v1'
  projection_contract_version: 'memory.projection.v1'
  data_scope: ReviewMemoryDataScope
  as_of: string
  algorithm_version: 'memory.rules.v1'
  consents: LearningMemoryConsent[]
  facts: LearningMemoryFact[]
  conflicts: LearningMemoryConflict[]
  expired_fact_count: number
  invalidated_fact_count: number
}

export interface GetLearningMemoryParams {
  course_id?: number
  layer?: LearningMemoryLayer
  data_scope?: ReviewMemoryDataScope
  as_of?: string
}

export interface UpdateLearningMemoryConsentPayload {
  action: 'grant' | 'withdraw'
  client_request_id: string
}

export interface LearningMemoryConsentUpdateResult {
  contract_version: 'memory.consent.v1'
  purpose: LearningMemoryConsentPurpose
  decision: LearningMemoryConsentDecision
  data_scope: ReviewMemoryDataScope
  occurred_at: string
  active: boolean
  rebuild: Record<string, string | number>
}

export interface LearningMemoryFactActionPayload {
  action: 'correct' | 'withdraw'
  /** Only `correct` accepts a value, and the server creates a user_confirmed replacement. */
  value?: string
  client_request_id: string
}

export interface LearningMemoryFactActionResult {
  contract_version: 'memory.action.v1'
  action: LearningMemoryFactActionPayload['action'] | 'forget_all'
  fact_id: number | null
  original_learning_records_deleted: false
  rebuild: Record<string, string | number>
}

export interface ForgetLearningMemoryPayload {
  action: 'forget_all'
  client_request_id: string
}

export interface ForgetLearningMemoryResult {
  contract_version: 'memory.action.v1'
  action: 'forget_all'
  fact_id: null
  /** Required transparency marker: original learning records and audit logs remain intact. */
  original_learning_records_deleted: false
  rebuild: Record<string, string | number>
}

interface LearningOverviewApiSection<T> {
  status: LearningOverviewSectionStatus
  items?: T[]
  message?: string
}

interface LearningOverviewApiResponse {
  contract_version: 'learning.overview.v1'
  metrics_status: LearningOverviewMetricsStatus
  metric_statuses: {
    total_courses: LearningMetricStatus
    total_learning_time: LearningMetricStatus
    avg_correct_rate: LearningMetricStatus
    weak_points: LearningMetricStatus
  }
  stats: {
    total_courses: number | null
    total_learning_time_minutes: number | null
    avg_correct_rate: number | null
    weak_points: string[]
  }
  sections: {
    metrics: Omit<LearningOverviewApiSection<never>, 'items'>
    courses: LearningOverviewApiSection<MyCourse>
    resources: LearningOverviewApiSection<LearningResourceEntry>
    path: LearningOverviewApiSection<LearningPathStage>
    todos: LearningOverviewApiSection<LearningTodo>
    recommendations: LearningOverviewApiSection<LearningRecommendation>
  }
}

export const MY_COURSE_DOMAIN_OPTIONS = [
  '全部领域',
  'AI 应用开发',
  '数据工程',
  'AI 系统',
  'AI 交互',
]

export const MY_COURSE_DIFFICULTY_OPTIONS = [
  '全部难度',
  '入门',
  '中级',
  '高级',
]

export const MY_COURSE_SORT_OPTIONS = [
  { key: 'updatedAt-desc', label: '最近学习' },
  { key: 'createdAt-desc', label: '最近创建' },
  { key: 'progress-desc', label: '进度优先' },
  { key: 'progress-asc', label: '倒序排列' },
]

export const LEARNING_RECORD_COMPLETION_STATUS_OPTIONS = [
  { key: 'all', label: '全部状态' },
  { key: 'not_started', label: '未开始' },
  { key: 'in_progress', label: '学习中' },
  { key: 'completed', label: '已完成' },
]

export const LEARNING_RECORD_PRACTICE_STATUS_OPTIONS = [
  { key: 'all', label: '全部实操' },
  { key: 'not_started', label: '未开始' },
  { key: 'in_progress', label: '进行中' },
  { key: 'completed', label: '已完成' },
]

export const LEARNING_RECORD_SORT_OPTIONS = [
  { key: 'updatedAt-desc', label: '最近更新' },
  { key: 'createdAt-desc', label: '最近创建' },
  { key: 'testScore-desc', label: '得分优先' },
  { key: 'learningTime-desc', label: '时长优先' },
]

function formatDate(dateStr: string) {
  return dateStr.includes('T') ? dateStr.split('T')[0] : dateStr
}

function getDifficultyLabel(difficulty: CourseDifficulty) {
  const labelMap: Record<string, string> = {
    beginner: '入门',
    easy: '入门',
    intermediate: '中级',
    medium: '中级',
    advanced: '高级',
    hard: '高级',
  }
  return labelMap[difficulty] ?? String(difficulty)
}

function normalizeDifficulty(difficulty: CourseDifficulty) {
  const difficultyMap: Record<string, string> = {
    easy: 'beginner',
    medium: 'intermediate',
    hard: 'advanced',
  }
  return difficultyMap[difficulty] ?? String(difficulty)
}

function getCourseStatusLabel(status: MyCourseListItem['status']) {
  const labelMap: Record<string, string> = {
    saved: '已保存',
    learning: '学习中',
    completed: '已完成',
    archived: '已归档',
  }
  return labelMap[status] ?? String(status)
}

function getLearningStatusLabel(status: LearningRecordStatus) {
  const labelMap: Record<LearningRecordStatus, string> = {
    not_started: '未开始',
    in_progress: '学习中',
    completed: '已完成',
  }
  return labelMap[status]
}

function getPracticeStatusLabel(status: LearningRecordStatus) {
  const labelMap: Record<LearningRecordStatus, string> = {
    not_started: '未开始',
    in_progress: '进行中',
    completed: '已完成',
  }
  return labelMap[status]
}

function inferCompletionStatus(progress?: number): LearningRecordStatus {
  if ((progress ?? 0) >= 100) return 'completed'
  if ((progress ?? 0) > 0) return 'in_progress'
  return 'not_started'
}

function normalizeLearningRecordStatus(
  status?: LearningRecord['completion_status'] | LearningRecord['practice_status'],
  progress?: number,
): LearningRecordStatus {
  if (status === 'completed') return 'completed'
  if (status === 'in_progress' || status === 'learning' || status === 'partial') {
    return 'in_progress'
  }
  if (status === 'not_started') return 'not_started'
  return inferCompletionStatus(progress)
}

function toMyCourseListItem(course: MyCourse | MyCourseListItem): MyCourseListItem {
  if ('id' in course && 'updatedAt' in course) {
    return course
  }

  const normalizedDifficulty = normalizeDifficulty(course.difficulty)

  return {
    id: course.course_id,
    title: course.title,
    domain: course.domain,
    topic: course.topic,
    difficulty: normalizedDifficulty,
    difficultyLabel: getDifficultyLabel(course.difficulty),
    summary: course.summary,
    status: course.status,
    statusLabel: getCourseStatusLabel(course.status),
    progress: course.progress,
    createdAt: formatDate(course.updated_at),
    updatedAt: formatDate(course.updated_at),
    isFavorite: false,
    tags: [course.topic].filter(Boolean),
    generationMode: course.generation_mode,
    courseVariant: course.course_variant,
    isPreview: course.is_preview,
    sourcePreviewCourseId: course.source_preview_course_id,
    formalCourseId: course.formal_course_id,
    canGenerateFull: course.can_generate_full,
    reviewStatus: course.review_status,
    qualityStatus: course.quality_status,
    qualityRiskLevel: course.quality_risk_level,
    qualityMessage: course.quality_message,
    canStartLearning: course.can_start_learning,
    generationSource: course.generation_source,
  }
}

function toLearningRecordListItem(
  record: LearningRecord | LearningRecordListItem,
): LearningRecordListItem {
  if ('courseId' in record && 'courseTitle' in record) {
    return record
  }

  const completionStatus = normalizeLearningRecordStatus(
    record.completion_status,
    record.progress,
  )
  const practiceStatus = normalizeLearningRecordStatus(record.practice_status)
  const testCorrectRate = typeof record.test_score === 'number' ? record.test_score / 100 : null

  return {
    id: record.record_id,
    courseId: record.course_id,
    courseTitle: record.course_title,
    domain: record.domain ?? '',
    learningTime: record.learning_time ?? 0,
    completionStatus,
    completionStatusLabel: getLearningStatusLabel(completionStatus),
    testScore: record.test_score ?? null,
    testCorrectRate,
    practiceStatus,
    practiceStatusLabel: getPracticeStatusLabel(practiceStatus),
    weakPoints: record.weak_points ?? [],
    feedback: record.feedback ?? null,
    systemSuggestion: record.system_suggestion ?? '',
    createdAt: formatDate(record.created_at ?? record.updated_at),
    updatedAt: formatDate(record.updated_at),
    createdTimestamp: record.created_at ?? record.updated_at,
    updatedTimestamp: record.updated_at,
  }
}

function mapPaginatedData<TInput, TOutput>(
  data: PaginatedData<TInput>,
  mapper: (item: TInput) => TOutput,
): PaginatedData<TOutput> {
  return {
    ...data,
    items: data.items.map(mapper),
  }
}

function toHoursLabel(minutes: number) {
  const hours = minutes / 60
  return `${Number.isInteger(hours) ? hours : hours.toFixed(1)}h`
}

export function addMyCourse(payload: AddMyCoursePayload) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.addMockMyCourse(payload)
  }

  return api.post<null>('/my/courses', payload)
}

export function deleteMyCourse(courseId: number) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.deleteMockMyCourse(courseId)
  }

  return api.delete<null>(`/my/courses/${courseId}`)
}

export async function getMyCourses(params?: GetMyCoursesParams) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.getMockMyCourses(params)
  }

  const data = await api.get<PaginatedData<MyCourse>>('/my/courses', params)
  return mapPaginatedData(data, toMyCourseListItem)
}

export function updateCourseProgress(courseId: number, payload: UpdateCourseProgressPayload) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.updateMockCourseProgress(courseId, payload)
  }

  return api.put<null>(`/my/courses/${courseId}/progress`, payload)
}

export function completeCourse(courseId: number) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.completeMockCourse(courseId)
  }

  return api.post<null>(`/my/courses/${courseId}/complete`)
}

export async function getLearningRecords(params?: GetLearningRecordsParams) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.getMockLearningRecords(params)
  }

  const data = await api.get<PaginatedData<LearningRecord>>('/learning/records', params)
  return mapPaginatedData(data, toLearningRecordListItem)
}

export function submitTest(payload: SubmitTestPayload) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.submitMockTest(payload)
  }

  return api.post<TestSubmissionResult>('/learning/test-submissions', payload)
}

export function submitPractice(payload: SubmitPracticePayload) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.submitMockPractice(payload)
  }

  return api.post<null>('/learning/practice-submissions', payload)
}

export function submitFeedback(payload: SubmitFeedbackPayload) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.submitMockFeedback(payload)
  }

  return api.post<SubmitFeedbackResult>('/learning/feedback', payload)
}

export function getNextRecommendation() {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.getMockNextRecommendation()
  }

  return api.get<NextRecommendation>('/learning/next-recommendation')
}

export function getTask7Recommendations(params?: {
  course_id?: number
  status?: Task7RecommendationStatus
  page?: number
  page_size?: number
}) {
  return api.get<PaginatedData<Task7Recommendation>>('/learning/recommendations', params)
}

export function getTask7Recommendation(recommendationId: number) {
  return api.get<Task7Recommendation>(`/learning/recommendations/${recommendationId}`)
}

export function actOnTask7Recommendation(
  recommendationId: number,
  action: Task7RecommendationAction,
) {
  return api.post<Task7RecommendationActionResult>(
    `/learning/recommendations/${recommendationId}/actions`,
    action,
  )
}

export function getTask7DecisionEvents(params?: {
  course_id?: number
  recommendation_id?: number
  page?: number
  page_size?: number
}) {
  return api.get<PaginatedData<Task7DecisionEvent>>('/learning/decision-events', params)
}

export function getTask7WeakPoints(params?: {
  course_id?: number
  status?: Task7WeakPoint['status']
  page?: number
  page_size?: number
}) {
  return api.get<PaginatedData<Task7WeakPoint>>('/learning/weak-points', params)
}

export function getLearningNotes(params?: {
  course_id?: number
  chapter_id?: string
  slide_no?: number
  page?: number
  page_size?: number
}) {
  return api.get<PaginatedData<LearningNote>>('/learning/notes', params)
}

export function createLearningNote(payload: LearningNotePayload) {
  return api.post<LearningNote>('/learning/notes', payload)
}

export function updateLearningNote(noteId: number, payload: Partial<LearningNotePayload>) {
  return api.patch<LearningNote>(`/learning/notes/${noteId}`, payload)
}

export function deleteLearningNote(noteId: number) {
  return api.delete<null>(`/learning/notes/${noteId}`)
}

export function getWrongAnswers(params?: {
  course_id?: number
  knowledge_tag?: string
  status?: WrongAnswer['status']
  page?: number
  page_size?: number
}) {
  return api.get<PaginatedData<WrongAnswer>>('/learning/wrong-answers', params)
}

export function updateWrongAnswer(
  submissionId: number,
  itemId: string,
  payload: WrongAnswerUpdatePayload,
) {
  return api.patch<WrongAnswer>(`/learning/wrong-answers/${submissionId}/${encodeURIComponent(itemId)}`, payload)
}

export function getLearningReport() {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.getMockLearningReport()
  }

  return api.get<LearningReport>('/learning/report')
}

export async function getLearningCenterOverview(): Promise<LearningCenterOverview> {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.getMockLearningCenterOverview()
  }

  const data = await api.get<LearningOverviewApiResponse>('/learning/overview')
  const sections = data.sections
  return {
    courses: (sections.courses.items ?? []).map(toMyCourseListItem),
    stats: {
      totalCourses: data.stats.total_courses,
      totalLearningTime: data.stats.total_learning_time_minutes === null
        ? null
        : toHoursLabel(data.stats.total_learning_time_minutes),
      avgCorrectRate: data.stats.avg_correct_rate,
      weakPoints: data.stats.weak_points,
    },
    metricsStatus: data.metrics_status,
    metricStatuses: {
      totalCourses: data.metric_statuses.total_courses,
      totalLearningTime: data.metric_statuses.total_learning_time,
      avgCorrectRate: data.metric_statuses.avg_correct_rate,
      weakPoints: data.metric_statuses.weak_points,
    },
    sectionStatuses: {
      metrics: sections.metrics.status,
      courses: sections.courses.status,
      resources: sections.resources.status,
      path: sections.path.status,
      todos: sections.todos.status,
      recommendations: sections.recommendations.status,
    },
    sectionMessages: {
      metrics: sections.metrics.message,
      courses: sections.courses.message,
      resources: sections.resources.message,
      path: sections.path.message,
      todos: sections.todos.message,
      recommendations: sections.recommendations.message,
    },
    pathStages: sections.path.items ?? [],
    resourceEntries: sections.resources.items ?? [],
    todos: sections.todos.items ?? [],
    recommendations: sections.recommendations.items ?? [],
  }
}

export function getLearningMastery(
  params: GetLearningMasteryParams = {},
): Promise<MasteryReadResponse> {
  const normalizedParams: GetLearningMasteryParams = {
    ...params,
    data_scope: params.data_scope ?? 'formal',
  }

  if (isMockEnabled('learning')) {
    return learningMockAdapter.getMockLearningMastery(normalizedParams)
  }

  return api.get<MasteryReadResponse>('/learning/mastery', normalizedParams)
}

/**
 * Read the server-authoritative FSRS queue. The explicit formal default prevents
 * a missing formal projection from being represented by a demo queue.
 */
export function getReviewQueue(
  params: GetReviewQueueParams = {},
): Promise<ReviewQueueResponse> {
  const normalizedParams: GetReviewQueueParams = {
    ...params,
    data_scope: params.data_scope ?? 'formal',
  }

  if (isMockEnabled('learning')) {
    return learningMockAdapter.getMockReviewQueue(normalizedParams)
  }

  return api.get<ReviewQueueResponse>('/learning/reviews', normalizedParams)
}

export function createReviewSession(cardId: number, payload: ReviewSessionStartPayload) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.createMockReviewSession(cardId, payload)
  }

  return api.post<ReviewSession>(`/learning/reviews/${encodeURIComponent(cardId)}/sessions`, payload)
}

export function requestReviewHint(sessionId: number) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.requestMockReviewHint(sessionId)
  }

  return api.post<ReviewHintResponse>(`/learning/review-sessions/${encodeURIComponent(sessionId)}/hint`)
}

export function submitReviewAttempt(sessionId: number, payload: ReviewAttemptPayload) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.submitMockReviewAttempt(sessionId, payload)
  }

  return api.post<ReviewAttemptResult>(
    `/learning/review-sessions/${encodeURIComponent(sessionId)}/attempts`,
    payload,
  )
}

export function getReviewLogs(cardId: number) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.getMockReviewLogs(cardId)
  }

  return api.get<ReviewLogResponse>(`/learning/reviews/${encodeURIComponent(cardId)}/logs`)
}

/** Read privacy-safe memory projections only; the client has no raw L1 text path. */
export function getLearningMemory(
  params: GetLearningMemoryParams = {},
): Promise<LearningMemoryReadResponse> {
  const normalizedParams: GetLearningMemoryParams = {
    ...params,
    data_scope: params.data_scope ?? 'formal',
  }

  if (isMockEnabled('learning')) {
    return learningMockAdapter.getMockLearningMemory(normalizedParams)
  }

  return api.get<LearningMemoryReadResponse>('/learning/memory', normalizedParams)
}

export function updateLearningMemoryConsent(
  purpose: LearningMemoryConsentPurpose,
  dataScope: ReviewMemoryDataScope,
  payload: UpdateLearningMemoryConsentPayload,
) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.updateMockLearningMemoryConsent(purpose, dataScope, payload)
  }

  return api.put<LearningMemoryConsentUpdateResult>(
    `/learning/memory/consents/${encodeURIComponent(purpose)}`,
    payload,
    { params: { data_scope: dataScope } },
  )
}

export function actOnLearningMemoryFact(
  factId: number,
  payload: LearningMemoryFactActionPayload,
) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.actOnMockLearningMemoryFact(factId, payload)
  }

  return api.post<LearningMemoryFactActionResult>(
    `/learning/memory/facts/${encodeURIComponent(factId)}/actions`,
    payload,
  )
}

export function forgetLearningMemory(
  dataScope: ReviewMemoryDataScope,
  payload: ForgetLearningMemoryPayload,
) {
  if (isMockEnabled('learning')) {
    return learningMockAdapter.forgetMockLearningMemory(dataScope, payload)
  }

  return api.post<ForgetLearningMemoryResult>(
    '/learning/memory/actions',
    payload,
    { params: { data_scope: dataScope } },
  )
}

export const learningApi = {
  addMyCourse,
  deleteMyCourse,
  getMyCourses,
  updateCourseProgress,
  completeCourse,
  getLearningRecords,
  submitTest,
  submitPractice,
  submitFeedback,
  getNextRecommendation,
  getTask7Recommendations,
  getTask7Recommendation,
  actOnTask7Recommendation,
  getTask7DecisionEvents,
  getTask7WeakPoints,
  getLearningNotes,
  createLearningNote,
  updateLearningNote,
  deleteLearningNote,
  getWrongAnswers,
  updateWrongAnswer,
  getLearningReport,
  getLearningCenterOverview,
  getLearningMastery,
  getReviewQueue,
  createReviewSession,
  requestReviewHint,
  submitReviewAttempt,
  getReviewLogs,
  getLearningMemory,
  updateLearningMemoryConsent,
  actOnLearningMemoryFact,
  forgetLearningMemory,
}
