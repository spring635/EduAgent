import { api } from './request'
import { isMockEnabled } from './mock-switch'
import { courseMockAdapter } from './mock-adapter/course.mock-adapter'
import {
  clearGenerationIdempotencyKey,
  getOrCreateGenerationIdempotencyKey,
} from './generation-idempotency'
import type { GenerationSourceSummary } from '@/types/generation-source'

export type CourseStatus = 'draft' | 'published' | 'archived'
export type CourseReviewStatus =
  | 'pending'
  | 'passed'
  | 'rejected'
  | 'warning'
  | 'preview_ready'
  | 'preview_warning'
  | 'preview_failed'
export type CourseQualityStatus =
  | 'approved'
  | 'passed'
  | 'warning'
  | 'rejected'
  | 'preview_ready'
  | 'preview_warning'
  | 'preview_failed'
export type CourseVariant = 'preview' | 'personal' | 'formal' | string
export type CourseGenerationMode = 'project_fast' | 'full' | 'fast' | string
export type CourseDifficulty = 'easy' | 'medium' | 'hard' | string
export type RagResourceContractVersion = 'phase4.rag.v1'
export type RagQualityGateVersion = 'phase4.rag.quality.v1'
export type RagLearnerSegment = 'beginner' | 'backend_developer' | 'knowledge_operator'
export type RagResourceSource = 'real_llm' | 'rule_fallback' | 'seed' | 'mock'
export type RagResourceSourceView = RagResourceSource | 'unknown'
export type RagDifficulty = 'foundational' | 'intermediate' | 'advanced'
export type RagAssessmentDimension =
  | 'concept_understanding'
  | 'implementation_configuration'
  | 'troubleshooting'
  | 'effect_evaluation'
export type CoursewareContractVersion = 'phase5.courseware.v1'
export type CoursewareGenerationSource =
  | 'derived_from_course'
  | 'real_llm_generated'
  | 'rule_transform'
  | 'seed'
  | 'fallback'
export type CoursewareStatus = 'ready' | 'fallback' | 'unavailable'
export type CoursewareLayoutHint =
  | 'cover'
  | 'objectives'
  | 'scenario'
  | 'process'
  | 'concept'
  | 'comparison'
  | 'practice'
  | 'troubleshooting'
  | 'summary'

export interface CoursewareSlide {
  slide_id: string
  slide_no: number
  teaching_objective: string
  title: string
  subtitle: string
  key_points: string[]
  example: string | null
  speaker_notes: string
  layout_hint: CoursewareLayoutHint
  knowledge_tags: string[]
  citations: string[]
  difficulty_marker: RagDifficulty
  /**
   * 可选：当前幻灯片归属的章节标记。
   * 与 fallback 模式下的 CourseSlide.used_chunk_ids 对齐，
   * 让 CourseSlides.vue 的 displaySlideGroups 能按章节分组。
   * 典型值：["chapter-order:1", "handout.chapter:chapter-1-1"]
   */
  used_chunk_ids?: string[]
}

export interface CoursewareDeck {
  contract_version: CoursewareContractVersion
  learner_profile_id: RagLearnerSegment
  title: string
  generation_source: CoursewareGenerationSource
  upstream_resource_source: RagResourceSource
  fallback_used: boolean
  evidence_chain_status: 'not_enabled'
  slides: CoursewareSlide[]
}

export type CoursewareEvidenceStatus =
  | 'not_available'
  | 'supported'
  | 'partially_supported'
  | 'knowledge_insufficient'
  | 'unverified'
  | 'isolated'
  | 'tampered'
  | 'missing'

export interface CoursewareEvidenceCitation {
  chunk_id: string
  chunk_version: string
  document_title: string
  heading: string
  heading_path: string[]
  source_path: string
  excerpt: string
  parser_version: string
  source_version: string
  content_sha256: string
  verification_status: 'verified'
}

export interface CoursewareSlideEvidence {
  slide_id: string
  status: CoursewareEvidenceStatus
  citations: CoursewareEvidenceCitation[]
  missing_points: string[]
}

export interface CoursewareEvidenceOverlay {
  contract_version: 'phase5.courseware-evidence.v1'
  status: CoursewareEvidenceStatus
  slides: CoursewareSlideEvidence[]
  missing_points: string[]
}

