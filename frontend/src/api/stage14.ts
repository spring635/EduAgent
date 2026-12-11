/**
 * Stage 14 learner tooling contract.
 *
 * This client deliberately mirrors the server's explicit course/scope
 * contracts.  It never manufactures provider truth, PBL scores, mastery or
 * STORM citations; those values are rendered only from server responses.
 */

import { api, apiClient } from './request'

export type Stage14DataScope = 'demo' | 'formal' | 'test'
export type CourseExportKind = 'pptx' | 'offline'

export interface ExportArtifactResult {
  artifact_uuid: string
  artifact_kind: 'pptx' | 'offline_html' | string
  course_id: number
  content_revision_hash: string | null
  provider: string
  status: string
  download_url: string
  meta: Record<string, unknown>
}

export interface PblCriterion {
  name: string
  weight: number
}

export interface PblMicrotask {
  key: string
  title: string
  expected_keys: string[]
  max_score: number
  criteria: PblCriterion[]
}

export interface PblMilestone {
  milestone: string
  title: string
  microtasks: PblMicrotask[]
}

/** Public, course-authorized template projection; no mapping or truth ledger. */
export interface PblTemplate {
  template_id: number
  template_uuid: string
  title: string
  ruleset_version: string
  data_scope: Stage14DataScope
  tool_whitelist: string[]
  milestone_schema: PblMilestone[]
}

export interface PblTemplateList {
  course_id: number
  items: PblTemplate[]
}

export interface PblSessionStartResult {
  session_uuid: string
  status: 'not_started' | 'in_progress' | 'completed' | 'abandoned' | string
  milestone_index: number
}

export interface PblSubmissionSummary {
  microtask_key: string
  submitted_at: string
  score: number | null
  max_score: number | null
  passed: boolean | null
  checksum: string
}

export interface PblSessionDetail extends PblSessionStartResult {
  submissions: PblSubmissionSummary[]
}

export type PblPayloadValue = string | boolean | number | string[]
export type PblSubmissionPayload = Record<string, PblPayloadValue>

export interface PblSubmissionResult {
  submission_id: number
  score: number
  max_score: number
  passed: boolean
  criteria: Record<string, unknown>
  evaluator: 'rule' | 'mock' | string
}

export interface StormChunkRef {
  canonical_chunk_id: number
  chunk_id: string
  document_version_id: number
  content_sha256: string
}

export interface StormSection {
  heading: string
  viewpoint: string
  key_points: string[]
  chunk_refs: StormChunkRef[]
  knowledge_insufficient: boolean
}

/** Server-produced STORM research note; citations are never client-created. */
export interface StormResearchNote {
  contract_version: string
  topic: string
  data_scope: Stage14DataScope
  execution_mode: string
  knowledge_base_id: string | null
  knowledge_base_version: string | null
  knowledge_binding_status: string
  knowledge_insufficient: boolean
  provider_role: string
  provider_calls: number
  estimated_cost_micros: number
  attempts: number
  fallback_used: boolean
  fallback_reason: string | null
  sections: StormSection[]
}

export interface StormNoteResult {
  note: StormResearchNote
  artifact_uuid: string
  execution_mode: string
}

export interface Stage14ArtifactDownload {
  blob: Blob
  filename?: string
}

export interface TtsConsentResult {
  consent_granted: boolean
  consent_version: string
}

/** One server-authorized audio artifact for exactly one Scene speech Action. */
export interface SceneSpeechAudioResult {
  artifact_uuid: string
  action_id: string
  download_url: string
  duration_seconds: number
  text_hash: string
  provider: 'local_tts' | 'mock' | string
}

const ARTIFACT_DOWNLOAD_PATTERN = /^\/api\/v1\/courses\/exports\/[a-f0-9]{32}$/

function assertCourseId(courseId: number): void {
  if (!Number.isInteger(courseId) || courseId <= 0) {
    throw new Error('课程参数无效')
  }
}

function assertTemplateId(templateId: number): void {
  if (!Number.isInteger(templateId) || templateId <= 0) {
    throw new Error('PBL 模板参数无效')
  }
}

function assertSessionUuid(sessionUuid: string): void {
  if (!sessionUuid.trim()) {
    throw new Error('PBL 会话参数无效')
  }
}

