import { api } from './request'
import type { PaginatedData } from './types'

export type TutorKnowledgeStatus =
  | 'grounded'
  | 'partially_grounded'
  | 'knowledge_insufficient'
  | 'unsupported'

export interface TutorCitation {
  citation_id: string
  document_title: string
  heading: string | null
  excerpt: string
  source_label: string
  knowledge_base_version: string | null
}

export interface TutorSuggestedAction {
  action_type: string
  label: string
  reason: string
  course_id: number | null
  recommendation_id?: number | null
}

export interface TutorSafeUsage {
  input_tokens: number | null
  output_tokens: number | null
  request_count: number
  finish_reason: string | null
  latency_ms: number | null
  usage_complete: boolean
}

export interface TutorAnswer {
  contract_version: string
  answer: string
  answer_blocks: Array<{ text: string; citation_ids: string[] }>
  answer_type: string
  learner_segment: string
  course_id: number
  chapter_id: string | null
  slide_no: number | null
  knowledge_status: TutorKnowledgeStatus
  citations: TutorCitation[]
  missing_points: string[]
  suggested_actions: TutorSuggestedAction[]
  source: string
  course_source: string
  course_seed_family: string | null
  course_seed_key: string | null
  course_seed_version: string | null
  profile_source: string
  profile_seed_family: string | null
  profile_seed_key: string | null
  profile_seed_version: string | null
  seed_notice: string | null
  fallback_used: boolean
  execution_mode: string
  error_code: string | null
  safe_usage: TutorSafeUsage
}

export interface TutorMessage {
  id: number
  session_id: number
  sequence_no: number
  role: 'user' | 'assistant'
  status: string
  content: string | null
  answer: TutorAnswer | null
  source: string
  course_source: string
  profile_source: string
  fallback_used: boolean
  execution_mode: string
  error_code: string | null
  safe_usage: TutorSafeUsage | null
  created_at: string
}

export interface TutorSession {
  id: number
  course_id: number
  title: string
  status: string
  message_count: number
  last_message_at: string
  created_at: string
  updated_at: string
}

export interface TutorRequest {
  id: number
  course_id: number
  session_id: number | null
  status: string
  http_status: number | null
  error_code: string | null
  replayed: boolean
  retryable: boolean
  created_at: string
  completed_at: string | null
}

export interface TutorMessageResponse {
  request: TutorRequest
  session: TutorSession
  user_message: TutorMessage
  assistant_message: TutorMessage
  answer: TutorAnswer
  interaction_event_id?: number | null
}

export interface TutorRunningResponse {
  request_id: number
  status: string
  retry_after_seconds: number
}

export interface CreateTutorMessagePayload {
  session_id?: number
  question: string
  chapter_id?: string
  slide_no?: number
  slide_id?: string
  retry_of_message_id?: number
  client_request_id: string
}

export interface TutorSessionDetail {
  session: TutorSession
  messages: PaginatedData<TutorMessage>
}

export interface TutorSessionTombstone {
  session_id: number
  status: string
  content_purged: boolean
  deleted_at: string
}

export const tutorApi = {
  createMessage(courseId: number, payload: CreateTutorMessagePayload) {
    // 真实 LLM 回答是同步调用（后端 tutor_timeout_seconds=90，超时自动回退
    // 确定性回答），默认 MUTATION_TIMEOUT=30s 会掐断正常的长回答。
    return api.post<TutorMessageResponse | TutorRunningResponse>(
      `/courses/${courseId}/tutor/messages`,
      payload,
      { timeout: 120_000 },
    )
  },
  getSessions(courseId: number, page = 1, pageSize = 50) {
    return api.get<PaginatedData<TutorSession>>(
      `/courses/${courseId}/tutor/sessions`,
      { page, page_size: pageSize },
    )
  },
  getRequest(requestId: number) {
    return api.get<TutorRequest>(`/tutor/requests/${requestId}`)
  },
  getSession(sessionId: number, page = 1, pageSize = 100) {
    return api.get<TutorSessionDetail>(`/tutor/sessions/${sessionId}`, { page, page_size: pageSize })
  },
  deleteSession(sessionId: number) {
    return api.delete<TutorSessionTombstone>(`/tutor/sessions/${sessionId}`)
  },
}