export interface RagResourceSources {
  contract_version: RagResourceContractVersion | 'unversioned'
  handout: RagResourceSourceView
  practice: RagResourceSourceView
  assessment: RagResourceSourceView
  learning_path: RagResourceSourceView
}

export interface CourseResourceSummary {
  slides_count: number
  has_practice_guide: boolean
  test_items_count: number
  has_learning_path: boolean
  has_review_report: boolean
}

export type ChapterStatusView = 'completed' | 'current' | 'pending'
export type SlideLayoutView = 'cover' | 'content' | 'summary'
export type PracticeTypeView = 'choice' | 'short_answer' | 'project'
export type ResourceTypeView = 'document' | 'video' | 'case' | 'external'

export interface CourseBasicInfoView {
  id: number
  title: string
  domain: string
  topic: string
  difficulty: CourseDifficulty
  difficultyLabel: string
  summary: string
  progress: number
  createdAt: string
  updatedAt: string
  isFavorite: boolean
  tags: string[]
  generationMode?: CourseGenerationMode
  courseVariant?: CourseVariant
  isPreview?: boolean
  sourcePreviewCourseId?: number | null
  formalCourseId?: number | null
  canGenerateFull?: boolean
  qualityStatus?: CourseQualityStatus | string
  qualityRiskLevel?: string
  qualityMessage?: string
  canStartLearning?: boolean
  resourceContractVersion?: RagResourceContractVersion | 'unversioned'
  learnerSegment?: RagLearnerSegment | null
  resourceSources?: RagResourceSources
  qualityGateVersion?: RagQualityGateVersion | null
}

export interface RagHandoutChapter {
  contract_version: RagResourceContractVersion
  chapter_id: string
  title: string
  learning_objectives: string[]
  knowledge_tags: string[]
  explanation: string
  worked_example: string
  common_misunderstandings: string[]
  checkpoint: string
}

export interface RagHandout {
  contract_version: RagResourceContractVersion
  learner_segment: RagLearnerSegment
  resource_source: RagResourceSource
  title: string
  summary: string
  learning_objectives: string[]
  chapters: RagHandoutChapter[]
}

export interface CourseChapterView {
  id: string
  title: string
  summary: string
  status: ChapterStatusView
  duration: string
  moduleTitle?: string
  keyPoints?: string[]
}

export interface ChapterExampleView {
  title: string
  description: string
  steps: string[]
}

export type ChapterContentTypeView = 'full' | 'summary'

export interface CourseContentSectionView {
  title: string
  explanation: string
  whyItMatters: string
  usageScenario: string
  example: string
  commonMistakes: string[]
  keyTerms: string[]
}

export interface CourseCaseStudyView {
  title: string
  description: string
  steps: string[]
  expectedResult: string
}

export interface CourseHandsOnTaskView {
  title: string
  description: string
  steps: string[]
  deliverables: string[]
  acceptanceCriteria: string[]
}

export interface CourseChapterContentView {
  chapterId: string
  title: string
  contentType?: ChapterContentTypeView
  summaryNotice?: string
  learningObjectives: string[]
  intro?: string
  paragraphs: string[]
  keyPoints: string[]
  sections?: CourseContentSectionView[]
  caseStudy?: CourseCaseStudyView
  handsOnTask?: CourseHandsOnTaskView
  checkQuestions?: string[]
  summary?: string
  nextStepSuggestion?: string
  example: ChapterExampleView
}

export interface CourseSlideView {
  id: string
  title: string
  subtitle?: string
  layout: SlideLayoutView
  points: string[]
  note?: string
  teachingObjective?: string
  example?: string | null
  speakerNotes?: string
  knowledgeTags?: string[]
  citations?: string[]
  difficultyMarker?: RagDifficulty
}

export interface PracticeOptionView {
  label: string
  value: string
}

export interface PracticeTaskView {
  id: string
  type: PracticeTypeView
  title: string
  description: string
  options?: PracticeOptionView[]
  placeholder?: string
  deliverables?: string[]
}

export interface RecommendedResourceView {
  id: string
  type: ResourceTypeView
  title: string
  description: string
  url: string
}

