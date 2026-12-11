import { api, type ApiRequestOptions } from '@/api/request'
import type {
  AdminAgent,
  AdminAgentRun,
  AdminAuditEvent,
  AdminAvailability,
  AdminCourse,
  AdminCourseDetail,
  AdminDashboard,
  AdminGenerationTask,
  AdminGenerationTaskDetail,
  AdminKnowledgeBase,
  AdminKnowledgeBaseDetail,
  AdminListParams,
  AdminOperations,
  AdminPage,
  AdminResource,
  AdminRole,
  AdminSystemStatus,
  AdminUser,
  AdminUserDetail,
  AdminGovernanceOverview,
  AdminGovernanceDocument,
  AdminGovernanceDocumentDetail,
  AdminGovernanceChunk,
  AdminGovernanceIndexVersion,
  AdminGovernanceRetrievalRun,
  AdminGovernanceMultiAgentTask,
  AdminGovernanceReviewLog,
  AdminGovernanceLearnerProfile,
  AdminGovernanceMasterySnapshot,
  AdminGovernanceTestItem,
  AdminCancelResult,
  AdminUserPatch,
  AdminContentRelease,
  AdminEvalRun,
  AdminIngestResult,
  AdminIndexBuildResult,
  AdminIndexTransitionResult,
  AdminReleasePointerStatus,
  AdminReleaseResult,
  AdminCourseKnowledgeBindingResult,
  AdminCourseKnowledgeBindingScope,
  AdminCourseKnowledgeBindingStatus,
  AdminCourseKnowledgeBindingWriteRequest,
} from './types'

export type AdminApiOptions = ApiRequestOptions

export interface AdminTaskListParams extends AdminListParams {
  status?: string
  stage?: string
  source?: string
  user_id?: number
  course_id?: number
  provider?: string
  has_repair?: boolean
  has_fallback?: boolean
  quality_gate?: string
  created_from?: string
  created_to?: string
}

export interface AdminAuditListParams extends AdminListParams {
  event_source: AdminAuditEvent['event_source']
  result?: string
}

export interface AdminOperationParams {
  days?: number
}

type SafeRecord = Record<string, unknown>

function isRecord(value: unknown): value is SafeRecord {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}

function normalizeAvailability<T>(value: unknown): AdminAvailability<T> {
  if (isRecord(value) && typeof value.availability === 'string') {
    return value as unknown as AdminAvailability<T>
  }
  return { availability: 'available', data: value as T }
}

function normalizePage<T>(value: AdminPage<T>): AdminPage<T> {
  return {
    items: Array.isArray(value.items) ? value.items : [],
    page: Number(value.page) || 1,
    page_size: Number(value.page_size) || 20,
    total: Number(value.total) || 0,
  }
}

function withTaskAliases(value: unknown): AdminGenerationTask {
  const item = isRecord(value) ? value : {}
  const user = isRecord(item.user) ? item.user : {}
  const course = isRecord(item.course) ? item.course : {}
  const usage = isRecord(item.usage) ? item.usage : {}
  return {
    ...item,
    task_id: Number(item.task_id ?? item.id),
    user_id: Number(item.user_id ?? user.id) || null,
    user_name: typeof item.user_name === 'string' ? item.user_name : typeof user.username === 'string' ? user.username : null,
    course_id: Number(item.course_id ?? course.id) || null,
    course_title: typeof item.course_title === 'string' ? item.course_title : typeof course.title === 'string' ? course.title : null,
    status: String(item.status ?? 'unknown'),
    current_stage: typeof item.current_stage === 'string' ? item.current_stage : null,
    content_source: typeof item.content_source === 'string' ? item.content_source : typeof item.generation_source === 'string' ? item.generation_source : null,
    usage_status: typeof item.usage_status === 'string' ? item.usage_status : typeof usage.status === 'string' ? usage.status : null,
    token_count: typeof item.token_count === 'number' ? item.token_count : typeof usage.token_count === 'number' ? usage.token_count : null,
    cost_cny: typeof item.cost_cny === 'number' ? item.cost_cny : typeof usage.cost_cny === 'number' ? usage.cost_cny : null,
  } as AdminGenerationTask
}

