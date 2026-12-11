/**
 * 课程生成页面相关类型定义
 */

/** Agent 执行状态 */
export type AgentStatus = 'waiting' | 'processing' | 'completed' | 'failed' | 'fallback'

export interface AgentDecisionScore {
  agent_key: string
  agent_name: string
  dimensions: Readonly<Record<string, number>>
  overall_score: number
  rationale: string
}

export interface AgentDecisionDispute {
  topic: string
  severity: 'low' | 'medium' | 'high' | string
  participants: readonly string[]
  opinions: Readonly<Record<string, string>>
  decision: string
  evidence: readonly string[]
  decision_status?: 'not_applicable' | 'resolved' | 'unresolved'
  evidence_status?: 'complete' | 'incomplete'
  missing_fields?: readonly string[]
}

export interface AgentDecisionVote {
  agent_key: string
  agent_name: string
  vote: string
  vote_label: string
  reason: string
  confidence: number
}

export interface AgentDecisionArbitration {
  final_action: string
  action_label: string
  reason: string
  rule_basis: readonly string[]
  evidence: readonly string[]
  quality_status: string
  can_start_learning: boolean
}

/** 单个 Agent 节点 */
export interface AgentNode {
  id: string
  name: string
  status: AgentStatus
  summary: string
  input?: string
  output?: string
  duration?: number // 耗时（秒）
  source?: string
  fallbackUsed?: boolean
  fallbackReason?: string
  outputSummary?: string
  errorMessage?: string
  modelProvider?: string
  modelName?: string
  riskLevel?: string
  profileSummary?: {
    current_level?: string
    recommended_difficulty?: string
    weak_points?: string[]
    strong_points?: string[]
    evidence_count?: number
    diagnosis_summary?: string
  } | null
  profileWeakPoints?: string[]
  profileEvidenceSources?: string[]
  scores?: AgentDecisionScore[]
  disputes?: AgentDecisionDispute[]
  votes?: AgentDecisionVote[]
  arbitration?: AgentDecisionArbitration | null
  collaborationSummary?: string
  // 11A: 决策产物协同形态与人类可读标签（可选，缺省不渲染）
  collaborationMode?: 'rule_derived' | 'single_llm_synthesis' | 'mock' | 'multi_agent_independent' | 'unknown'
  truthLabel?: string
}

/** 课程章节 */
export interface CourseChapter {
  title: string
  sections: string[]
}

/** 推荐资源 */
export interface RecommendedResource {
  title: string
  type: string
  url: string
}

/** 学习任务 */
export interface LearningTask {
  title: string
  description: string
  type: 'practice' | 'reading' | 'exercise'
}

/** 课程生成结果 */
export interface CourseResult {
  courseId?: number
  generationMode?: 'project_fast' | 'full' | 'fast' | string
  courseVariant?: 'preview' | 'personal' | 'formal' | string
  isPreview?: boolean
  sourcePreviewCourseId?: number | null
  formalCourseId?: number | null
  canGenerateFull?: boolean
  title: string
  description: string
  targetAudience: string
  learningGoals: string[]
  chapters: CourseChapter[]
  resources: RecommendedResource[]
  tasks: LearningTask[]
  qualityStatus?: 'passed' | 'warning' | 'rejected' | string
  qualityRiskLevel?: string
  qualityMessage?: string
  canStartLearning?: boolean
  qualityCorrection?: {
    status?: 'success' | 'partial' | 'skipped' | 'failed' | string
    summary?: string
    expanded_chapters?: number
    regenerated_assessments?: boolean
    final_review_status?: string
    failure_reason?: string
    [key: string]: unknown
  }
}

/** 用户画像摘要 */
export interface UserProfileSummary {
  goal: string
  level: string
  strengths: string[]
  weaknesses: string[]
  preference: string
  recommendation: string
}

/** 对话消息 */
export interface ChatMessage {
  id: string
  role: 'user' | 'ai'
  content: string
  timestamp: string
}

/** 历史生成记录 */
export interface GenerationHistory {
  id: number
  title: string
  createdAt: string
  status: 'completed' | 'generating' | 'failed'
}
