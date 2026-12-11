import { MOCK_COURSES, type MockCourse } from '@/data/my-courses-mock'
import {
  MOCK_RECORDS,
  type LearningRecord as MockLearningRecord,
} from '@/data/learning-records-mock'
import {
  LEARNING_CENTER_COURSES,
  LEARNING_CENTER_STATS,
  LEARNING_PATH_STAGES,
  LEARNING_RESOURCE_ENTRIES,
  LEARNING_TODOS,
  NEXT_RECOMMENDATIONS,
} from '@/data/learning-center-mock'
import type {
  AddMyCoursePayload,
  SubmitFeedbackResult,
  GetLearningRecordsParams,
  GetMyCoursesParams,
  GetLearningMasteryParams,
  GetLearningMemoryParams,
  LearningCenterOverview,
  LearningMemoryConsent,
  LearningMemoryConsentPurpose,
  LearningMemoryConsentUpdateResult,
  LearningMemoryFact,
  LearningMemoryFactActionPayload,
  LearningMemoryFactActionResult,
  LearningMemoryReadResponse,
  MasteryReadResponse,
  LearningReport,
  LearningRecordListItem,
  MyCourseListItem,
  NextRecommendation,
  ForgetLearningMemoryPayload,
  ForgetLearningMemoryResult,
  GetReviewQueueParams,
  ReviewAttemptPayload,
  ReviewAttemptResult,
  ReviewHintResponse,
  ReviewLogResponse,
  ReviewMemoryDataScope,
  ReviewQueueItem,
  ReviewQueueResponse,
  ReviewSession,
  ReviewSessionStartPayload,
  SubmitFeedbackPayload,
  SubmitPracticePayload,
  SubmitTestPayload,
  TestSubmissionResult,
  UpdateCourseProgressPayload,
} from '../learning'
import type { PaginatedData } from '../types'
import { createMockGenerationSource } from './mock-generation-source'

const mockCourses = MOCK_COURSES.map((course) => ({ ...course, tags: [...course.tags] }))
const mockRecords = MOCK_RECORDS.map((record) => ({
  ...record,
  weakPoints: [...record.weakPoints],
}))

// Stage 8 Mock is deliberately an explicitly selected demo projection. A formal
// request below returns the empty formal shape instead of these fixtures.
const REVIEW_DEMO_AS_OF = '2026-08-03T08:00:00Z'
const mockReviewQueue: ReviewQueueItem[] = [
  { card_id: 801, course_id: 2, knowledge_point_key: 'retrieval', knowledge_point_label: '检索策略', state: 'overdue', fsrs_state: 'Review', difficulty: 5.42, stability: 3.18, retrievability: 0.76, next_due_at: '2026-08-01T06:00:00Z', last_reviewed_at: '2026-07-30T06:00:00Z', source_status: 'eligible', source_reason_code: 'eligible_current', default_parameter_set: true },
  { card_id: 802, course_id: 3, knowledge_point_key: 'source_attribution_display', knowledge_point_label: '来源引用展示', state: 'due', fsrs_state: 'Review', difficulty: 4.87, stability: 6.24, retrievability: 0.89, next_due_at: '2026-08-02T12:00:00Z', last_reviewed_at: '2026-07-27T12:00:00Z', source_status: 'eligible', source_reason_code: 'eligible_current', default_parameter_set: true },
  { card_id: 803, course_id: 3, knowledge_point_key: 'service_deployment', knowledge_point_label: '服务部署', state: 'upcoming', fsrs_state: 'Review', difficulty: 3.95, stability: 11.6, retrievability: 0.96, next_due_at: '2026-08-08T08:00:00Z', last_reviewed_at: '2026-07-26T08:00:00Z', source_status: 'eligible', source_reason_code: 'eligible_current', default_parameter_set: true },
  { card_id: 804, course_id: 1, knowledge_point_key: 'document_loading', knowledge_point_label: '文档加载', state: 'blocked', fsrs_state: 'Learning', difficulty: null, stability: null, retrievability: null, next_due_at: '2026-08-03T07:30:00Z', last_reviewed_at: null, source_status: 'blocked', source_reason_code: 'mapping_review_required', default_parameter_set: true },
]

