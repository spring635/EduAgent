/**
 * Stage 10 Scene/Action/Player Progress 前端消费合同（与 backend/app/schemas/scene.py + scene_action_bodies.py 同源）。
 *
 * API：
 * - GET /courses/{course_id}/scenes?scope=...（列表）
 * - GET /courses/{course_id}/scenes/{scene_id}?scope=...（详情，含 Actions）
 * - PUT /courses/{course_id}/scenes/{scene_id}/progress?scope=...（保存进度，幂等 + generation）
 * - GET /courses/{course_id}/scenes/{scene_id}/progress?scope=...（恢复进度）
 *
 * 与 typedBlock.ts 同源约束：
 * - 运行时解码器 assertOnlyKeys 等价 extra="forbid"：响应不得携带未审核字段；
 * - ACTION_TYPES 为冻结白名单集合 + isActionType guard；未知类型 Action 不执行；
 * - 知识性 Action 必须携带 canonical_source_anchor 或 knowledge_insufficient=true；
 * - scene_revision_hash 不匹配 → 不续播（resume_available=false），前端降级静态阅读。
 */

import { api } from './request'
import type { DataScope, ExecutionMode, FormalGateRef, ProviderRole } from './typedBlock'

export const SCENE_CONTRACT_VERSION = 'scene.v1'
export const ACTION_CONTRACT_VERSION = 'action.v1'
export const PLAYER_PROGRESS_CONTRACT_VERSION = 'player.progress.v1'

export type SceneType = 'lecture' | 'quiz' | 'interactive' | 'pbl_lite'
export type AuditStatus = 'pending' | 'passed' | 'warning' | 'rejected'
export type ProgressStatus = 'NOT_STARTED' | 'PLAYING' | 'PAUSED' | 'COMPLETED' | 'ERROR' | 'TERMINAL'

export const ACTION_TYPES = [
  'speech', 'highlight', 'step', 'ask', 'check', 'branch', 'whiteboard', 'widget',
] as const
export type ActionType = (typeof ACTION_TYPES)[number]

/** Action 白名单 guard：未知类型返回 false（调用方拒绝执行，不做可选降级）。 */
export function isActionType(value: unknown): value is ActionType {
  return typeof value === 'string' && (ACTION_TYPES as readonly string[]).includes(value)
}

export type WidgetType = 'concept_demo' | 'retrieval_flow_sort' | 'citation_check'

// ---------------------------------------------------------------------------
// 子模型
// ---------------------------------------------------------------------------

export interface CanonicalSourceAnchor {
  document_version_id: number
  canonical_chunk_id: number
  index_version_id?: number | null
}

export interface SceneBlockRef {
  block_id: string
  revision_hash: string
  role: 'primary' | 'support'
}

export interface SceneActionRef {
  action_id: string
  position: number
  content_hash: string
}

// ---------------------------------------------------------------------------
// Action payload（判别联合，action_type 判别字段）
// ---------------------------------------------------------------------------

export interface SpeechPayload { action_type: 'speech'; text?: string | null }
export interface HighlightPayload { action_type: 'highlight'; highlight_key: string }
export interface StepPayload { action_type: 'step'; step_no: number; total_steps: number }
export interface AskPayload { action_type: 'ask'; question: string; options?: string[] }
export interface CheckPayload { action_type: 'check'; check_target: string }
export interface BranchOption { label: string; target_kind: 'scene' | 'block'; target_id: string }
export interface BranchPayload { action_type: 'branch'; branches: BranchOption[] }
export interface WhiteboardShape {
  kind: 'rect' | 'circle' | 'text' | 'arrow'
  label?: string | null
  x: number
  y: number
  width?: number | null
  height?: number | null
}
export interface WhiteboardPayload { action_type: 'whiteboard'; shapes: WhiteboardShape[] }
export interface WidgetPayload { action_type: 'widget'; widget_type: WidgetType; widget_payload?: Record<string, unknown> }

export type ActionPayload =
  | SpeechPayload
  | HighlightPayload
  | StepPayload
  | AskPayload
  | CheckPayload
  | BranchPayload
  | WhiteboardPayload
  | WidgetPayload

