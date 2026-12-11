/**
 * 管理端只读投影类型。
 *
 * 这些类型刻意只描述管理界面允许显示的白名单字段；不要把 ORM 实体、
 * Prompt、Provider 原文或 Agent 原始输入输出直接扩散到前端。
 */
export type AdminAvailabilityState = 'available' | 'partial' | 'unavailable'

export interface AdminAvailability<T> {
  availability: AdminAvailabilityState
  data: T | null
  reason_code?: string | null
}

export interface AdminPage<T> {
  items: T[]
  page: number
  page_size: number
  total: number
}

export interface AdminListParams {
  page?: number
  page_size?: number
  sort_by?: string
  sort_order?: 'asc' | 'desc'
  keyword?: string
}

export interface AdminDataProvenance {
  content_source?: string | null
  execution_mode?: string | null
  is_demo?: boolean | null
  synthetic_trace?: boolean | null
}

export interface AdminFormalGateSnapshot {
  schema_version?: string
  snapshot_status?: 'historical' | string
  is_live?: boolean
  report_date?: string
  run_id?: string
  session_id?: string
  document_baseline_commit?: string
  candidate_commit?: string
  source_report_sha256?: string
  superseded_by?: string | null
  statuses?: Record<string, string>
  overall_gate?: string | null
}

export interface AdminMetric {
  key: string
  label: string
  value: number | string | null
  unit?: string | null
  availability?: AdminAvailabilityState
  reason_code?: string | null
}

export interface AdminDashboard {
  metrics?: AdminMetric[]
  formal_gate?: AdminFormalGateSnapshot | null
  recent_failures?: AdminGenerationTask[]
  recent_agent_runs?: AdminAgentRun[]
  recent_audit_events?: AdminAuditEvent[]
  generation_sources?: Array<{ content_source: string; count: number }>
  review_statuses?: Array<{ status: string; count: number }>
  generated_at?: string
  data_scope?: string
  includes_demo?: boolean
  data_sources?: string[]
}

export interface AdminOperationPoint {
  date: string
  value: number | null
  availability?: AdminAvailabilityState
  reason_code?: string | null
}

export interface AdminOperations {
  period?: { start?: string; end?: string; days?: number }
  timezone?: string
  generated_at?: string
  data_scope?: string
  includes_demo?: boolean
  data_sources?: string[]
  series?: Array<{
    key: string
    label: string
    scope?: string | null
    points: AdminOperationPoint[]
    availability?: AdminAvailabilityState
    reason_code?: string | null
  }>
  generation_source_distribution?: Array<{ content_source: string; count: number }>
}

export interface AdminGenerationTask extends AdminDataProvenance {
  task_id: number
  user_id?: number | null
  user_name?: string | null
  course_id?: number | null
  course_title?: string | null
  status: string
  current_stage?: string | null
  progress?: number | null
  created_at?: string | null
  updated_at?: string | null
  provider?: string | null
  model?: string | null
  fallback?: boolean | null
  package_status?: string | null
  quality_gate?: string | null
  usage_status?: string | null
  token_count?: number | null
  cost_cny?: number | null
}

export interface AdminGenerationTaskDetail extends AdminGenerationTask {
  safe_error_code?: string | null
  stages?: Array<{
    stage: string
    status: string
    started_at?: string | null
    ended_at?: string | null
    duration_ms?: number | null
    source?: string | null
  }>
  evidence?: AdminEvidenceProjection | null
  task7_receipt?: AdminAvailability<AdminTask7Receipt>
}

/**
 * 管理员取消任务的安全回执。仅返回状态变化，不返回生成参数、Provider 原文或错误原文。
 */
export interface AdminCancelResult {
  task_id: number
  status: string
  changed: boolean
}

export interface AdminEvidenceProjection {
  retrieval?: AdminAvailability<AdminRetrievalEvidence>
  knowledge_bundle?: AdminAvailability<AdminKnowledgeBundle>
  evidence_sidecar?: AdminAvailability<AdminEvidenceSidecar>
}

export interface AdminRetrievalEvidence {
  retrieved_chunks?: AdminEvidenceChunk[]
  retrieved_count?: number
  knowledge_insufficient?: boolean
  manifest_status?: string | null
}