const mockReviewLogs: Record<number, ReviewLogResponse['logs']> = {
  801: [{ log_id: 9101, reviewed_at: '2026-07-30T06:00:00Z', rating: 'Hard', rating_reason_code: 'retry_or_hint', qualification_status: 'eligible', hint_used: false, attempt_count: 2, retrievability_at_review: 0.84, prior_due_at: '2026-07-30T06:00:00Z', resulting_due_at: '2026-08-01T06:00:00Z' }],
}

const mockReviewSessions = new Map<number, ReviewSession>()

const mockMemoryConsents: LearningMemoryConsent[] = [
  { purpose: 'scene_learning_memory', decision: 'granted', occurred_at: '2026-08-01T08:00:00Z', active: true },
  { purpose: 'cross_scene_personalization', decision: 'granted', occurred_at: '2026-08-01T08:00:00Z', active: true },
]

const mockMemoryFacts: LearningMemoryFact[] = [
  { id: 2201, layer: 'L2', course_id: 2, scene_kind: 'review', fact_key: 'review.preference.retrieval', value_code: 'needs_spaced_review', provenance_type: 'rule_derived', observed_at: '2026-08-01T08:15:00Z', expires_at: '2027-01-28T08:15:00Z', supersedes_fact_id: null, evidence: [{ role: 'scene_evidence', source_kind: 'learning_event_truth', source_id: 101, stable_event_key: 'demo-truth-101', event_kind: 'assessment_submission', layer: null }, { role: 'review_observation', source_kind: 'learning_event', source_id: 109, stable_event_key: 'demo-review-observation-109', event_kind: 'review_observation', layer: null }] },
  { id: 2202, layer: 'L2', course_id: 3, scene_kind: 'feedback', fact_key: 'feedback.attribution', value_code: 'needs_source_attribution_review', provenance_type: 'observed', observed_at: '2026-08-01T09:00:00Z', expires_at: '2027-01-28T09:00:00Z', supersedes_fact_id: null, evidence: [{ role: 'scene_evidence', source_kind: 'learning_event_truth', source_id: 218, stable_event_key: 'demo-truth-218', event_kind: 'feedback', layer: null }] },
  { id: 2203, layer: 'L3', course_id: null, scene_kind: null, fact_key: 'cross_scene.evidence_review', value_code: 'prefer_traceable_review', provenance_type: 'rule_derived', observed_at: '2026-08-02T08:00:00Z', expires_at: '2026-10-31T08:00:00Z', supersedes_fact_id: null, evidence: [{ role: 'independent_scene', source_kind: 'memory_fact', source_id: 2201, stable_event_key: null, event_kind: null, layer: 'L2' }, { role: 'independent_scene', source_kind: 'memory_fact', source_id: 2202, stable_event_key: null, event_kind: null, layer: 'L2' }] },
  { id: 2204, layer: 'L2', course_id: 2, scene_kind: 'feedback', fact_key: 'review.preference.pacing', value_code: 'short_sessions', provenance_type: 'observed', observed_at: '2026-08-02T12:00:00Z', expires_at: '2027-01-29T12:00:00Z', supersedes_fact_id: null, evidence: [{ role: 'scene_evidence', source_kind: 'learning_event_truth', source_id: 230, stable_event_key: 'demo-truth-230', event_kind: 'feedback', layer: null }] },
]

function cloneMock<T>(data: T): T {
  return JSON.parse(JSON.stringify(data)) as T
}

function resolveMock<T>(data: T): Promise<T> {
  return Promise.resolve(cloneMock(data))
}

function paginate<T>(
  items: T[],
  params?: { page?: number; page_size?: number },
): PaginatedData<T> {
  const page = Math.max(1, params?.page ?? 1)
  const pageSize = Math.max(1, params?.page_size ?? (items.length || 1))
  const start = (page - 1) * pageSize

  return {
    items: items.slice(start, start + pageSize),
    page,
    page_size: pageSize,
    total: items.length,
  }
}

function toMyCourseListItem(course: MockCourse): MyCourseListItem {
  return {
    id: course.id,
    title: course.title,
    domain: course.domain,
    topic: course.topic,
    difficulty: course.difficulty,
    difficultyLabel: course.difficultyLabel,
    summary: course.summary,
    status: course.status,
    statusLabel: course.statusLabel,
    progress: course.progress,
    createdAt: course.createdAt,
    updatedAt: course.updatedAt,
    isFavorite: course.isFavorite,
    tags: course.tags,
    generationMode: course.generationMode,
    courseVariant: course.courseVariant,
    isPreview: course.isPreview,
    canGenerateFull: course.canGenerateFull,
    canStartLearning: course.canStartLearning,
    generationSource: createMockGenerationSource(),
  }
}