function withTaskDetailAliases(value: unknown): AdminGenerationTaskDetail {
  const item = isRecord(value) ? value : {}
  const task = withTaskAliases(item) as AdminGenerationTaskDetail
  const receipt = item.task7_receipt ?? item.task7_grounding_receipt
  return {
    ...task,
    evidence: (item.evidence ?? null) as AdminGenerationTaskDetail['evidence'],
    task7_receipt: receipt === undefined
      ? { availability: 'unavailable', data: null, reason_code: 'task7_formal_gate_blocked' }
      : normalizeAvailability(receipt),
  }
}

function withIdAlias<T extends string>(value: unknown, field: T): SafeRecord {
  const item = isRecord(value) ? value : {}
  const current = item[field]
  return { ...item, [field]: current ?? item.id }
}

export function getAdminDashboard(options?: AdminApiOptions) {
  return api.get<AdminDashboard>('/admin/dashboard', undefined, options).then((data) => {
    const raw = data as unknown as SafeRecord
    return { ...raw, formal_gate: raw.formal_gate ?? raw.formal_gate_snapshot ?? null } as AdminDashboard
  })
}

export function getAdminOperations(params?: AdminOperationParams, options?: AdminApiOptions) {
  return api.get<AdminOperations>('/admin/operations', params, options).then((data) => {
    const raw = data as unknown as SafeRecord
    return { ...raw, series: raw.series ?? raw.metric_series ?? [] } as AdminOperations
  })
}

export function getAdminGenerationTasks(params?: AdminTaskListParams, options?: AdminApiOptions) {
  const { keyword, ...rest } = params || {}
  return api.get<AdminPage<AdminGenerationTask>>(
    '/admin/generation-tasks',
    { ...rest, search: keyword || undefined },
    options,
  )
    .then((data) => ({ ...normalizePage(data), items: data.items.map(withTaskAliases) }))
}

export function getAdminGenerationTask(taskId: string | number, options?: AdminApiOptions) {
  return api.get<AdminGenerationTaskDetail>(`/admin/generation-tasks/${taskId}`, undefined, options).then(withTaskDetailAliases)
}

export function getAdminAgents(options?: AdminApiOptions) {
  return api.get<AdminAvailability<AdminAgent[]>>('/admin/agents', undefined, options)
    .then((data) => normalizeAvailability<AdminAgent[]>(data))
}

export function getAdminAgentRuns(params?: AdminListParams, options?: AdminApiOptions) {
  return api.get<AdminPage<AdminAgentRun>>('/admin/agent-runs', params, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'run_id') as unknown as AdminAgentRun) }))
}

export function getAdminAgentRun(runId: string | number, options?: AdminApiOptions) {
  return api.get<AdminAgentRun>(`/admin/agent-runs/${runId}`, undefined, options)
    .then((item) => withIdAlias(item, 'run_id') as unknown as AdminAgentRun)
}

export function getAdminAuditLogs(params: AdminAuditListParams, options?: AdminApiOptions) {
  return api.get<AdminAvailability<AdminPage<AdminAuditEvent>>>('/admin/audit-logs', params, options)
    .then((result) => {
      const normalized = normalizeAvailability<AdminPage<AdminAuditEvent>>(result)
      if (!normalized.data) return normalized
      return {
        ...normalized,
        data: { ...normalizePage(normalized.data), items: normalized.data.items.map((item) => withIdAlias(item, 'event_id') as unknown as AdminAuditEvent) },
      }
    })
}

export function getAdminAuditLog(eventId: string, options?: AdminApiOptions) {
  return api.get<AdminAvailability<AdminAuditEvent>>(
    `/admin/audit-logs/${encodeURIComponent(eventId)}`,
    undefined,
    options,
  ).then((result) => {
    const normalized = normalizeAvailability<AdminAuditEvent>(result)
    return { ...normalized, data: normalized.data ? withIdAlias(normalized.data, 'event_id') as unknown as AdminAuditEvent : null }
  })
}

export function getAdminCourses(params?: AdminListParams, options?: AdminApiOptions) {
  const { keyword, ...rest } = params || {}
  return api.get<AdminPage<AdminCourse>>('/admin/courses', { ...rest, search: keyword || undefined }, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'course_id') as unknown as AdminCourse) }))
}

export function getAdminCourse(courseId: string | number, options?: AdminApiOptions) {
  return api.get<AdminCourseDetail>(`/admin/courses/${courseId}`, undefined, options)
    .then((item) => withIdAlias(item, 'course_id') as unknown as AdminCourseDetail)
}