export interface AdminEvidenceChunk {
  chunk_id: string
  source_path?: string | null
  heading_path?: string | null
  excerpt?: string | null
  content_hash?: string | null
  verification_status?: string | null
}

export interface AdminKnowledgeBundle {
  schema_version?: string
  knowledge_insufficient?: boolean | null
  used_chunks?: AdminEvidenceChunk[]
}

export interface AdminEvidenceSidecar {
  schema_version?: string
  consumed_refs?: string[]
  actual_used_refs?: string[]
  artifact_binding_status?: string | null
}

export interface AdminTask7Receipt {
  schema_version?: string
  used_refs?: string[]
  consumed_refs?: string[]
  requested_refs?: string[]
  retrieved_refs?: string[]
}

export interface AdminAgent {
  agent_key: string
  agent_name: string
  stage?: string | null
  run_count?: number | null
  success_count?: number | null
  failed_count?: number | null
  last_run_at?: string | null
}

export interface AdminAgentRun extends AdminDataProvenance {
  run_id: number
  task_id?: number | null
  agent_key: string
  agent_name?: string | null
  status: string
  stage?: string | null
  duration_ms?: number | null
  created_at?: string | null
  finished_at?: string | null
  safe_error_code?: string | null
}

export interface AdminAuditEvent {
  event_id: string
  event_source: 'admin_action' | 'generation_agent' | 'tutor_dispatch' | 'formal_acceptance'
  action: string
  resource_type?: string | null
  resource_id?: string | number | null
  result?: string | null
  safe_error_code?: string | null
  actor_name?: string | null
  created_at?: string | null
  trace_id?: string | null
  provider_called?: boolean | null
  provenance?: AdminDataProvenance | null
  formal_gate?: AdminFormalGateSnapshot | null
}

export interface AdminCourse extends AdminDataProvenance {
  course_id: number
  title: string
  status?: string | null
  review_status?: string | null
  difficulty?: string | null
  slide_count?: number | null
  practice_count?: number | null
  test_count?: number | null
  path_count?: number | null
  created_at?: string | null
  updated_at?: string | null
}

export interface AdminCourseDetail extends AdminCourse {
  chapter_count?: AdminAvailability<number>
  evidence?: AdminEvidenceProjection | null
}

export interface AdminResource {
  resource_id: string
  title: string
  resource_type?: string | null
  relative_path?: string | null
  status?: string | null
  created_at?: string | null
  source_hash?: string | null
}

export interface AdminKnowledgeBase {
  knowledge_base_id: string
  name: string
  description?: string | null
  document_count?: number | null
  chunk_count?: number | null
  manifest_status?: string | null
  embedding_status?: string | null
  index_status?: string | null
}

export interface AdminKnowledgeBaseDetail extends AdminKnowledgeBase {
  documents?: AdminResource[]
  chunks?: AdminEvidenceChunk[]
}

export interface AdminUser {
  user_id: number
  username: string
  nickname?: string | null
  role: 'admin' | 'user'
  status: 'active' | 'disabled'
  email_masked?: string | null
  phone_masked?: string | null
  created_at?: string | null
  updated_at?: string | null
  last_login_at?: string | null
}

export interface AdminUserDetail extends AdminUser {
  profile_status?: string | null
  course_count?: number | null
  task_count?: number | null
}

/**
 * 管理员可写字段的白名单。expected_updated_at 用于后端乐观并发控制。
 */
export interface AdminUserPatch {
  expected_updated_at: string
  status?: 'active' | 'disabled'
  role?: 'admin' | 'user'
}

export interface AdminRole {
  role_key: 'admin' | 'user'
  display_name: string
  description?: string | null
  permissions: string[]
  editable?: boolean
}

export interface AdminSystemStatus {
  app_env?: string | null
  app_version?: string | null
  app_git_commit?: string | null
  provider_type?: string | null
  provider_model?: string | null
  provider_configured?: boolean | null
  provider_verified?: boolean | null
  database_status?: string | null
  knowledge_base_status?: string | null
  vector_store_status?: string | null
  storage_status?: string | null
  feature_flags?: Array<{ key: string; enabled: boolean | null; availability?: AdminAvailabilityState }>
  formal_gate?: AdminFormalGateSnapshot | null
  includes_demo?: boolean
}

export interface AdminQueryState<T> {
  state: 'loading' | 'ready' | 'empty' | 'error' | 'timeout' | 'forbidden' | 'cancelled'
  value: T | null
  message: string | null
}