function toLearningRecordListItem(record: MockLearningRecord): LearningRecordListItem {
  return {
    id: record.id,
    courseId: record.courseId,
    courseTitle: record.courseTitle,
    domain: record.domain,
    learningTime: record.learningTime,
    completionStatus: record.completionStatus,
    completionStatusLabel: record.completionStatusLabel,
    testScore: record.testScore,
    testCorrectRate: record.testCorrectRate,
    practiceStatus: record.practiceStatus,
    practiceStatusLabel: record.practiceStatusLabel,
    weakPoints: record.weakPoints,
    feedback: record.feedback,
    systemSuggestion: record.systemSuggestion,
    createdAt: record.createdAt,
    updatedAt: record.updatedAt,
  }
}

export function addMockMyCourse(_payload: AddMyCoursePayload): Promise<null> {
  return resolveMock(null)
}

export function deleteMockMyCourse(courseId: number): Promise<null> {
  const courseIndex = mockCourses.findIndex((course) => course.id === courseId)
  if (courseIndex >= 0) {
    mockCourses.splice(courseIndex, 1)
  }

  return resolveMock(null)
}

export function getMockMyCourses(
  params?: GetMyCoursesParams,
): Promise<PaginatedData<MyCourseListItem>> {
  const items = mockCourses
    .filter((course) => (params?.status ? course.status === params.status : true))
    .map(toMyCourseListItem)

  return resolveMock(paginate(items, params))
}

export function updateMockCourseProgress(
  courseId: number,
  payload: UpdateCourseProgressPayload,
): Promise<null> {
  const course = mockCourses.find((item) => item.id === courseId)
  if (course) {
    course.progress = payload.progress
    if (payload.status && payload.status !== 'saved') {
      course.status = payload.status
      course.statusLabel = payload.status === 'completed' ? '已完成' : '学习中'
    }
  }

  return resolveMock(null)
}

export function completeMockCourse(courseId: number): Promise<null> {
  const course = mockCourses.find((item) => item.id === courseId)
  if (course) {
    course.status = 'completed'
    course.statusLabel = '已完成'
    course.progress = 100
  }

  return resolveMock(null)
}

export function getMockLearningRecords(
  params?: GetLearningRecordsParams,
): Promise<PaginatedData<LearningRecordListItem>> {
  const items = mockRecords
    .filter((record) => (params?.course_id ? record.courseId === params.course_id : true))
    .map(toLearningRecordListItem)

  return resolveMock(paginate(items, params))
}

export function submitMockTest(_payload: SubmitTestPayload): Promise<TestSubmissionResult> {
  return resolveMock({
    submission_id: Date.now(),
    score: 88,
    correct_rate: 0.88,
    weak_points: [],
    next_recommendation: '继续完成下一阶段学习任务',
  })
}

export function submitMockPractice(_payload: SubmitPracticePayload): Promise<null> {
  return resolveMock(null)
}

export function submitMockFeedback(_payload: SubmitFeedbackPayload): Promise<SubmitFeedbackResult> {
  return resolveMock({
    decision_receipt: {
      event_ids: [],
      observation_status: 'unverified',
      profile_projection_changed: false,
      recommendation_id: null,
      recommendation_status: 'not_created',
      knowledge_status: 'knowledge_insufficient',
      next_page: '/recommendations',
    },
  })
}

export function getMockNextRecommendation(): Promise<NextRecommendation> {
  return resolveMock({
    recommendation_type: 'course',
    title: '继续学习 RAG 应用开发',
    reason: '当前课程仍有部分薄弱知识点需要巩固',
    suggested_action: '继续学习',
  })
}