export function getAdminResources(params?: AdminListParams, options?: AdminApiOptions) {
  const { keyword, ...rest } = params || {}
  return api.get<AdminPage<AdminResource>>('/admin/resources', { ...rest, search: keyword || undefined }, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'resource_id') as unknown as AdminResource) }))
}

export function getAdminKnowledgeBases(params?: AdminListParams, options?: AdminApiOptions) {
  return api.get<AdminPage<AdminKnowledgeBase>>('/admin/knowledge-bases', params, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'knowledge_base_id') as unknown as AdminKnowledgeBase) }))
}

export function getAdminKnowledgeBase(knowledgeBaseId: string, options?: AdminApiOptions) {
  return api.get<AdminKnowledgeBaseDetail>(
    `/admin/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}`,
    undefined,
    options,
  ).then((item) => withIdAlias(item, 'knowledge_base_id') as unknown as AdminKnowledgeBaseDetail)
}

export function getAdminUsers(params?: AdminListParams, options?: AdminApiOptions) {
  const { keyword, ...rest } = params || {}
  return api.get<AdminPage<AdminUser>>('/admin/users', { ...rest, search: keyword || undefined }, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'user_id') as unknown as AdminUser) }))
}

export function getAdminUser(userId: string | number, options?: AdminApiOptions) {
  return api.get<AdminUserDetail>(`/admin/users/${userId}`, undefined, options)
    .then((item) => withIdAlias(item, 'user_id') as unknown as AdminUserDetail)
}

export function getAdminRoles(options?: AdminApiOptions) {
  return api.get<AdminAvailability<AdminRole[]>>('/admin/roles', undefined, options)
    .then((data) => normalizeAvailability<AdminRole[]>(data))
}

export function getAdminSystemStatus(options?: AdminApiOptions) {
  return api.get<AdminSystemStatus>('/admin/system-status', undefined, options)
}

// ---- Stage 12A 只读治理 ----

export function getAdminGovernanceOverview(options?: AdminApiOptions) {
  return api.get<AdminGovernanceOverview>('/admin/governance/overview', undefined, options)
}

export function getAdminGovernanceDocuments(params?: AdminListParams & { data_scope?: string; status?: string; knowledge_base_id?: string; search?: string }, options?: AdminApiOptions) {
  return api.get<AdminPage<AdminGovernanceDocument>>('/admin/governance/documents', params, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'id') as unknown as AdminGovernanceDocument) }))
}

export function getAdminGovernanceDocument(documentId: string | number, options?: AdminApiOptions) {
  return api.get<AdminGovernanceDocumentDetail>(`/admin/governance/documents/${documentId}`, undefined, options)
    .then((item) => withIdAlias(item, 'id') as unknown as AdminGovernanceDocumentDetail)
}

export function getAdminGovernanceChunks(params?: AdminListParams & { data_scope?: string; knowledge_base_id?: string; document_version_id?: number; verification_status?: string }, options?: AdminApiOptions) {
  return api.get<AdminPage<AdminGovernanceChunk>>('/admin/governance/chunks', params, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'id') as unknown as AdminGovernanceChunk) }))
}

export function getAdminGovernanceIndexVersions(params?: AdminListParams & { data_scope?: string; status?: string; index_key?: string; execution_mode?: string }, options?: AdminApiOptions) {
  return api.get<AdminPage<AdminGovernanceIndexVersion>>('/admin/governance/index-versions', params, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'id') as unknown as AdminGovernanceIndexVersion) }))
}

export function getAdminGovernanceRetrievalRuns(params?: AdminListParams & { data_scope?: string; purpose?: string; status?: string; fallback_used?: boolean; execution_mode?: string }, options?: AdminApiOptions) {
  return api.get<AdminPage<AdminGovernanceRetrievalRun>>('/admin/governance/retrieval-runs', params, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'id') as unknown as AdminGovernanceRetrievalRun) }))
}

export function getAdminGovernanceMultiAgentTasks(params?: AdminListParams & { state?: string; data_scope?: string; execution_mode?: string; generation_task_id?: number }, options?: AdminApiOptions) {
  return api.get<AdminPage<AdminGovernanceMultiAgentTask>>('/admin/governance/multi-agent-tasks', params, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'id') as unknown as AdminGovernanceMultiAgentTask) }))
}