export interface CourseDetailView {
  basicInfo: CourseBasicInfoView
  chapters: CourseChapterView[]
  chapterContents: CourseChapterContentView[]
  slides: CourseSlideView[]
  practices: PracticeTaskView[]
  resources: RecommendedResourceView[]
  review?: CourseReviewView
  generationSource: GenerationSourceSummary
  handout?: RagHandout
  courseStructureTags: string[]
  /**
   * 由服务端课程 DTO 关联的只读多智能体任务；没有关联时必须为 null，
   * 前端不得自行创建或模拟任务。
   */
  multiAgentTaskId: number | null
}

export interface CoursePackageViewData {
  basicInfo?: CourseBasicInfoView
  chapters?: CourseChapterView[]
  chapterContents?: CourseChapterContentView[]
  resources?: RecommendedResourceView[]
  review?: CourseReviewView
}

export interface CoursePackage {
  course_id: number
  /**
   * 服务端已关联的 Stage 11 协作任务。该字段缺失不表示前端可创建任务。
   */
  multi_agent_task_id?: number | null
  title: string
  domain: string
  topic: string
  difficulty: CourseDifficulty
  summary: string
  status: CourseStatus
  review_status: CourseReviewStatus
  /** @deprecated Legacy mock-only compatibility. API consumers use CoursePackageResponse. */
  resource_contract_version?: RagResourceContractVersion | 'unversioned'
  /** @deprecated Legacy mock-only compatibility. API consumers use CoursePackageResponse. */
  learner_segment?: RagLearnerSegment | null
  /** @deprecated Legacy mock-only compatibility. API consumers use CoursePackageResponse. */
  resource_sources?: RagResourceSources
  generation_mode?: CourseGenerationMode
  course_variant?: CourseVariant
  is_preview?: boolean
  source_preview_course_id?: number | null
  formal_course_id?: number | null
  can_generate_full?: boolean
  quality_status?: CourseQualityStatus | string
  quality_risk_level?: string
  quality_message?: string
  can_start_learning?: boolean
  /** @deprecated Legacy mock-only compatibility. API consumers use CoursePackageResponse. */
  quality_gate_version?: RagQualityGateVersion | null
  resources: CourseResourceSummary
  generation_source: GenerationSourceSummary
  view?: CoursePackageViewData
}

export type CoursePackageResponse = CoursePackage & {
  resource_contract_version: RagResourceContractVersion | 'unversioned'
  learner_segment: RagLearnerSegment | null
  resource_sources: RagResourceSources
  quality_gate_version: RagQualityGateVersion | null
}

export interface SlideThumbnail {
  slide_no: number
  width: number
  height: number
  thumbnail_url: string
}

export interface CourseSlide {
  slide_no: number
  title: string
  content_html: string
  content_md?: string
  layout_type: 'cover' | 'content' | 'summary' | string
  used_chunk_ids?: string[]
}

export interface CourseSlidesResult {
  course_id: number
  /** @deprecated Legacy mock-only compatibility. API consumers use CourseSlidesResponse. */
  contract_version?: RagResourceContractVersion | 'unversioned'
  /** @deprecated Legacy mock-only compatibility. API consumers use CourseSlidesResponse. */
  learner_segment?: RagLearnerSegment | null
  /** @deprecated Legacy mock-only compatibility. API consumers use CourseSlidesResponse. */
  resource_source?: RagResourceSourceView
  current_slide_no?: number | null
  progress?: number
  /** Early Publish 感知：关联生成任务与运行状态，驱动课件页"生成中"模式。 */
  generation_task_id?: number | null
  generation_task_status?: 'created' | 'running' | 'completed' | 'failed' | 'cancelled' | string | null
  generation_running?: boolean
  slides: CourseSlide[]
  view_slides?: CourseSlideView[]
  handout?: RagHandout
  courseware_status?: CoursewareStatus
  courseware_error?: string | null
  courseware?: CoursewareDeck | null
  courseware_evidence?: CoursewareEvidenceOverlay | null
}

export type CourseSlidesResponse = CourseSlidesResult & {
  contract_version: RagResourceContractVersion | 'unversioned'
  learner_segment: RagLearnerSegment | null
  resource_source: RagResourceSourceView
  courseware_status: CoursewareStatus
  courseware_error: string | null
  courseware: CoursewareDeck | null
  courseware_evidence: CoursewareEvidenceOverlay | null
}