export function getMockLearningReport(): Promise<LearningReport> {
  return resolveMock({
    summary: {
      profile_level: '入门',
      target_level: '能完成知识库问答 Demo',
      recommended_difficulty: '中级',
      studied_courses: 3,
      average_progress: 68,
      average_score: 72,
      total_learning_minutes: 420,
      practice_completion_rate: 50,
      latest_feedback: '向量检索部分还需要更多例子',
      strong_points: ['学习投入稳定', '目标清晰'],
    },
    knowledge_gaps: [
      {
        name: '向量检索',
        evidence_count: 3,
        sources: ['learner_profile', 'learning_record', 'test_submission'],
        gap_score: 95,
        severity: 'high',
        suggestion: '优先补强「向量检索」，再进入下一阶段资源。',
      },
      {
        name: 'Prompt 组装',
        evidence_count: 2,
        sources: ['learner_profile', 'test_submission'],
        gap_score: 75,
        severity: 'high',
        suggestion: '优先补强「Prompt 组装」，再进入下一阶段资源。',
      },
      {
        name: '召回评估',
        evidence_count: 1,
        sources: ['test_submission'],
        gap_score: 55,
        severity: 'medium',
        suggestion: '优先补强「召回评估」，再进入下一阶段资源。',
      },
    ],
    difficulty_curve: [
      {
        stage: 'RAG 基础',
        course_id: 1,
        learner_ability: 55,
        resource_difficulty: 45,
        difficulty_match: 88,
        review_status: 'passed',
      },
      {
        stage: '向量检索项目',
        course_id: 2,
        learner_ability: 64,
        resource_difficulty: 65,
        difficulty_match: 82,
        review_status: 'warning',
      },
      {
        stage: '问答 Demo 集成',
        course_id: 3,
        learner_ability: 72,
        resource_difficulty: 80,
        difficulty_match: 74,
        review_status: 'warning',
      },
    ],
    path_graph: {
      nodes: [
        {
          id: 'foundation',
          order: 1,
          title: '补齐 RAG 基础',
          status: 'completed',
          description: '理解检索增强生成的输入输出边界。',
        },
        {
          id: 'retrieval',
          order: 2,
          title: '强化向量检索',
          status: 'current',
          description: '完成向量库写入和 Top-K 检索实验。',
        },
        {
          id: 'demo',
          order: 3,
          title: '集成问答 Demo',
          status: 'next',
          description: '把检索、Prompt 和接口串成可演示项目。',
        },
      ],
      edges: [
        { source: 'foundation', target: 'retrieval', label: '下一阶段' },
        { source: 'retrieval', target: 'demo', label: '下一阶段' },
      ],
      current_node: 'retrieval',
      next_recommendation: '先补做向量检索练习，再进入 Demo 集成。',
    },
    recommendation_explanation: {
      recommendation_type: 'practice',
      title: '巩固「向量检索」',
      reason: '最近测试暴露出薄弱点：向量检索, Prompt 组装',
      suggested_action: '回到当前课程实操指南，完成向量检索专项练习。',
      evidence: [
        '画像推荐难度：中级',
        '画像薄弱点：向量检索、Prompt 组装',
        '最近难度反馈：too_hard',
      ],
    },
    data_sources: [
      'learner_profile',
      'learning_record',
      'test_submission',
      'practice_submission',
      'user_feedback',
      'review_report',
      'learning_path',
    ],
  })
}

export function getMockLearningCenterOverview(): Promise<LearningCenterOverview> {
  return resolveMock({
    courses: LEARNING_CENTER_COURSES.map(toMyCourseListItem),
    stats: LEARNING_CENTER_STATS,
    metricsStatus: 'measured',
    metricStatuses: {
      totalCourses: 'measured',
      totalLearningTime: 'measured',
      avgCorrectRate: 'measured',
      weakPoints: 'measured',
    },
    sectionStatuses: {
      metrics: 'available',
      courses: 'available',
      resources: 'available',
      path: 'available',
      todos: 'available',
      recommendations: 'available',
    },
    pathStages: LEARNING_PATH_STAGES,
    resourceEntries: LEARNING_RESOURCE_ENTRIES,
    todos: LEARNING_TODOS,
    recommendations: NEXT_RECOMMENDATIONS,
  })
}