function assertSceneId(sceneId: string): void {
  if (!sceneId.trim()) {
    throw new Error('Scene 参数无效')
  }
}

function assertDataScope(scope: Stage14DataScope): void {
  if (scope !== 'demo' && scope !== 'formal' && scope !== 'test') {
    throw new Error('数据范围无效')
  }
}

/**
 * Accept only the relative URL shape issued by the export API.  The browser
 * navigation path cannot attach a Bearer token, so callers use the normalized
 * local path with apiClient instead of opening an arbitrary response URL.
 */
export function normalizeArtifactDownloadUrl(downloadUrl: string): string {
  if (!ARTIFACT_DOWNLOAD_PATTERN.test(downloadUrl)) {
    throw new Error('未接受的导出下载地址')
  }
  return downloadUrl.slice('/api/v1'.length)
}

function contentDispositionFilename(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined
  const match = /filename="?([^";]+)"?/i.exec(value)
  return match?.[1]?.trim() || undefined
}

export function requestCourseExport(
  courseId: number,
  kind: CourseExportKind,
  scope: Stage14DataScope,
): Promise<ExportArtifactResult> {
  assertCourseId(courseId)
  return api.post<ExportArtifactResult>(
    `/courses/${courseId}/exports/${kind}`,
    undefined,
    { params: { scope } },
  )
}

export async function downloadStage14Artifact(
  downloadUrl: string,
): Promise<Stage14ArtifactDownload> {
  const response = await apiClient.get<Blob>(normalizeArtifactDownloadUrl(downloadUrl), {
    responseType: 'blob',
  })
  return {
    blob: response.data,
    filename: contentDispositionFilename(response.headers?.['content-disposition']),
  }
}

export function getPblTemplates(courseId: number): Promise<PblTemplateList> {
  assertCourseId(courseId)
  return api.get<PblTemplateList>(`/pbl/templates/${courseId}`)
}

export function seedPblTemplate(courseId: number): Promise<{
  template_id: number
  template_uuid: string
  title: string
  tool_whitelist: string[]
  template: PblTemplate
}> {
  assertCourseId(courseId)
  return api.post(`/pbl/templates/${courseId}/seed`)
}

export function startPblSession(templateId: number): Promise<PblSessionStartResult> {
  assertTemplateId(templateId)
  return api.post<PblSessionStartResult>('/pbl/sessions', { template_id: templateId })
}

export function getPblSession(sessionUuid: string): Promise<PblSessionDetail> {
  assertSessionUuid(sessionUuid)
  return api.get<PblSessionDetail>(`/pbl/sessions/${encodeURIComponent(sessionUuid)}`)
}

export function submitPblSubmission(
  sessionUuid: string,
  microtaskKey: string,
  payload: PblSubmissionPayload,
): Promise<PblSubmissionResult> {
  assertSessionUuid(sessionUuid)
  if (!microtaskKey.trim()) throw new Error('PBL 微任务参数无效')
  return api.post<PblSubmissionResult>(
    `/pbl/sessions/${encodeURIComponent(sessionUuid)}/submissions`,
    { microtask_key: microtaskKey, payload },
  )
}

export function createStormNote(payload: {
  course_id: number
  topic: string
  data_scope: Stage14DataScope
}): Promise<StormNoteResult> {
  assertCourseId(payload.course_id)
  if (!payload.topic.trim()) throw new Error('研究主题不能为空')
  return api.post<StormNoteResult>('/storm/notes', payload)
}

/**
 * Append a user-owned consent event.  Callers must invoke this only from an
 * explicit consent/revocation control; the client never performs it on mount.
 */
export function recordTtsConsent(granted: boolean): Promise<TtsConsentResult> {
  return api.post<TtsConsentResult>('/tts/consent', { granted })
}

/** Generate audio for the current server materialized Scene only, on click. */
export function generateSceneSpeechAudio(
  courseId: number,
  sceneId: string,
  scope: Stage14DataScope,
): Promise<SceneSpeechAudioResult[]> {
  assertCourseId(courseId)
  assertSceneId(sceneId)
  assertDataScope(scope)
  return api.post<SceneSpeechAudioResult[]>(
    `/courses/${courseId}/scenes/${encodeURIComponent(sceneId)}/speech-audio`,
    undefined,
    { params: { scope } },
  )
}