export function getAdminGovernanceReviewLogs(params?: AdminListParams & { user_id?: number; course_id?: number; data_scope?: string; execution_mode?: string; qualification_status?: string }, options?: AdminApiOptions) {
  return api.get<AdminPage<AdminGovernanceReviewLog>>('/admin/governance/review-logs', params, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'id') as unknown as AdminGovernanceReviewLog) }))
}

export function getAdminGovernanceLearnerProfiles(params?: AdminListParams & { user_id?: number; profile_source?: string }, options?: AdminApiOptions) {
  return api.get<AdminPage<AdminGovernanceLearnerProfile>>('/admin/governance/learner-profiles', params, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'id') as unknown as AdminGovernanceLearnerProfile) }))
}

export function getAdminGovernanceMasterySnapshots(params?: AdminListParams & { user_id?: number; course_id?: number; data_scope?: string; evidence_level?: string }, options?: AdminApiOptions) {
  return api.get<AdminPage<AdminGovernanceMasterySnapshot>>('/admin/governance/mastery-snapshots', params, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'id') as unknown as AdminGovernanceMasterySnapshot) }))
}

// ---- Stage 12B 受控运营（写操作） ----

export function cancelAdminGenerationTask(taskId: string | number, options?: AdminApiOptions) {
  return api.post<AdminCancelResult>(`/admin/generation-tasks/${taskId}/cancel`, undefined, options)
}

export function updateAdminUser(
  userId: string | number,
  payload: AdminUserPatch,
  options?: AdminApiOptions,
) {
  return api.patch<AdminUserDetail>(`/admin/users/${userId}`, payload, options)
    .then((item) => withIdAlias(item, 'user_id') as unknown as AdminUserDetail)
}

export function ingestAdminKnowledge(
  knowledgeBaseId: string,
  file: File,
  extra: { knowledge_base_version?: string; data_scope?: 'test' | 'demo' },
  options?: AdminApiOptions,
) {
  const form = new FormData()
  form.append('knowledge_base_id', knowledgeBaseId)
  form.append('knowledge_base_version', extra.knowledge_base_version ?? 'manual-upload')
  form.append('data_scope', extra.data_scope ?? 'test')
  form.append('file', file)
  return api.post<AdminIngestResult>('/admin/knowledge/ingest', form, options)
}

export function buildAdminKnowledgeIndex(
  knowledgeBaseId: string,
  extra: { data_scope?: 'test' | 'demo'; index_key?: string },
  options?: AdminApiOptions,
) {
  const form = new FormData()
  form.append('knowledge_base_id', knowledgeBaseId)
  form.append('data_scope', extra.data_scope ?? 'test')
  form.append('index_key', extra.index_key ?? 'default')
  return api.post<AdminIndexBuildResult>('/admin/knowledge/index/build', form, options)
}

export function validateAdminKnowledgeIndex(indexId: string | number, options?: AdminApiOptions) {
  return api.post<AdminIndexTransitionResult>(`/admin/knowledge/index/${indexId}/validate`, undefined, options)
}

export function activateAdminKnowledgeIndex(
  indexId: string | number,
  knowledgeBaseId: string,
  extra: { data_scope?: 'test' | 'demo'; expected_revision: number; index_key?: string },
  options?: AdminApiOptions,
) {
  const form = new FormData()
  form.append('knowledge_base_id', knowledgeBaseId)
  form.append('data_scope', extra.data_scope ?? 'test')
  form.append('index_key', extra.index_key ?? 'default')
  form.append('expected_revision', String(extra.expected_revision))
  return api.post<AdminIndexTransitionResult>(`/admin/knowledge/index/${indexId}/activate`, form, options)
}

export function rollbackAdminKnowledgeIndex(
  indexId: string | number,
  knowledgeBaseId: string,
  extra: { data_scope?: 'test' | 'demo'; expected_revision: number; index_key?: string },
  options?: AdminApiOptions,
) {
  const form = new FormData()
  form.append('knowledge_base_id', knowledgeBaseId)
  form.append('data_scope', extra.data_scope ?? 'test')
  form.append('index_key', extra.index_key ?? 'default')
  form.append('expected_revision', String(extra.expected_revision))
  return api.post<AdminIndexTransitionResult>(`/admin/knowledge/index/${indexId}/rollback`, form, options)
}