export function getMockLearningMastery(
  params: GetLearningMasteryParams = {},
): Promise<MasteryReadResponse> {
  const dataScope = params.data_scope ?? 'formal'

  // A requested formal projection must never silently fall back to demonstration values.
  if (dataScope === 'formal') {
    return resolveMock({
      contract_version: 'mastery.read.v1',
      data_scope: 'formal',
      algorithm_version: 'mastery.rules.v1',
      catalog_status: 'not_materialized',
      summary: {
        unmeasured: 0,
        exposed: 0,
        learning: 0,
        needs_reassessment: 0,
        mastered: 0,
      },
      items: [],
      weak_points: [],
    })
  }

  return resolveMock({
    contract_version: 'mastery.read.v1',
    data_scope: 'demo',
    algorithm_version: 'mastery.rules.v1',
    catalog_status: 'materialized',
    summary: {
      unmeasured: 1,
      exposed: 1,
      learning: 1,
      needs_reassessment: 1,
      mastered: 1,
    },
    items: [
      {
        knowledge_key: 'rag_overview',
        label: 'RAG 基础概念',
        status: 'unmeasured',
        evidence_level: 'none',
        eligible_observation_count: 0,
        required_observation_count: 2,
        distinct_question_count: 0,
        distinct_submission_count: 0,
        weighted_accuracy: null,
        latest_evidence_at: null,
        explanation: '尚无合格的正式或演示测评证据。',
        remedial_hint: null,
      },
      {
        knowledge_key: 'document_loading',
        label: '文档加载',
        status: 'exposed',
        evidence_level: 'exposure_only',
        eligible_observation_count: 0,
        required_observation_count: 2,
        distinct_question_count: 0,
        distinct_submission_count: 0,
        weighted_accuracy: null,
        latest_evidence_at: '2026-08-02T08:00:00Z',
        explanation: '已完成相关学习内容曝光，尚未形成合格测评证据。',
        remedial_hint: '完成文档加载基础练习后再参与测评。',
      },
      {
        knowledge_key: 'retrieval',
        label: '检索策略',
        status: 'learning',
        evidence_level: 'insufficient',
        eligible_observation_count: 1,
        required_observation_count: 2,
        distinct_question_count: 1,
        distinct_submission_count: 1,
        weighted_accuracy: 0.5,
        latest_evidence_at: '2026-08-02T08:05:00Z',
        explanation: '已有一条合格测评证据，尚未满足跨两次提交的掌握要求。',
        remedial_hint: '复习 Top-K 与召回质量的关系，再完成另一套测评。',
      },
      {
        knowledge_key: 'source_attribution_display',
        label: '来源引用展示',
        status: 'needs_reassessment',
        evidence_level: 'reassessment_required',
        eligible_observation_count: 2,
        required_observation_count: 2,
        distinct_question_count: 2,
        distinct_submission_count: 2,
        weighted_accuracy: 0.75,
        latest_evidence_at: '2026-08-02T08:10:00Z',
        explanation: '最新合格测评出现错误，需要重新确认该知识点的掌握情况。',
        remedial_hint: '复看引用展示规范并完成一次复测。',
      },
      {
        knowledge_key: 'service_deployment',
        label: '服务部署',
        status: 'mastered',
        evidence_level: 'threshold_met',
        eligible_observation_count: 2,
        required_observation_count: 2,
        distinct_question_count: 2,
        distinct_submission_count: 2,
        weighted_accuracy: 0.9,
        latest_evidence_at: '2026-08-02T08:15:00Z',
        explanation: '已满足跨两次提交、两道不同题目及最新证据正确的掌握条件。',
        remedial_hint: null,
      },
    ],
    weak_points: ['检索策略', '来源引用展示'],
  })
}

function formalReviewQueue(asOf: string): ReviewQueueResponse {
  return {
    contract_version: 'review.queue.v1',
    data_scope: 'formal',
    as_of: asOf,
    timezone_name: 'UTC',
    parameter_set: {
      parameter_key: 'fsrs-6-default-unoptimized-v1',
      algorithm_version: 'fsrs-6/py-fsrs-6.3.1',
      desired_retention: 0.9,
      learning_steps_seconds: [60, 600],
      relearning_steps_seconds: [600],
      enable_fuzzing: false,
      timezone_name: 'UTC',
      optimization_status: 'default_unoptimized',
    },
    summary: { overdue: 0, due: 0, upcoming: 0, blocked: 0 },
    items: [],
  }
}

function reviewSummary(items: ReviewQueueItem[]) {
  return items.reduce(
    (summary, item) => {
      summary[item.state] += 1
      return summary
    },
    { overdue: 0, due: 0, upcoming: 0, blocked: 0 },
  )
}