export interface TypedSceneAction {
  schema_version: typeof ACTION_CONTRACT_VERSION
  action_id: string
  action_type: ActionType
  scene_id: string
  scene_revision_hash: string
  position: number
  payload: ActionPayload
  bind_block_id?: string | null
  canonical_source_anchor?: CanonicalSourceAnchor | null
  knowledge_insufficient: boolean
  execution_mode: ExecutionMode
  provider_role: ProviderRole
  data_scope: DataScope
  content_hash?: string | null
  operator?: string | null
  created_at?: string | null
}

// ---------------------------------------------------------------------------
// Scene
// ---------------------------------------------------------------------------

export interface TypedScene {
  schema_version: typeof SCENE_CONTRACT_VERSION
  scene_id: string
  course_id: number
  position: number
  title: string
  scene_type: SceneType
  chapter_key?: string | null
  learning_objectives?: string[]
  knowledge_point_key?: string | null
  blocks: SceneBlockRef[]
  actions: SceneActionRef[]
  execution_mode: ExecutionMode
  provider_role: ProviderRole
  data_scope: DataScope
  formal_gate_refs?: FormalGateRef[]
  audit_status: AuditStatus
  validator_version: string
  stale: boolean
  governance_revision: number
  content_revision_hash?: string | null
  legacy: boolean
  legacy_from?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface SceneSummary {
  scene_id: string
  course_id: number
  position: number
  title: string
  scene_type: SceneType
  chapter_key?: string | null
  data_scope: DataScope
  execution_mode: ExecutionMode
  provider_role: ProviderRole
  legacy: boolean
  content_revision_hash?: string | null
  publishable: boolean
  blockers: string[]
}

export interface SceneDetail {
  scene: TypedScene
  actions: TypedSceneAction[]
  blockers: string[]
  resume_available: boolean
  resume_status?: ProgressStatus | null
  last_action_position: number
  resume_generation: number
}

export interface PlayerProgress {
  schema_version: typeof PLAYER_PROGRESS_CONTRACT_VERSION
  user_id: number
  course_id: number
  scene_id: string
  scene_revision_hash: string
  status: ProgressStatus
  last_action_position: number
  last_block_id?: string | null
  generation: number
  idempotency_key: string
  execution_mode: ExecutionMode
  provider_role: ProviderRole
  data_scope: DataScope
  created_at?: string | null
  updated_at?: string | null
}

export interface ProgressEnvelope {
  progress: PlayerProgress | null
  resume_available: boolean
}

/** 场景互动事件（LearningEvent 前端合同；幂等键防重复上报）。 */
export interface SceneEventPayload {
  schema_version: 'scene.event.v1'
  user_id: number
  course_id: number
  scene_id: string
  event_type: string
  idempotency_key: string
  scene_revision_hash: string
  action_id?: string | null
  action_type?: string | null
  position?: number | null
  widget_type?: string | null
  block_id?: string | null
  step_count?: number | null
  correct?: boolean | null
  attempts?: number | null
  execution_mode?: string | null
  provider_role?: string | null
  data_scope?: string | null
  created_at?: string | null
}

/** 不受信任的 Scene 响应不得进入播放器（与 TypedBlockContractError 同模式）。 */
export class SceneContractError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'SceneContractError'
  }
}

// ---------------------------------------------------------------------------
// 运行时解码器（assertOnlyKeys 等价 extra="forbid"）
// ---------------------------------------------------------------------------

type UnknownRecord = Record<string, unknown>

function fail(path: string, reason: string): never {
  throw new SceneContractError(`${path}: ${reason}`)
}