// ---- Stage 12A 只读治理 ----

export interface AdminGovernanceOverview {
  knowledge: {
    documents_total: number
    documents_formal: number
    chunks_total: number
    index_versions_total: number
    index_versions_validated: number
    retrieval_runs_total: number
    retrieval_runs_fallback: number
    lineage_total: number
    lineage_stale_needs_review: number
  }
  tasks: {
    generation_tasks_total: number
    multi_agent_tasks_total: number
    multi_agent_finalized: number
  }
  learning: {
    learner_profiles_total: number
    mastery_snapshots_total: number
    review_logs_total: number
    review_logs_human_authored: number
  }
  provenance: {
    data_scope: string
    data_sources: string[]
    reproducibility?: string
  }
}

export interface AdminGovernanceDocument {
  id: number
  knowledge_base_id: string
  document_key: string
  source_path: string
  source_format: string
  data_scope: string
  status: string
  title?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface AdminGovernanceDocumentDetail extends AdminGovernanceDocument {
  versions: Array<{
    id: number
    version_key: string
    source_version: string
    source_sha256: string
    source_size_bytes: number
    media_type: string
    parser_name: string
    parser_version: string
    parse_status: string
    parse_error_code?: string | null
    execution_mode: string
    provider_role: string
    data_scope: string
    created_at?: string | null
  }>
}

export interface AdminGovernanceChunk {
  id: number
  document_version_id: number
  knowledge_base_id: string
  knowledge_base_version: string
  data_scope: string
  chunk_id: string
  chunk_version: string
  sequence_no: number
  heading_path?: string[] | null
  occurrence_index: number
  excerpt: string
  content_sha256: string
  verification_status: string
}

export interface AdminGovernanceIndexVersion {
  id: number
  index_key: string
  knowledge_base_id: string
  version_key: string
  data_scope: string
  status: string
  signature_sha256: string
  signature_complete: boolean
  source_set_sha256: string
  execution_mode: string
  provider_role: string
  failure_code?: string | null
  built_at?: string | null
  validated_at?: string | null
  created_at?: string | null
}

export interface AdminGovernanceRetrievalRun {
  id: number
  run_key: string
  query_sha256: string
  purpose: string
  knowledge_base_id: string
  data_scope: string
  index_version_id: number
  top_k: number
  status: string
  candidate_count: number
  latency_ms: number
  fallback_used: boolean
  fallback_reason_code?: string | null
  safety_reason_code: string
  physical_call_count: number
  external_call_count: number
  external_cost_usd: number
  execution_mode: string
  provider_role: string
  created_at?: string | null
}

export interface AdminGovernanceMultiAgentTask {
  id: number
  contract_version: string
  generation_task_id: number
  state: string
  current_round: number
  max_rounds: number
  budget_used: number
  budget_limit: number
  data_scope: string
  execution_mode: string
  provider_role: string
  created_at?: string | null
  updated_at?: string | null
  finalized_at?: string | null
}

export interface AdminGovernanceReviewLog {
  id: number
  review_card_id: number
  user_id: number
  course_id: number
  knowledge_point_id: number
  data_scope: string
  execution_mode: string
  provider_role: string
  stable_event_key: string
  reviewed_at?: string | null
  rating?: string | null
  is_correct?: boolean | null
  hint_used: boolean
  attempt_count: number
  qualification_status: string
  created_at?: string | null
}

export interface AdminGovernanceLearnerProfile {
  id: number
  user_id: number
  education_level?: string | null
  major?: string | null
  current_level?: string | null
  target_level?: string | null
  profile_source: string
  last_diagnosis_at?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface AdminGovernanceMasterySnapshot {
  id: number
  projection_run_id: number
  user_id: number
  course_id: number
  knowledge_point_id: number
  data_scope: string
  status: string
  evidence_level: string
  eligible_observation_count: number
  distinct_question_count: number
  distinct_submission_count: number
  weighted_accuracy?: number | null
  latest_evidence_at?: string | null
  explanation: string
  created_at?: string | null
}

export interface AdminGovernanceTestItem {
  id: number
  course_id: number
  question_type: string
  question: string
  options?: unknown
  knowledge_tags?: string[] | null
  difficulty?: string | null
  score?: number | null
  created_at?: string | null
}

// ---- Stage 12B 受控运营 ----

export interface AdminContentRelease {
  id: number
  release_key: string
  contract_version: string
  knowledge_base_id: string
  knowledge_base_version: string
  release_revision: number
  index_version_id?: number | null
  data_scope: string
  status: 'published' | 'revoked'
  is_active: boolean
  pointer_revision: number
  published_by?: number | null
  published_at?: string | null
  revoked_by?: number | null
  revoked_at?: string | null
  revoke_reason_code?: string | null
  execution_mode: string
  provider_role: string
  formal_gate_refs?: unknown
  note?: string | null
}

export interface AdminEvalRun {
  id: number
  run_id: string
  dataset_version_id?: number | null
  split: string
  dimension: string
  execution_mode: string
  provider_role: string
  participant_authenticity: string
  data_scope: string
  case_total: number
  case_passed: number
  case_failed: number
  case_timeout: number
  case_fallback: number
  case_aborted: number
  case_skipped: number
  denominator: number
  metrics_json?: unknown
  report_path: string
  trace_id?: string | null
  status: string
  run_at?: string | null
}

export interface AdminIngestResult {
  document_id: number
  document_version_id: number
  chunk_count: number
  created_document: boolean
  created_version: boolean
  affected_index_version_ids: number[]
  knowledge_base_id: string
  data_scope: string
  execution_mode: string
  provider_role: string
}

export interface AdminIndexBuildResult {
  index_version_id: number
  index_key: string
  knowledge_base_id: string
  data_scope: string
  status: string
  execution_mode: string
  provider_role: string
  reused: boolean
}

export interface AdminIndexTransitionResult {
  index_version_id: number
  knowledge_base_id: string
  data_scope: string
  status: string
  action: string
  pointer_revision?: number | null
}

export interface AdminReleaseResult {
  id: number
  release_key: string
  knowledge_base_id: string
  knowledge_base_version: string
  release_revision: number
  index_version_id?: number | null
  data_scope: string
  status: string
  is_active: boolean
  pointer_revision: number
  published_at?: string | null
  revoked_at?: string | null
  revoke_reason_code?: string | null
  execution_mode: string
  provider_role: string
}

export interface AdminReleasePointerStatus {
  knowledge_base_id: string
  data_scope: 'test' | 'demo'
  active_release_id?: number | null
  pointer_revision: number
}

// ---- Stage 14C Course -> KnowledgeBase/index binding ----

export type AdminCourseKnowledgeBindingScope = 'test' | 'demo'

/** Persisted, server-derived course/scope retrieval authority. */
export interface AdminCourseKnowledgeBinding {
  id: number
  course_id: number
  data_scope: AdminCourseKnowledgeBindingScope
  knowledge_base_id: string
  knowledge_base_version: string
  index_version_id: number
  binding_version: number
  status: string
  bound_by_user_id?: number | null
  bound_at?: string | null
  retired_at?: string | null
}

/** Read receipt whose revision is the required CAS token for one binding write. */
export interface AdminCourseKnowledgeBindingStatus {
  course_id: number
  data_scope: AdminCourseKnowledgeBindingScope
  binding_revision: number
  active_binding: AdminCourseKnowledgeBinding | null
  /**
   * A live server-side verification of the active release/index/lineage.
   * `active_binding` remains an audit ledger even when this is false.
   */
  authority_valid: boolean
}

/** The complete strict JSON contract accepted by POST /course-bindings. */
export interface AdminCourseKnowledgeBindingWriteRequest {
  course_id: number
  knowledge_base_id: string
  knowledge_base_version: string
  index_version_id: number
  data_scope: AdminCourseKnowledgeBindingScope
  expected_revision: number
}

export interface AdminCourseKnowledgeBindingResult extends AdminCourseKnowledgeBinding {
  action: 'created' | 'replaced' | string
  authority: {
    index: {
      id: number
      index_key: string
      knowledge_base_id: string
      data_scope: AdminCourseKnowledgeBindingScope
      status: string
      signature_complete: boolean
    }
    content_release: {
      id: number
      release_revision: number
      knowledge_base_id: string
      knowledge_base_version: string
      data_scope: AdminCourseKnowledgeBindingScope
      index_version_id: number
      is_active: true
    }
  }
}