export interface RagPracticeStep {
  contract_version: RagResourceContractVersion
  step_id: string
  title: string
  instruction: string
  expected_observation: string
}

export interface RagCommonError {
  contract_version: RagResourceContractVersion
  symptom: string
  likely_cause: string
}

export interface RagTroubleshootingItem {
  contract_version: RagResourceContractVersion
  check: string
  action: string
  expected_result: string
}

export interface PracticeGuide {
  /** @deprecated Legacy mock-only compatibility. API consumers use PracticeGuideResponse. */
  contract_version?: RagResourceContractVersion | 'unversioned'
  /** @deprecated Legacy mock-only compatibility. API consumers use PracticeGuideResponse. */
  learner_segment?: RagLearnerSegment | null
  /** @deprecated Legacy mock-only compatibility. API consumers use PracticeGuideResponse. */
  resource_source?: RagResourceSourceView
  practice_guide_id?: number | null
  title: string
  objective: string
  prerequisites: string[]
  steps: Array<string | RagPracticeStep>
  acceptance_criteria: string[]
  validation_criteria?: string[]
  expected_deliverables?: string[]
  common_errors: Array<string | RagCommonError>
  troubleshooting?: RagTroubleshootingItem[]
  knowledge_tags?: string[]
  tasks?: PracticeTaskView[]
}

export type PracticeGuideResponse = PracticeGuide & {
  contract_version: RagResourceContractVersion | 'unversioned'
  learner_segment: RagLearnerSegment | null
  resource_source: RagResourceSourceView
}

export interface CourseTestItem {
  id: number
  question_type: string
  question: string
  options: string[]
  difficulty: CourseDifficulty
  score: number
  contract_version?: RagResourceContractVersion
  resource_source?: RagResourceSource
  item_id?: string
  assessment_dimension?: RagAssessmentDimension
  knowledge_tags?: string[]
  learner_segment?: RagLearnerSegment
  expected_capability?: string
}

export interface CourseTestItemsResult {
  course_id: number
  /** @deprecated Legacy mock-only compatibility. API consumers use CourseTestItemsResponse. */
  contract_version?: RagResourceContractVersion | 'unversioned'
  /** @deprecated Legacy mock-only compatibility. API consumers use CourseTestItemsResponse. */
  learner_segment?: RagLearnerSegment | null
  /** @deprecated Legacy mock-only compatibility. API consumers use CourseTestItemsResponse. */
  resource_source?: RagResourceSourceView
  assessment_title?: string
  items: CourseTestItem[]
}

export type CourseTestItemsResponse = CourseTestItemsResult & {
  contract_version: RagResourceContractVersion | 'unversioned'
  learner_segment: RagLearnerSegment | null
  resource_source: RagResourceSourceView
}

export interface CoursePathNode {
  order: number
  title: string
  status: 'completed' | 'current' | 'pending'
  contract_version?: RagResourceContractVersion
  node_id?: string
  goal?: string
  knowledge_tags?: string[]
  required_deliverable?: string
  completion_criteria?: string
  recommended_minutes?: number
  next_node_id?: string | null
}

export interface CourseLearningPathResult {
  /** @deprecated Legacy mock-only compatibility. API consumers use CourseLearningPathResponse. */
  contract_version?: RagResourceContractVersion | 'unversioned'
  /** @deprecated Legacy mock-only compatibility. API consumers use CourseLearningPathResponse. */
  learner_segment?: RagLearnerSegment | null
  /** @deprecated Legacy mock-only compatibility. API consumers use CourseLearningPathResponse. */
  resource_source?: RagResourceSourceView
  path_nodes: CoursePathNode[]
  current_node_id?: string | null
  next_recommendation: string
  generation_source: GenerationSourceSummary
}

export type CourseLearningPathResponse = CourseLearningPathResult & {
  contract_version: RagResourceContractVersion | 'unversioned'
  learner_segment: RagLearnerSegment | null
  resource_source: RagResourceSourceView
}