function isRecord(value: unknown): value is UnknownRecord {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function asRecord(value: unknown, path: string): UnknownRecord {
  if (!isRecord(value)) fail(path, 'must be an object')
  return value
}

function asString(value: unknown, path: string, maxLength = 10000): string {
  if (typeof value !== 'string' || value.trim().length === 0 || value.length > maxLength) {
    fail(path, 'must be a non-empty string within the contract limit')
  }
  return value
}

function asNullableString(value: unknown, path: string, maxLength = 10000): string | null {
  if (value === undefined || value === null) return null
  return asString(value, path, maxLength)
}

function asPositiveInt(value: unknown, path: string): number {
  if (!Number.isInteger(value) || typeof value !== 'number' || value < 1) {
    fail(path, 'must be a positive integer')
  }
  return value
}

function asNonNegativeInt(value: unknown, path: string): number {
  if (!Number.isInteger(value) || typeof value !== 'number' || value < 0) {
    fail(path, 'must be a non-negative integer')
  }
  return value
}

function asBoolean(value: unknown, path: string): boolean {
  if (typeof value !== 'boolean') fail(path, 'must be a boolean')
  return value
}

function asEnum<T extends string>(value: unknown, allowed: readonly T[], path: string): T {
  if (typeof value !== 'string' || !(allowed as readonly string[]).includes(value)) {
    fail(path, `must be one of ${allowed.join(', ')}`)
  }
  return value as T
}

function asHash(value: unknown, path: string): string {
  const hash = asString(value, path, 64)
  if (!/^[0-9a-fA-F]{64}$/.test(hash)) fail(path, 'must be a SHA-256 hex digest')
  return hash
}

function asStableId(value: unknown, path: string): string {
  const id = asString(value, path, 64)
  if (id.length < 3) fail(path, 'must be at least 3 characters')
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(id)) fail(path, 'must be a stable lower-case id')
  return id
}

function assertOnlyKeys(record: UnknownRecord, allowed: readonly string[], path: string) {
  for (const key of Object.keys(record)) {
    if (!allowed.includes(key)) fail(`${path}.${key}`, 'is not allowed by this schema')
  }
}

const DATA_SCOPES = ['formal', 'demo', 'test'] as const satisfies readonly DataScope[]
const EXECUTION_MODES = [
  'real_provider', 'offline_rule', 'seed', 'mock', 'fallback', 'human_authored', 'unknown',
] as const satisfies readonly ExecutionMode[]
const PROVIDER_ROLES = ['generation', 'embedding', 'reranker', 'parser', 'media', 'none'] as const satisfies readonly ProviderRole[]
const AUDIT_STATUSES = ['pending', 'passed', 'warning', 'rejected'] as const satisfies readonly AuditStatus[]
const PROGRESS_STATUSES = ['NOT_STARTED', 'PLAYING', 'PAUSED', 'COMPLETED', 'ERROR', 'TERMINAL'] as const satisfies readonly ProgressStatus[]
const SCENE_TYPES = ['lecture', 'quiz', 'interactive', 'pbl_lite'] as const satisfies readonly SceneType[]
const WIDGET_TYPES = ['concept_demo', 'retrieval_flow_sort', 'citation_check'] as const satisfies readonly WidgetType[]

function parseSourceAnchor(value: unknown, path: string): CanonicalSourceAnchor | null {
  if (value === undefined || value === null) return null
  const source = asRecord(value, path)
  assertOnlyKeys(source, ['document_version_id', 'canonical_chunk_id', 'index_version_id'], path)
  return {
    document_version_id: asPositiveInt(source.document_version_id, `${path}.document_version_id`),
    canonical_chunk_id: asPositiveInt(source.canonical_chunk_id, `${path}.canonical_chunk_id`),
    index_version_id: source.index_version_id === undefined || source.index_version_id === null
      ? null
      : asPositiveInt(source.index_version_id, `${path}.index_version_id`),
  }
}