export function getMockReviewQueue(
  params: GetReviewQueueParams = {},
): Promise<ReviewQueueResponse> {
  const dataScope = params.data_scope ?? 'formal'
  const asOf = params.as_of ?? REVIEW_DEMO_AS_OF
  if (dataScope === 'formal') return resolveMock(formalReviewQueue(asOf))

  const eligibleItems = mockReviewQueue.filter((item) => {
    if (params.course_id && item.course_id !== params.course_id) return false
    if (params.status && item.state !== params.status) return false
    return true
  })

  return resolveMock({
    contract_version: 'review.queue.v1',
    data_scope: 'demo',
    as_of: asOf,
    timezone_name: 'UTC',
    parameter_set: {
      parameter_key: 'fsrs-6-default-unoptimized-v1',
      algorithm_version: 'fsrs-6/py-fsrs-6.3.1',
      desired_retention: 0.9,
      learning_steps_seconds: [60, 600],
      relearning_steps_seconds: [600],
      enable_fuzzing: false,
      timezone_name: 'UTC',
      optimization_status: 'default_unoptimized',
    },
    summary: reviewSummary(mockReviewQueue),
    items: eligibleItems,
  })
}

function newMockReviewSession(card: ReviewQueueItem): ReviewSession {
  return {
    session_id: 9800 + card.card_id,
    card_id: card.card_id,
    data_scope: 'demo',
    status: 'open',
    opened_at: REVIEW_DEMO_AS_OF,
    expires_at: '2026-08-03T08:30:00Z',
    attempt_count: 0,
    hint_used: false,
    prompt: {
      question: `关于「${card.knowledge_point_label}」，下列哪项符合课程中已审核的知识依据？`,
      options: [
        { value: 'retrieval', label: 'RAG 先检索相关片段，再让模型基于片段组织回答。' },
        { value: 'fabricate', label: '知识不足时直接补全一个看似合理的来源。' },
        { value: 'ignore', label: '无需检查引用是否仍然有效。' },
      ],
      knowledge_point_label: card.knowledge_point_label,
      grading_mode: 'option_match',
    },
  }
}

export function createMockReviewSession(
  cardId: number,
  _payload: ReviewSessionStartPayload,
): Promise<ReviewSession> {
  const card = mockReviewQueue.find((item) => item.card_id === cardId)
  if (!card || card.state === 'blocked') {
    return Promise.reject(new Error('该复习卡片当前没有符合条件的可用题目。'))
  }

  const existing = [...mockReviewSessions.values()].find(
    (session) => session.card_id === cardId && session.status === 'open',
  )
  if (existing?.status === 'open') return resolveMock(existing)

  const session = newMockReviewSession(card)
  mockReviewSessions.set(session.session_id, session)
  return resolveMock(session)
}

export function requestMockReviewHint(sessionId: number): Promise<ReviewHintResponse> {
  const session = mockReviewSessions.get(sessionId)
  if (!session || session.status !== 'open') {
    return Promise.reject(new Error('复习会话不存在、已结束或已过期。'))
  }

  session.hint_used = true
  return resolveMock({
    session_id: sessionId,
    hint_used: true,
    explanation: '提示来自题目已有的安全解释：知识不足时应明确标记，而不是伪造引用。',
    remaining_attempts: Math.max(0, 2 - session.attempt_count),
  })
}

function addMockReviewLog(session: ReviewSession, result: ReviewAttemptResult) {
  if (!result.rating || !result.next_due_at) return
  const logs = mockReviewLogs[session.card_id] ?? []
  const logId = 9200 + session.card_id + logs.length
  logs.unshift({
    log_id: logId,
    reviewed_at: REVIEW_DEMO_AS_OF,
    rating: result.rating,
    rating_reason_code: result.rating_reason_code,
    qualification_status: 'eligible',
    hint_used: session.hint_used,
    attempt_count: session.attempt_count,
    retrievability_at_review: 0.9,
    prior_due_at: mockReviewQueue.find((item) => item.card_id === session.card_id)?.next_due_at ?? null,
    resulting_due_at: result.next_due_at,
  })
  mockReviewLogs[session.card_id] = logs
}