export interface CourseReviewReport {
  review_status: CourseReviewStatus
  risk_level: 'low' | 'medium' | 'high' | string
  hallucination_risk: number | null
  knowledge_coverage: number | null
  difficulty_match: number | null
  metrics_status: 'measured' | 'not_measured' | 'unavailable'
  summary: string
  /** @deprecated Legacy mock-only compatibility. API consumers use CourseReviewReportResponse. */
  quality_gate_version?: RagQualityGateVersion | null
  issues?: CourseReviewIssue[]
  revision_suggestions?: string[]
  quality_status?: CourseQualityStatus | string
  quality_risk_level?: string
  quality_message?: string
  can_start_learning?: boolean
  can_generate_full?: boolean
  generation_mode?: CourseGenerationMode
  course_variant?: CourseVariant
  is_preview?: boolean
  quality_correction?: CourseQualityCorrectionView
  assessment_coverage?: {
    full_chapters: number
    covered_chapters: number
    summary_chapters: number
  }
}

export interface CourseReviewIssue {
  issue_type?: string
  issueType?: string
  severity: string
  location?: string
  description: string
  suggestion: string
  evidence?: string
  requires_regeneration?: boolean
  requiresRegeneration?: boolean
}

export interface CourseQualityCorrectionView {
  triggered?: boolean
  status?: 'success' | 'partial' | 'skipped' | 'failed' | string
  summary?: string
  initial_review_status?: string
  final_review_status?: string
  expanded_chapters?: number
  regenerated_assessments?: boolean
  failure_reason?: string
  [key: string]: unknown
}

export interface CourseReviewView {
  reviewStatus: CourseReviewStatus | string
  riskLevel: string
  summary: string
  issues: CourseReviewIssue[]
  revisionSuggestions: string[]
  qualityStatus?: CourseQualityStatus | string
  qualityRiskLevel?: string
  qualityMessage?: string
  canStartLearning?: boolean
  qualityCorrection?: CourseQualityCorrectionView
  assessmentCoverage?: {
    full_chapters: number
    covered_chapters: number
    summary_chapters: number
  }
}

export interface CourseDetailViewSource {
  coursePackage: CoursePackage
  slidesResult?: CourseSlidesResult
  practiceGuide?: PracticeGuide
  learningPath?: CourseLearningPathResult
  reviewReport?: CourseReviewReport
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
  return labelMap[String(difficulty)] ?? String(difficulty)
}

function normalizeSlideLayout(layout: CourseSlide['layout_type']): SlideLayoutView {
  if (layout === 'cover' || layout === 'summary') return layout
  return 'content'
}

function normalizeCoursewareLayout(layout: CoursewareLayoutHint): SlideLayoutView {
  if (layout === 'cover' || layout === 'summary') return layout
  return 'content'
}

function toBasicInfoView(coursePackage: CoursePackage): CourseBasicInfoView {
  const fallback: CourseBasicInfoView = {
    id: coursePackage.course_id,
    title: coursePackage.title,
    domain: coursePackage.domain,
    topic: coursePackage.topic,
    difficulty: coursePackage.difficulty,
    difficultyLabel: getDifficultyLabel(coursePackage.difficulty),
    summary: coursePackage.summary,
    progress: 0,
    createdAt: '',
    updatedAt: '',
    isFavorite: false,
    tags: [coursePackage.topic].filter(Boolean),
    generationMode: coursePackage.generation_mode,
    courseVariant: coursePackage.course_variant,
    isPreview: coursePackage.is_preview,
    sourcePreviewCourseId: coursePackage.source_preview_course_id,
    formalCourseId: coursePackage.formal_course_id,
    canGenerateFull: coursePackage.can_generate_full,
    qualityStatus: coursePackage.quality_status ?? coursePackage.review_status,
    qualityRiskLevel: coursePackage.quality_risk_level,
    qualityMessage: coursePackage.quality_message,
    canStartLearning: coursePackage.can_start_learning,
  }
  const basicInfo = coursePackage.view?.basicInfo ?? fallback

  return {
    ...basicInfo,
    generationMode: coursePackage.generation_mode ?? basicInfo.generationMode,
    courseVariant: coursePackage.course_variant ?? basicInfo.courseVariant,
    isPreview: coursePackage.is_preview ?? basicInfo.isPreview,
    sourcePreviewCourseId: coursePackage.source_preview_course_id ?? basicInfo.sourcePreviewCourseId,
    formalCourseId: coursePackage.formal_course_id ?? basicInfo.formalCourseId,
    canGenerateFull: coursePackage.can_generate_full ?? basicInfo.canGenerateFull,
    qualityStatus: coursePackage.quality_status ?? basicInfo.qualityStatus ?? coursePackage.review_status,
    qualityRiskLevel: coursePackage.quality_risk_level ?? basicInfo.qualityRiskLevel,
    qualityMessage: coursePackage.quality_message ?? basicInfo.qualityMessage,
    canStartLearning: coursePackage.can_start_learning ?? basicInfo.canStartLearning,
    resourceContractVersion:
      coursePackage.resource_contract_version ?? basicInfo.resourceContractVersion,
    learnerSegment: coursePackage.learner_segment !== undefined
      ? coursePackage.learner_segment
      : basicInfo.learnerSegment,
    resourceSources: coursePackage.resource_sources ?? basicInfo.resourceSources,
    qualityGateVersion: coursePackage.quality_gate_version !== undefined
      ? coursePackage.quality_gate_version
      : basicInfo.qualityGateVersion,
  }
}