function parseActionPayload(actionType: ActionType, value: unknown, path: string): ActionPayload {
  const payload = asRecord(value, path)
  const bodyType = asString(payload.action_type, `${path}.action_type`, 64)
  if (bodyType !== actionType) fail(`${path}.action_type`, 'must match the enclosing action_type')

  switch (actionType) {
    case 'speech':
      assertOnlyKeys(payload, ['action_type', 'text'], path)
      return { action_type: 'speech', text: asNullableString(payload.text, `${path}.text`, 2000) }
    case 'highlight':
      assertOnlyKeys(payload, ['action_type', 'highlight_key'], path)
      return { action_type: 'highlight', highlight_key: asString(payload.highlight_key, `${path}.highlight_key`, 200) }
    case 'step': {
      assertOnlyKeys(payload, ['action_type', 'step_no', 'total_steps'], path)
      return {
        action_type: 'step',
        step_no: asPositiveInt(payload.step_no, `${path}.step_no`),
        total_steps: asPositiveInt(payload.total_steps, `${path}.total_steps`),
      }
    }
    case 'ask': {
      assertOnlyKeys(payload, ['action_type', 'question', 'options'], path)
      const options = payload.options === undefined ? [] : parseStringArray(payload.options, `${path}.options`, 8, 200)
      return { action_type: 'ask', question: asString(payload.question, `${path}.question`, 500), options }
    }
    case 'check':
      assertOnlyKeys(payload, ['action_type', 'check_target'], path)
      return { action_type: 'check', check_target: asString(payload.check_target, `${path}.check_target`, 200) }
    case 'branch': {
      assertOnlyKeys(payload, ['action_type', 'branches'], path)
      const branchesValue = payload.branches
      if (!Array.isArray(branchesValue) || branchesValue.length < 2 || branchesValue.length > 6) {
        fail(`${path}.branches`, 'must be an array with 2..6 items')
      }
      const branches = branchesValue.map((item, index) => {
        const itemPath = `${path}.branches[${index}]`
        const branch = asRecord(item, itemPath)
        assertOnlyKeys(branch, ['label', 'target_kind', 'target_id'], itemPath)
        return {
          label: asString(branch.label, `${itemPath}.label`, 200),
          target_kind: asEnum(branch.target_kind, ['scene', 'block'], `${itemPath}.target_kind`),
          target_id: asStableId(branch.target_id, `${itemPath}.target_id`),
        }
      })
      return { action_type: 'branch', branches }
    }
    case 'whiteboard': {
      assertOnlyKeys(payload, ['action_type', 'shapes'], path)
      const shapesValue = payload.shapes
      if (!Array.isArray(shapesValue) || shapesValue.length < 1 || shapesValue.length > 8) {
        fail(`${path}.shapes`, 'must be an array with 1..8 items')
      }
      const shapes = shapesValue.map((item, index) => {
        const itemPath = `${path}.shapes[${index}]`
        const shape = asRecord(item, itemPath)
        assertOnlyKeys(shape, ['kind', 'label', 'x', 'y', 'width', 'height'], itemPath)
        return {
          kind: asEnum(shape.kind, ['rect', 'circle', 'text', 'arrow'], `${itemPath}.kind`),
          label: asNullableString(shape.label, `${itemPath}.label`, 200),
          x: asNumberRange(shape.x, `${itemPath}.x`, 0, 100),
          y: asNumberRange(shape.y, `${itemPath}.y`, 0, 100),
          width: shape.width === undefined || shape.width === null ? null : asNumberRange(shape.width, `${itemPath}.width`, 0, 100),
          height: shape.height === undefined || shape.height === null ? null : asNumberRange(shape.height, `${itemPath}.height`, 0, 100),
        }
      })
      return { action_type: 'whiteboard', shapes }
    }
    case 'widget': {
      assertOnlyKeys(payload, ['action_type', 'widget_type', 'widget_payload'], path)
      return {
        action_type: 'widget',
        widget_type: asEnum(payload.widget_type, WIDGET_TYPES, `${path}.widget_type`),
        widget_payload: payload.widget_payload === undefined ? {} : asRecord(payload.widget_payload, `${path}.widget_payload`),
      }
    }
  }
}

function parseStringArray(value: unknown, path: string, max: number, itemMax: number): string[] {
  if (!Array.isArray(value) || value.length > max) fail(path, `must be an array with 0..${max} items`)
  return value.map((item, index) => asString(item, `${path}[${index}]`, itemMax))
}

function asNumberRange(value: unknown, path: string, min: number, max: number): number {
  if (typeof value !== 'number' || Number.isNaN(value) || value < min || value > max) {
    fail(path, `must be a number within ${min}..${max}`)
  }
  return value
}