export function submitMockReviewAttempt(
  sessionId: number,
  payload: ReviewAttemptPayload,
): Promise<ReviewAttemptResult> {
  const session = mockReviewSessions.get(sessionId)
  if (!session || session.status !== 'open') {
    return Promise.reject(new Error('复习会话不存在、已结束或已过期。'))
  }

  session.attempt_count += 1
  const correct = payload.answer === 'retrieval'
  const exhausted = session.attempt_count >= 2
  const completed = payload.give_up || correct || exhausted
  if (!completed) {
    return resolveMock({
      session_id: sessionId,
      status: 'open',
      accepted: true,
      is_correct: false,
      attempt_count: session.attempt_count,
      retry_available: true,
      rating: null,
      rating_reason_code: 'retry_available',
      qualification_status: null,
      next_due_at: null,
      source_reason_code: null,
    })
  }

  session.status = 'completed'
  let rating: ReviewAttemptResult['rating'] = 'Again'
  if (correct && session.attempt_count === 1 && !session.hint_used && payload.easy) {
    rating = 'Easy'
  } else if (correct && session.attempt_count === 1 && !session.hint_used) {
    rating = 'Good'
  } else if (correct) {
    rating = 'Hard'
  }

  const nextDue = rating === 'Again' ? '2026-08-03T08:10:00Z' : '2026-08-10T08:00:00Z'
  const card = mockReviewQueue.find((item) => item.card_id === session.card_id)
  if (card) {
    card.state = 'upcoming'
    card.next_due_at = nextDue
    card.last_reviewed_at = REVIEW_DEMO_AS_OF
  }
  const result: ReviewAttemptResult = {
    session_id: sessionId,
    status: 'completed',
    accepted: true,
    is_correct: correct,
    attempt_count: session.attempt_count,
    retry_available: false,
    rating,
    rating_reason_code: rating === 'Again'
      ? 'terminal_incorrect_or_give_up'
      : rating === 'Hard'
        ? 'correct_with_hint_or_retry'
        : rating === 'Easy'
          ? 'first_correct_without_hint_easy_selected'
          : 'first_correct_without_hint',
    qualification_status: 'eligible',
    next_due_at: nextDue,
    source_reason_code: 'eligible_current',
  }
  addMockReviewLog(session, result)
  return resolveMock(result)
}

export function getMockReviewLogs(
  cardId: number,
): Promise<ReviewLogResponse> {
  const card = mockReviewQueue.find((item) => item.card_id === cardId)
  return resolveMock({
    contract_version: 'review.log.v1',
    card_id: cardId,
    data_scope: card ? 'demo' : 'formal',
    logs: card ? mockReviewLogs[cardId] ?? [] : [],
  })
}

function formalMemory(asOf: string): LearningMemoryReadResponse {
  return {
    contract_version: 'memory.read.v1',
    model_contract_version: 'memory.evidence.v1',
    projection_contract_version: 'memory.projection.v1',
    data_scope: 'formal',
    as_of: asOf,
    algorithm_version: 'memory.rules.v1',
    consents: [
      { purpose: 'scene_learning_memory', decision: 'withdrawn', occurred_at: null, active: false },
      { purpose: 'cross_scene_personalization', decision: 'withdrawn', occurred_at: null, active: false },
    ],
    facts: [],
    conflicts: [],
    expired_fact_count: 0,
    invalidated_fact_count: 0,
  }
}

const mockMemoryConflict: LearningMemoryReadResponse['conflicts'] = [
  {
    id: 3301,
    layer: 'L2',
    fact_key: 'review.preference.pacing',
    priority: 3,
    left_fact_id: 2204,
    right_fact_id: 2201,
    detected_at: '2026-08-02T12:05:00Z',
  },
]
const withdrawnMockFactIds = new Set<number>()
const supersededMockFactIds = new Set<number>()
let demoMemoryForgotten = false

export function getMockLearningMemory(
  params: GetLearningMemoryParams = {},
): Promise<LearningMemoryReadResponse> {
  const dataScope = params.data_scope ?? 'formal'
  const asOf = params.as_of ?? REVIEW_DEMO_AS_OF
  if (dataScope === 'formal') return resolveMock(formalMemory(asOf))

  const facts = mockMemoryFacts.filter((fact) => {
    if (params.course_id && fact.course_id !== params.course_id) return false
    if (params.layer && fact.layer !== params.layer) return false
    return !demoMemoryForgotten && !withdrawnMockFactIds.has(fact.id) && !supersededMockFactIds.has(fact.id)
  })
  return resolveMock({
    contract_version: 'memory.read.v1',
    model_contract_version: 'memory.evidence.v1',
    projection_contract_version: 'memory.projection.v1',
    data_scope: 'demo',
    as_of: asOf,
    algorithm_version: 'memory.rules.v1',
    consents: mockMemoryConsents,
    facts,
    conflicts: demoMemoryForgotten ? [] : mockMemoryConflict,
    expired_fact_count: 0,
    invalidated_fact_count: withdrawnMockFactIds.size + supersededMockFactIds.size,
  })
}