export type CourseReviewReportResponse = CourseReviewReport & {
  quality_gate_version: RagQualityGateVersion | null
}

function toSlidesView(slidesResult?: CourseSlidesResult): CourseSlideView[] {
  if (!slidesResult) return []
  if (slidesResult.courseware?.slides.length) {
    return slidesResult.courseware.slides.map((slide) => ({
      id: slide.slide_id,
      title: slide.title,
      subtitle: slide.subtitle,
      layout: normalizeCoursewareLayout(slide.layout_hint),
      points: slide.key_points,
      teachingObjective: slide.teaching_objective,
      example: slide.example,
      speakerNotes: slide.speaker_notes,
      knowledgeTags: slide.knowledge_tags,
      citations: slide.citations,
      difficultyMarker: slide.difficulty_marker,
    }))
  }
  if (slidesResult.view_slides) return slidesResult.view_slides

  return slidesResult.slides.map((slide) => ({
    id: `slide-${slide.slide_no}`,
    title: slide.title,
    layout: normalizeSlideLayout(slide.layout_type),
    points: slide.content_html
      .replace(/<[^>]*>/g, '\n')
      .split('\n')
      .map((item) => item.trim())
      .filter(Boolean),
  }))
}

function toPracticeTasks(guide?: PracticeGuide): PracticeTaskView[] {
  if (!guide) return []
  if (guide.tasks) return guide.tasks
  const fallbackDeliverables = guide.steps.map((step) =>
    typeof step === 'string' ? step : step.instruction,
  )

  return [
    {
      id: 'practice-guide',
      type: 'project',
      title: guide.title,
      description: guide.objective,
      deliverables: guide.expected_deliverables?.length
        ? guide.expected_deliverables
        : guide.acceptance_criteria.length > 0
          ? guide.acceptance_criteria
          : fallbackDeliverables,
    },
  ]
}

function toChaptersView(
  coursePackage: CoursePackage,
  learningPath?: CourseLearningPathResult,
): CourseChapterView[] {
  if (coursePackage.view?.chapters) {
    return coursePackage.view.chapters
  }

  return (
    learningPath?.path_nodes.map((node) => ({
      id: `chapter-${node.order}`,
      title: node.title,
      summary: learningPath.next_recommendation,
      status: node.status,
      duration: '',
    })) ?? []
  )
}

function toChapterContentsView(
  coursePackage: CoursePackage,
  chapters: CourseChapterView[],
  practiceGuide?: PracticeGuide,
): CourseChapterContentView[] {
  if (coursePackage.view?.chapterContents) {
    return coursePackage.view.chapterContents.map(normalizeChapterContentView)
  }

  void chapters
  void practiceGuide
  return []
}

function normalizeChapterContentView(content: CourseChapterContentView): CourseChapterContentView {
  return {
    ...content,
    contentType: content.contentType ?? 'full',
    learningObjectives: content.learningObjectives ?? [],
    paragraphs: content.paragraphs ?? [],
    keyPoints: content.keyPoints ?? [],
    sections: content.sections ?? [],
    checkQuestions: content.checkQuestions ?? [],
    example: content.example ?? { title: '', description: '', steps: [] },
  }
}