const SCENE_KEYS = [
  'schema_version', 'scene_id', 'course_id', 'position', 'title', 'scene_type',
  'chapter_key', 'learning_objectives', 'knowledge_point_key', 'blocks', 'actions',
  'execution_mode', 'provider_role', 'data_scope', 'formal_gate_refs', 'audit_status',
  'validator_version', 'stale', 'governance_revision', 'content_revision_hash',
  'legacy', 'legacy_from', 'created_at', 'updated_at',
] as const
const ACTION_KEYS = [
  'schema_version', 'action_id', 'action_type', 'scene_id', 'scene_revision_hash',
  'position', 'payload', 'bind_block_id', 'canonical_source_anchor',
  'knowledge_insufficient', 'execution_mode', 'provider_role', 'data_scope',
  'content_hash', 'operator', 'created_at',
] as const
const SCENE_BLOCK_REF_KEYS = ['block_id', 'revision_hash', 'role'] as const
const SCENE_ACTION_REF_KEYS = ['action_id', 'position', 'content_hash'] as const
const SCENE_SUMMARY_KEYS = [
  'scene_id', 'course_id', 'position', 'title', 'scene_type', 'chapter_key',
  'data_scope', 'execution_mode', 'provider_role', 'legacy', 'content_revision_hash',
  'publishable', 'blockers',
] as const
const SCENE_DETAIL_KEYS = [
  'scene', 'actions', 'blockers', 'resume_available', 'resume_status', 'last_action_position',
  'resume_generation',
] as const
const PROGRESS_KEYS = [
  'schema_version', 'user_id', 'course_id', 'scene_id', 'scene_revision_hash',
  'status', 'last_action_position', 'last_block_id', 'generation', 'idempotency_key',
  'execution_mode', 'provider_role', 'data_scope', 'created_at', 'updated_at',
] as const
const PROGRESS_ENVELOPE_KEYS = ['progress', 'resume_available'] as const

export function decodeSceneBlockRef(value: unknown, path: string): SceneBlockRef {
  const ref = asRecord(value, path)
  assertOnlyKeys(ref, SCENE_BLOCK_REF_KEYS, path)
  return {
    block_id: asStableId(ref.block_id, `${path}.block_id`),
    revision_hash: asHash(ref.revision_hash, `${path}.revision_hash`),
    role: asEnum(ref.role, ['primary', 'support'], `${path}.role`),
  }
}

export function decodeSceneActionRef(value: unknown, path: string): SceneActionRef {
  const ref = asRecord(value, path)
  assertOnlyKeys(ref, SCENE_ACTION_REF_KEYS, path)
  return {
    action_id: asStableId(ref.action_id, `${path}.action_id`),
    position: asPositiveInt(ref.position, `${path}.position`),
    content_hash: asHash(ref.content_hash, `${path}.content_hash`),
  }
}

export function decodeTypedScene(value: unknown, path = 'scene'): TypedScene {
  const record = asRecord(value, path)
  assertOnlyKeys(record, SCENE_KEYS, path)
  const schemaVersion = asString(record.schema_version, `${path}.schema_version`, 64)
  if (schemaVersion !== SCENE_CONTRACT_VERSION) fail(`${path}.schema_version`, `must be ${SCENE_CONTRACT_VERSION}`)
  const blocksValue = record.blocks
  if (!Array.isArray(blocksValue) || blocksValue.length < 1) fail(`${path}.blocks`, 'must be a non-empty array')
  const actionsValue = record.actions === undefined ? [] : record.actions
  if (!Array.isArray(actionsValue)) fail(`${path}.actions`, 'must be an array')
  return {
    schema_version: SCENE_CONTRACT_VERSION,
    scene_id: asStableId(record.scene_id, `${path}.scene_id`),
    course_id: asPositiveInt(record.course_id, `${path}.course_id`),
    position: asPositiveInt(record.position, `${path}.position`),
    title: asString(record.title, `${path}.title`, 200),
    scene_type: asEnum(record.scene_type, SCENE_TYPES, `${path}.scene_type`),
    chapter_key: asNullableString(record.chapter_key, `${path}.chapter_key`, 64),
    learning_objectives: record.learning_objectives === undefined
      ? []
      : parseStringArray(record.learning_objectives, `${path}.learning_objectives`, 20, 200),
    knowledge_point_key: asNullableString(record.knowledge_point_key, `${path}.knowledge_point_key`, 128),
    blocks: blocksValue.map((item, index) => decodeSceneBlockRef(item, `${path}.blocks[${index}]`)),
    actions: actionsValue.map((item, index) => decodeSceneActionRef(item, `${path}.actions[${index}]`)),
    execution_mode: asEnum(record.execution_mode, EXECUTION_MODES, `${path}.execution_mode`),
    provider_role: asEnum(record.provider_role, PROVIDER_ROLES, `${path}.provider_role`),
    data_scope: asEnum(record.data_scope, DATA_SCOPES, `${path}.data_scope`),
    formal_gate_refs: record.formal_gate_refs === undefined ? [] : parseFormalGateRefs(record.formal_gate_refs, `${path}.formal_gate_refs`),
    audit_status: asEnum(record.audit_status, AUDIT_STATUSES, `${path}.audit_status`),
    validator_version: asString(record.validator_version, `${path}.validator_version`, 64),
    stale: asBoolean(record.stale, `${path}.stale`),
    governance_revision: asNonNegativeInt(record.governance_revision, `${path}.governance_revision`),
    content_revision_hash: record.content_revision_hash === undefined || record.content_revision_hash === null
      ? null
      : asHash(record.content_revision_hash, `${path}.content_revision_hash`),
    legacy: asBoolean(record.legacy, `${path}.legacy`),
    legacy_from: asNullableString(record.legacy_from, `${path}.legacy_from`, 64),
    created_at: asNullableString(record.created_at, `${path}.created_at`, 64),
    updated_at: asNullableString(record.updated_at, `${path}.updated_at`, 64),
  }
}