export function updateMockLearningMemoryConsent(
  purpose: LearningMemoryConsentPurpose,
  dataScope: ReviewMemoryDataScope,
  payload: { action: 'grant' | 'withdraw'; client_request_id: string },
): Promise<LearningMemoryConsentUpdateResult> {
  if (dataScope === 'formal') {
    return resolveMock({
      contract_version: 'memory.consent.v1',
      purpose,
      decision: payload.action === 'grant' ? 'granted' : 'withdrawn',
      data_scope: 'formal',
      occurred_at: REVIEW_DEMO_AS_OF,
      active: payload.action === 'grant',
      rebuild: { status: 'rebuilt', facts: 0 },
    })
  }
  const consent = mockMemoryConsents.find((item) => item.purpose === purpose)
  if (!consent) return Promise.reject(new Error('未知的学习记忆同意用途。'))
  consent.decision = payload.action === 'grant' ? 'granted' : 'withdrawn'
  consent.active = payload.action === 'grant'
  consent.occurred_at = REVIEW_DEMO_AS_OF
  return resolveMock({
    contract_version: 'memory.consent.v1',
    purpose,
    decision: consent.decision,
    data_scope: 'demo',
    occurred_at: REVIEW_DEMO_AS_OF,
    active: consent.active,
    rebuild: { status: 'rebuilt', facts: mockMemoryFacts.length },
  })
}

export function actOnMockLearningMemoryFact(
  factId: number,
  payload: LearningMemoryFactActionPayload,
): Promise<LearningMemoryFactActionResult> {
  const fact = mockMemoryFacts.find((item) => item.id === factId)
  if (!fact) return Promise.reject(new Error('学习记忆事实不存在或不在当前作用域。'))
  if (payload.action === 'withdraw') {
    withdrawnMockFactIds.add(factId)
    return resolveMock({
      contract_version: 'memory.action.v1',
      fact_id: factId,
      action: 'withdraw',
      original_learning_records_deleted: false,
      rebuild: { status: 'rebuilt', invalidated_fact_id: factId },
    })
  }

  const replacementId = factId + 10000
  mockMemoryFacts.push({
    ...fact,
    id: replacementId,
    value_code: payload.value || fact.value_code,
    provenance_type: 'user_confirmed',
    observed_at: REVIEW_DEMO_AS_OF,
    expires_at: '2027-08-03T08:00:00Z',
    supersedes_fact_id: factId,
  })
  supersededMockFactIds.add(factId)
  return resolveMock({
    contract_version: 'memory.action.v1',
    fact_id: factId,
    action: 'correct',
    original_learning_records_deleted: false,
    rebuild: { status: 'rebuilt', replacement_fact_id: replacementId },
  })
}

export function forgetMockLearningMemory(
  dataScope: ReviewMemoryDataScope,
  _payload: ForgetLearningMemoryPayload,
): Promise<ForgetLearningMemoryResult> {
  if (dataScope === 'demo') {
    demoMemoryForgotten = true
    mockMemoryConsents.forEach((consent) => {
      consent.decision = 'withdrawn'
      consent.active = false
      consent.occurred_at = REVIEW_DEMO_AS_OF
    })
  }
  return resolveMock({
    contract_version: 'memory.action.v1',
    action: 'forget_all',
    fact_id: null,
    original_learning_records_deleted: false,
    rebuild: { status: 'rebuilt', cleared_layers: 2 },
  })
}

export const learningMockAdapter = {
  addMockMyCourse,
  deleteMockMyCourse,
  getMockMyCourses,
  updateMockCourseProgress,
  completeMockCourse,
  getMockLearningRecords,
  submitMockTest,
  submitMockPractice,
  submitMockFeedback,
  getMockNextRecommendation,
  getMockLearningReport,
  getMockLearningCenterOverview,
  getMockLearningMastery,
  getMockReviewQueue,
  createMockReviewSession,
  requestMockReviewHint,
  submitMockReviewAttempt,
  getMockReviewLogs,
  getMockLearningMemory,
  updateMockLearningMemoryConsent,
  actOnMockLearningMemoryFact,
  forgetMockLearningMemory,
}