function toReviewView(reviewReport?: CourseReviewReport, coursePackage?: CoursePackage): CourseReviewView | undefined {
  const packageReview = coursePackage?.view?.review
  if (
    packageReview &&
    ((packageReview.issues?.length ?? 0) > 0 ||
      packageReview.summary ||
      packageReview.reviewStatus !== 'pending')
  ) {
    return packageReview
  }
  if (!reviewReport) return undefined
  return {
    reviewStatus: reviewReport.review_status,
    riskLevel: reviewReport.risk_level,
    summary: reviewReport.summary,
    issues: reviewReport.issues ?? [],
    revisionSuggestions: reviewReport.revision_suggestions ?? [],
    qualityStatus: reviewReport.quality_status,
    qualityRiskLevel: reviewReport.quality_risk_level,
    qualityMessage: reviewReport.quality_message,
    canStartLearning: reviewReport.can_start_learning,
    qualityCorrection: reviewReport.quality_correction,
    assessmentCoverage: reviewReport.assessment_coverage,
  }
}

export function toCourseDetailView({
  coursePackage,
  slidesResult,
  practiceGuide,
  learningPath,
  reviewReport,
}: CourseDetailViewSource): CourseDetailView {
  const chapters = toChaptersView(coursePackage, learningPath)
  const handout = slidesResult?.handout
  const courseStructureTags = handout
    ? Array.from(new Set(handout.chapters.flatMap((chapter) => chapter.knowledge_tags)))
    : []

  return {
    basicInfo: toBasicInfoView(coursePackage),
    chapters,
    chapterContents: toChapterContentsView(coursePackage, chapters, practiceGuide),
    slides: toSlidesView(slidesResult),
    practices: toPracticeTasks(practiceGuide),
    resources: coursePackage.view?.resources ?? [],
    review: toReviewView(reviewReport, coursePackage),
    generationSource: coursePackage.generation_source,
    handout,
    courseStructureTags,
    multiAgentTaskId: coursePackage.multi_agent_task_id ?? null,
  }
}

const LEGACY_RESOURCE_SOURCES: RagResourceSources = {
  contract_version: 'unversioned',
  handout: 'unknown',
  practice: 'unknown',
  assessment: 'unknown',
  learning_path: 'unknown',
}

function toCoursePackageResponse(result: CoursePackage): CoursePackageResponse {
  return {
    ...result,
    resource_contract_version: result.resource_contract_version ?? 'unversioned',
    learner_segment: result.learner_segment ?? null,
    resource_sources: result.resource_sources ?? LEGACY_RESOURCE_SOURCES,
    quality_gate_version: result.quality_gate_version ?? null,
  }
}

function toCourseSlidesResponse(result: CourseSlidesResult): CourseSlidesResponse {
  return {
    ...result,
    contract_version: result.contract_version ?? 'unversioned',
    learner_segment: result.learner_segment ?? null,
    resource_source: result.resource_source ?? 'unknown',
    courseware_status: result.courseware_status ?? (result.courseware ? 'ready' : 'fallback'),
    courseware_error: result.courseware_error ?? null,
    courseware: result.courseware ?? null,
    courseware_evidence: result.courseware_evidence ?? null,
  }
}

function toPracticeGuideResponse(result: PracticeGuide): PracticeGuideResponse {
  return {
    ...result,
    contract_version: result.contract_version ?? 'unversioned',
    learner_segment: result.learner_segment ?? null,
    resource_source: result.resource_source ?? 'unknown',
  }
}

function toCourseTestItemsResponse(result: CourseTestItemsResult): CourseTestItemsResponse {
  return {
    ...result,
    contract_version: result.contract_version ?? 'unversioned',
    learner_segment: result.learner_segment ?? null,
    resource_source: result.resource_source ?? 'unknown',
  }
}

function toCourseReviewReportResponse(result: CourseReviewReport): CourseReviewReportResponse {
  return {
    ...result,
    quality_gate_version: result.quality_gate_version ?? null,
  }
}

export function toCourseLearningPathResult(
  result: CourseLearningPathResult,
): CourseLearningPathResponse {
  return {
    ...result,
    contract_version: result.contract_version ?? 'unversioned',
    learner_segment: result.learner_segment ?? null,
    resource_source: result.resource_source ?? 'unknown',
    path_nodes: result.path_nodes.map((node, index) => ({
      ...node,
      order: node.order ?? index + 1,
    })),
  }
}