export function decodeTypedSceneAction(value: unknown, path = 'action'): TypedSceneAction {
  const record = asRecord(value, path)
  assertOnlyKeys(record, ACTION_KEYS, path)
  const schemaVersion = asString(record.schema_version, `${path}.schema_version`, 64)
  if (schemaVersion !== ACTION_CONTRACT_VERSION) fail(`${path}.schema_version`, `must be ${ACTION_CONTRACT_VERSION}`)
  const actionType = asEnum(record.action_type, ACTION_TYPES, `${path}.action_type`)
  return {
    schema_version: ACTION_CONTRACT_VERSION,
    action_id: asStableId(record.action_id, `${path}.action_id`),
    action_type: actionType,
    scene_id: asStableId(record.scene_id, `${path}.scene_id`),
    scene_revision_hash: asHash(record.scene_revision_hash, `${path}.scene_revision_hash`),
    position: asPositiveInt(record.position, `${path}.position`),
    payload: parseActionPayload(actionType, record.payload, `${path}.payload`),
    bind_block_id: record.bind_block_id === undefined || record.bind_block_id === null
      ? null
      : asStableId(record.bind_block_id, `${path}.bind_block_id`),
    canonical_source_anchor: parseSourceAnchor(record.canonical_source_anchor, `${path}.canonical_source_anchor`),
    knowledge_insufficient: asBoolean(record.knowledge_insufficient, `${path}.knowledge_insufficient`),
    execution_mode: asEnum(record.execution_mode, EXECUTION_MODES, `${path}.execution_mode`),
    provider_role: asEnum(record.provider_role, PROVIDER_ROLES, `${path}.provider_role`),
    data_scope: asEnum(record.data_scope, DATA_SCOPES, `${path}.data_scope`),
    content_hash: record.content_hash === undefined || record.content_hash === null
      ? null
      : asHash(record.content_hash, `${path}.content_hash`),
    operator: asNullableString(record.operator, `${path}.operator`, 128),
    created_at: asNullableString(record.created_at, `${path}.created_at`, 64),
  }
}

function parseFormalGateRefs(value: unknown, path: string): FormalGateRef[] {
  if (!Array.isArray(value)) fail(path, 'must be an array')
  return value.map((item, index) => {
    const itemPath = `${path}[${index}]`
    const ref = asRecord(item, itemPath)
    assertOnlyKeys(ref, ['gate', 'status', 'artifact_id', 'artifact_hash', 'session_id'], itemPath)
    return {
      gate: asString(ref.gate, `${itemPath}.gate`, 64),
      status: asEnum(ref.status, ['PASS', 'FAIL', 'BLOCKED', 'NOT_VERIFIED', 'UNKNOWN'], `${itemPath}.status`),
      artifact_id: ref.artifact_id === undefined || ref.artifact_id === null ? null : asPositiveInt(ref.artifact_id, `${itemPath}.artifact_id`),
      artifact_hash: ref.artifact_hash === undefined || ref.artifact_hash === null ? null : asHash(ref.artifact_hash, `${itemPath}.artifact_hash`),
      session_id: asNullableString(ref.session_id, `${itemPath}.session_id`, 128),
    }
  })
}