export function publishAdminKnowledgeRelease(
  knowledgeBaseId: string,
  extra: {
    data_scope?: 'test' | 'demo'
    index_version_id: number
    knowledge_base_version: string
    expected_revision: number
    note?: string
  },
  options?: AdminApiOptions,
) {
  const form = new FormData()
  form.append('knowledge_base_id', knowledgeBaseId)
  form.append('data_scope', extra.data_scope ?? 'test')
  form.append('knowledge_base_version', extra.knowledge_base_version)
  form.append('index_version_id', String(extra.index_version_id))
  form.append('expected_revision', String(extra.expected_revision))
  if (extra.note) form.append('note', extra.note)
  return api.post<AdminReleaseResult>('/admin/knowledge/release', form, options)
}

export function getAdminKnowledgeReleasePointerStatus(
  knowledgeBaseId: string,
  dataScope: 'test' | 'demo',
  options?: AdminApiOptions,
) {
  return api.get<AdminReleasePointerStatus>('/admin/knowledge/release/status', {
    knowledge_base_id: knowledgeBaseId,
    data_scope: dataScope,
  }, options)
}

export function revokeAdminKnowledgeRelease(
  releaseId: string | number,
  expectedRevision: number,
  reasonCode = 'admin_revoke',
  options?: AdminApiOptions,
) {
  const form = new FormData()
  form.append('reason_code', reasonCode)
  form.append('expected_revision', String(expectedRevision))
  return api.post<AdminReleaseResult>(`/admin/knowledge/release/${releaseId}/revoke`, form, options)
}

/** Read the authoritative CAS revision and active Course -> KB/index binding. */
export function getAdminCourseKnowledgeBindingStatus(
  courseId: number,
  dataScope: AdminCourseKnowledgeBindingScope,
  options?: AdminApiOptions,
) {
  return api.get<AdminCourseKnowledgeBindingStatus>(
    `/admin/knowledge/course-bindings/${courseId}/status`,
    { data_scope: dataScope },
    options,
  )
}

/**
 * Append a server-validated Course -> KB/index binding revision.
 * `expected_revision` is always obtained from getAdminCourseKnowledgeBindingStatus.
 */
export function bindAdminCourseKnowledge(
  payload: AdminCourseKnowledgeBindingWriteRequest,
  options?: AdminApiOptions,
) {
  return api.post<AdminCourseKnowledgeBindingResult>(
    '/admin/knowledge/course-bindings',
    payload,
    options,
  )
}

export function importAdminEvalRun(report: Record<string, unknown>, options?: AdminApiOptions) {
  return api.post<{ run_id: string; dimension: string; split: string; status: string }>('/admin/knowledge/eval/import', report, options)
}

export function getAdminGovernanceTestItems(params?: AdminListParams & { course_id?: number; question_type?: string; difficulty?: string }, options?: AdminApiOptions) {
  return api.get<AdminPage<AdminGovernanceTestItem>>('/admin/governance/test-items', params, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'id') as unknown as AdminGovernanceTestItem) }))
}

export function getAdminGovernanceEvalRuns(params?: AdminListParams & { dimension?: string; split?: string; data_scope?: string; execution_mode?: string }, options?: AdminApiOptions) {
  return api.get<AdminPage<AdminEvalRun>>('/admin/governance/eval-runs', params, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'id') as unknown as AdminEvalRun) }))
}

export function getAdminGovernanceReleases(params?: AdminListParams & { knowledge_base_id?: string; data_scope?: string; status?: string }, options?: AdminApiOptions) {
  return api.get<AdminPage<AdminContentRelease>>('/admin/governance/releases', params, options)
    .then((data) => ({ ...normalizePage(data), items: data.items.map((item) => withIdAlias(item, 'id') as unknown as AdminContentRelease) }))
}

export const adminApi = {
  getAdminDashboard,
  getAdminOperations,
  getAdminGenerationTasks,
  getAdminGenerationTask,
  getAdminAgents,
  getAdminAgentRuns,
  getAdminAgentRun,
  getAdminAuditLogs,
  getAdminAuditLog,
  getAdminCourses,
  getAdminCourse,
  getAdminResources,
  getAdminKnowledgeBases,
  getAdminKnowledgeBase,
  getAdminUsers,
  getAdminUser,
  getAdminRoles,
  getAdminSystemStatus,
}