export async function getCoursePackage(courseId: number): Promise<CoursePackageResponse> {
  if (isMockEnabled('course')) {
    const result = await courseMockAdapter.getMockCoursePackage(courseId)
    return toCoursePackageResponse(result)
  }

  return api.get<CoursePackageResponse>(`/courses/${courseId}`)
}

export async function getCourseSlides(courseId: number): Promise<CourseSlidesResponse> {
  if (isMockEnabled('course')) {
    const result = await courseMockAdapter.getMockCourseSlides(courseId)
    return toCourseSlidesResponse(result)
  }

  return api.get<CourseSlidesResponse>(`/courses/${courseId}/slides`)
}

export async function getPracticeGuide(courseId: number): Promise<PracticeGuideResponse> {
  if (isMockEnabled('course')) {
    const result = await courseMockAdapter.getMockPracticeGuide(courseId)
    return toPracticeGuideResponse(result)
  }

  return api.get<PracticeGuideResponse>(`/courses/${courseId}/practice-guide`)
}

export async function getCourseTestItems(courseId: number): Promise<CourseTestItemsResponse> {
  if (isMockEnabled('course')) {
    const result = await courseMockAdapter.getMockCourseTestItems(courseId)
    return toCourseTestItemsResponse(result)
  }

  return api.get<CourseTestItemsResponse>(`/courses/${courseId}/test-items`)
}

export async function getCourseLearningPath(courseId: number) {
  if (isMockEnabled('course')) {
    const result = await courseMockAdapter.getMockCourseLearningPath(courseId)
    return toCourseLearningPathResult(result)
  }

  const result = await api.get<CourseLearningPathResponse>(`/courses/${courseId}/learning-path`)
  return toCourseLearningPathResult(result)
}

export async function getCourseReviewReport(courseId: number): Promise<CourseReviewReportResponse> {
  if (isMockEnabled('course')) {
    const result = await courseMockAdapter.getMockCourseReviewReport(courseId)
    return toCourseReviewReportResponse(result)
  }

  return api.get<CourseReviewReportResponse>(`/courses/${courseId}/review-report`)
}

export interface GenerateFullCourseResult {
  task_id: number
  status: string
  current_stage: string
  generation_mode?: CourseGenerationMode
  course_variant?: CourseVariant
  is_preview?: boolean
  source_preview_course_id?: number | null
  can_generate_full?: boolean
}

export function generateFullCourse(courseId: number) {
  const scope = `generate-full:${courseId}`
  const idempotencyKey = getOrCreateGenerationIdempotencyKey(scope)
  return api.post<GenerateFullCourseResult>(
    `/courses/${courseId}/generate-full`,
    undefined,
    { headers: { 'Idempotency-Key': idempotencyKey } },
  ).then((created) => {
    clearGenerationIdempotencyKey(scope, idempotencyKey)
    return created
  })
}

export async function getSlideThumbnails(courseId: number): Promise<SlideThumbnail[]> {
  if (isMockEnabled('course')) {
    return []
  }

  const data = await api.get<{ thumbnails: SlideThumbnail[] }>(
    `/courses/${courseId}/slides/thumbnails`,
  )
  return data.thumbnails
}

export function getSlideThumbnailUrl(courseId: number, slideNo: number): string {
  return `/api/v1/courses/${courseId}/slides/${slideNo}/thumbnail`
}

export async function generateSlideThumbnail(
  courseId: number,
  slideNo: number,
): Promise<SlideThumbnail> {
  if (isMockEnabled('course')) {
    return {
      slide_no: slideNo,
      width: 320,
      height: 180,
      thumbnail_url: getSlideThumbnailUrl(courseId, slideNo),
    }
  }

  return api.post<SlideThumbnail>(`/courses/${courseId}/slides/${slideNo}/thumbnail`)
}

export const courseApi = {
  getCoursePackage,
  getCourseSlides,
  getPracticeGuide,
  getCourseTestItems,
  getCourseLearningPath,
  getCourseReviewReport,
  generateFullCourse,
  getSlideThumbnails,
  getSlideThumbnailUrl,
  generateSlideThumbnail,
  toCourseDetailView,
  toCourseLearningPathResult,
}