export function decodeSceneSummary(value: unknown, path = 'summary'): SceneSummary {
  const record = asRecord(value, path)
  assertOnlyKeys(record, SCENE_SUMMARY_KEYS, path)
  return {
    scene_id: asStableId(record.scene_id, `${path}.scene_id`),
    course_id: asPositiveInt(record.course_id, `${path}.course_id`),
    position: asPositiveInt(record.position, `${path}.position`),
    title: asString(record.title, `${path}.title`, 200),
    scene_type: asEnum(record.scene_type, SCENE_TYPES, `${path}.scene_type`),
    chapter_key: asNullableString(record.chapter_key, `${path}.chapter_key`, 64),
    data_scope: asEnum(record.data_scope, DATA_SCOPES, `${path}.data_scope`),
    execution_mode: asEnum(record.execution_mode, EXECUTION_MODES, `${path}.execution_mode`),
    provider_role: asEnum(record.provider_role, PROVIDER_ROLES, `${path}.provider_role`),
    legacy: asBoolean(record.legacy, `${path}.legacy`),
    content_revision_hash: record.content_revision_hash === undefined || record.content_revision_hash === null
      ? null
      : asHash(record.content_revision_hash, `${path}.content_revision_hash`),
    publishable: asBoolean(record.publishable, `${path}.publishable`),
    blockers: parseStringArray(record.blockers, `${path}.blockers`, 100, 500),
  }
}

export function decodeSceneDetail(value: unknown, path = 'detail'): SceneDetail {
  const record = asRecord(value, path)
  assertOnlyKeys(record, SCENE_DETAIL_KEYS, path)
  const actionsValue = record.actions
  if (!Array.isArray(actionsValue)) fail(`${path}.actions`, 'must be an array')
  return {
    scene: decodeTypedScene(record.scene, `${path}.scene`),
    actions: actionsValue.map((item, index) => decodeTypedSceneAction(item, `${path}.actions[${index}]`)),
    blockers: parseStringArray(record.blockers, `${path}.blockers`, 100, 500),
    resume_available: asBoolean(record.resume_available, `${path}.resume_available`),
    resume_status: record.resume_status === undefined || record.resume_status === null
      ? null
      : asEnum(record.resume_status, PROGRESS_STATUSES, `${path}.resume_status`),
    last_action_position: asNonNegativeInt(record.last_action_position, `${path}.last_action_position`),
    resume_generation: asNonNegativeInt(record.resume_generation, `${path}.resume_generation`),
  }
}

export function decodeProgress(value: unknown, path = 'progress'): PlayerProgress | null {
  if (value === undefined || value === null) return null
  const record = asRecord(value, path)
  assertOnlyKeys(record, PROGRESS_KEYS, path)
  return {
    schema_version: PLAYER_PROGRESS_CONTRACT_VERSION,
    user_id: asPositiveInt(record.user_id, `${path}.user_id`),
    course_id: asPositiveInt(record.course_id, `${path}.course_id`),
    scene_id: asStableId(record.scene_id, `${path}.scene_id`),
    scene_revision_hash: asHash(record.scene_revision_hash, `${path}.scene_revision_hash`),
    status: asEnum(record.status, PROGRESS_STATUSES, `${path}.status`),
    last_action_position: asNonNegativeInt(record.last_action_position, `${path}.last_action_position`),
    last_block_id: record.last_block_id === undefined || record.last_block_id === null
      ? null
      : asStableId(record.last_block_id, `${path}.last_block_id`),
    generation: asNonNegativeInt(record.generation, `${path}.generation`),
    idempotency_key: asString(record.idempotency_key, `${path}.idempotency_key`, 160),
    execution_mode: asEnum(record.execution_mode, EXECUTION_MODES, `${path}.execution_mode`),
    provider_role: asEnum(record.provider_role, PROVIDER_ROLES, `${path}.provider_role`),
    data_scope: asEnum(record.data_scope, DATA_SCOPES, `${path}.data_scope`),
    created_at: asNullableString(record.created_at, `${path}.created_at`, 64),
    updated_at: asNullableString(record.updated_at, `${path}.updated_at`, 64),
  }
}

export function decodeProgressEnvelope(value: unknown, path = 'envelope'): ProgressEnvelope {
  const record = asRecord(value, path)
  assertOnlyKeys(record, PROGRESS_ENVELOPE_KEYS, path)
  return {
    progress: decodeProgress(record.progress, `${path}.progress`),
    resume_available: asBoolean(record.resume_available, `${path}.resume_available`),
  }
}

/** 知识性 Action 是否可安全播放：必须有来源继承或显式知识不足（否则播放器拒绝执行）。 */
export function isKnowledgeActionPlayable(action: TypedSceneAction): boolean {
  if (!isActionType(action.action_type)) return false
  return Boolean(action.canonical_source_anchor) || action.knowledge_insufficient === true
}

// ---------------------------------------------------------------------------
// API 调用
// ---------------------------------------------------------------------------

export interface SceneRequestContext {
  courseId: number
  scope: DataScope
}

/** 拉取课程 Scene 列表（scope 必传）。 */
export async function getCourseScenes(context: SceneRequestContext): Promise<SceneSummary[]> {
  const raw = await api.get<unknown>(`/courses/${context.courseId}/scenes`, { scope: context.scope })
  const data = asRecord(raw, 'response')
  const list = data.data
  if (!Array.isArray(list)) fail('response.data', 'must be an array')
  return list.map((item, index) => decodeSceneSummary(item, `response.data[${index}]`))
}

/** 拉取单个 Scene 详情（含 Actions 与 blocker；登录用户附带续播判断）。 */
export async function getCourseSceneDetail(context: SceneRequestContext, sceneId: string): Promise<SceneDetail> {
  const raw = await api.get<unknown>(`/courses/${context.courseId}/scenes/${sceneId}`, { scope: context.scope })
  const data = asRecord(raw, 'response')
  return decodeSceneDetail(data.data, 'response.data')
}

/** 保存播放进度（幂等：重复 idempotency_key 返回已有结果；generation 旧响应后端 409）。 */
export async function saveSceneProgress(
  context: SceneRequestContext,
  progress: PlayerProgress,
): Promise<{ saved: PlayerProgress; created: boolean }> {
  const raw = await api.put<unknown>(
    `/courses/${context.courseId}/scenes/${progress.scene_id}/progress`,
    progress,
    { params: { scope: context.scope } },
  )
  const data = asRecord(raw, 'response')
  const payload = asRecord(data.data, 'response.data')
  assertOnlyKeys(payload, ['saved', 'created'], 'response.data')
  const saved = decodeProgress(payload.saved, 'response.data.saved')
  if (saved === null) fail('response.data.saved', 'must be a progress object')
  return {
    saved,
    created: asBoolean(payload.created, 'response.data.created'),
  }
}

/** 恢复播放进度（revision 不匹配时 resume_available=false，前端降级静态）。 */
export async function getSceneProgress(
  context: SceneRequestContext,
  sceneId: string,
): Promise<ProgressEnvelope> {
  const raw = await api.get<unknown>(
    `/courses/${context.courseId}/scenes/${sceneId}/progress`,
    { scope: context.scope },
  )
  const data = asRecord(raw, 'response')
  return decodeProgressEnvelope(data.data, 'response.data')
}

/** 记录场景互动学习事件（审查 #9 P0 修复：播放器必须真正写入 LearningEvent）。 */
export async function recordSceneEvent(
  context: SceneRequestContext,
  event: SceneEventPayload,
): Promise<{ recorded: boolean }> {
  const raw = await api.post<unknown>(
    `/courses/${context.courseId}/scenes/${event.scene_id}/events`,
    {
      event_type: event.event_type,
      idempotency_key: event.idempotency_key,
      scene_revision_hash: event.scene_revision_hash,
      action_id: event.action_id ?? null,
      action_type: event.action_type ?? null,
      position: event.position ?? null,
      widget_type: event.widget_type ?? null,
      block_id: event.block_id ?? null,
      step_count: event.step_count ?? null,
      correct: event.correct ?? null,
      attempts: event.attempts ?? null,
    },
    { params: { scope: context.scope } },
  )
  const data = asRecord(raw, 'response')
  const payload = asRecord(data.data, 'response.data')
  assertOnlyKeys(payload, ['event_id', 'event_type'], 'response.data')
  return {
    recorded: asPositiveInt(payload.event_id, 'response.data.event_id') > 0
      && asString(payload.event_type, 'response.data.event_type', 64) === event.event_type,
  }
}
