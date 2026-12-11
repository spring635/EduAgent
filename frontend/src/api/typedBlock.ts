/**
 * Stage 9 Typed Block 前端消费合同（与 backend/app/schemas/typed_block.py + typed_block_bodies.py 同源）。
 * API：GET /api/v1/courses/{course_id}/content-blocks（scope 必传）
 *
 * 最终冻结稿（EDUAGENT-S9-NOMIG-REMEDIATION-20260803-01）：
 * - body 使用 discriminated union（block_type 判别字段，禁止猜测 text/question/note 字段）；
 * - ExecutionMode 增加 'unknown'（legacy 无证据时的显式状态，禁止伪标 human_authored/offline_rule）；
 * - 移除 provider_roles 双写，只保留单值 provider_role；
 * - required 块绑定 knowledge_point_id/version；可选表现块可 inherits_from 继承来源；
 * - governance_revision：治理状态（audit/gate/stale）版本，独立于内容 revision_hash；
 * - 响应含课程级 course_publishable/course_publish_blockers。
 */
import { api } from './request'

export const TYPED_BLOCK_CONTRACT_VERSION = 'typed.block.v1'
export const CONTENT_BLOCKS_READ_CONTRACT_VERSION = 'typed.block.read.v1'

export type BlockCategory =
  | 'required_knowledge'
  | 'required_assessment'
  | 'optional_presentation'
  | 'knowledge_gap'

export type BlockType =
  | 'paragraph'
  | 'concept'
  | 'example'
  | 'steps'
  | 'code'
  | 'summary'
  | 'quiz'
  | 'diagram'
  | 'concept_map'
  | 'knowledge_gap'

export type ExecutionMode =
  | 'real_provider'
  | 'offline_rule'
  | 'seed'
  | 'mock'
  | 'fallback'
  | 'human_authored'
  | 'unknown'

export type ProviderRole =
  | 'generation'
  | 'embedding'
  | 'reranker'
  | 'parser'
  | 'media'
  | 'none'

export type DataScope = 'formal' | 'demo' | 'test'
export type AuditStatus = 'pending' | 'passed' | 'warning' | 'rejected'
export type DifficultyMarker = 'foundational' | 'intermediate' | 'advanced'
export type FormalGateStatus = 'PASS' | 'FAIL' | 'BLOCKED' | 'NOT_VERIFIED' | 'UNKNOWN'
export type LegacyProductionMode = 'legacy_unknown' | 'unverified'

// ---------------------------------------------------------------------------
// body discriminated union（与 typed_block_bodies.py 一一对应，block_type 为判别字段）
// ---------------------------------------------------------------------------

export interface ParagraphBody {
  block_type: 'paragraph'
  text: string
}
export interface ConceptBody {
  block_type: 'concept'
  text: string
  key_terms?: string[]
}
export interface ExampleBody {
  block_type: 'example'
  text: string
  title?: string | null
}
export interface StepsBody {
  block_type: 'steps'
  steps: string[]
}
export interface CodeBody {
  block_type: 'code'
  language: string
  code: string
  explanation?: string | null
}
export interface SummaryBody {
  block_type: 'summary'
  text: string
}
export interface QuizBody {
  block_type: 'quiz'
  question: string
  options: string[]
  /** 正式 quiz 必须有确定答案；legacy 投影无法证明答案时为 null（仅展示语义） */
  answer_index: number | null
  explanation?: string | null
}
export interface DiagramBody {
  block_type: 'diagram'
  description?: string | null
  caption?: string | null
}
export interface ConceptMapBody {
  block_type: 'concept_map'
  description?: string | null
  nodes?: string[]
  edges?: string[]
}
export interface KnowledgeGapBody {
  block_type: 'knowledge_gap'
  note: string
  missing_goals?: string[]
}

export type BlockBodyMap = {
  paragraph: ParagraphBody
  concept: ConceptBody
  example: ExampleBody
  steps: StepsBody
  code: CodeBody
  summary: SummaryBody
  quiz: QuizBody
  diagram: DiagramBody
  concept_map: ConceptMapBody
  knowledge_gap: KnowledgeGapBody
}

export type BlockBodyOf<T extends BlockType> = BlockBodyMap[T]

// ---------------------------------------------------------------------------
// 主合同
// ---------------------------------------------------------------------------

export interface CanonicalSourceAnchor {
  document_version_id: number
  canonical_chunk_id: number
  index_version_id?: number | null
}

export interface BlockRevisionRef {
  block_id: string
  revision_hash: string
}

export interface FormalGateRef {
  gate: string
  status: FormalGateStatus
  artifact_id?: number | null
  artifact_hash?: string | null
  session_id?: string | null
}

export interface TypedContentBlockBase {
  schema_version: 'typed.block.v1'
  block_id: string
  block_category: BlockCategory
  course_id: number
  position: number
  title: string
  difficulty: DifficultyMarker
  display_hint?: string | null
  knowledge_point_key?: string | null
  knowledge_point_id?: number | null
  knowledge_point_version?: number | null
  canonical_source_anchor?: CanonicalSourceAnchor | null
  inherits_from?: BlockRevisionRef | null
  knowledge_tags?: string[]
  execution_mode: ExecutionMode
  provider_role: ProviderRole
  data_scope: DataScope
  formal_gate_refs?: FormalGateRef[]
  audit_status: AuditStatus
  validator_version: string
  stale: boolean
  governance_revision: number
  revision_hash?: string | null
  legacy: boolean
  legacy_from?: string | null
  legacy_production_mode?: LegacyProductionMode | null
  created_at?: string | null
  updated_at?: string | null
}

/** discriminated union：block_type 决定 body 结构（禁止猜测字段）。 */
export type TypedContentBlock =
  | (TypedContentBlockBase & { block_type: 'paragraph'; body: ParagraphBody })
  | (TypedContentBlockBase & { block_type: 'concept'; body: ConceptBody })
  | (TypedContentBlockBase & { block_type: 'example'; body: ExampleBody })
  | (TypedContentBlockBase & { block_type: 'steps'; body: StepsBody })
  | (TypedContentBlockBase & { block_type: 'code'; body: CodeBody })
  | (TypedContentBlockBase & { block_type: 'summary'; body: SummaryBody })
  | (TypedContentBlockBase & { block_type: 'quiz'; body: QuizBody })
  | (TypedContentBlockBase & { block_type: 'diagram'; body: DiagramBody })
  | (TypedContentBlockBase & { block_type: 'concept_map'; body: ConceptMapBody })
  | (TypedContentBlockBase & { block_type: 'knowledge_gap'; body: KnowledgeGapBody })

/**
 * Future contract versions are deliberately not rendered as v1 content.  The
 * only forward-compatible view is an explicitly optional presentation block:
 * it keeps a small, validated display envelope and drops the untrusted body.
 */
export interface OptionalUnknownVersionBlock extends Omit<
  TypedContentBlockBase,
  'schema_version' | 'block_type' | 'block_category'
> {
  schema_version: string
  block_type: string
  block_category: 'optional_presentation'
  body: null
}

export type RenderableContentBlock = TypedContentBlock | OptionalUnknownVersionBlock
export type BlockRenderState = 'validated' | 'optional_unknown_version'

export interface BlockProjection {
  block: RenderableContentBlock
  publishable: boolean
  publish_blockers: string[]
  /** Always set by the runtime decoder; optional only for legacy component callers. */
  render_state?: BlockRenderState
}

export interface ContentBlocksResponse {
  contract_version: 'typed.block.read.v1'
  course_id: number
  data_scope: DataScope
  blocks: BlockProjection[]
  required_goals: string[]
  goals_covered: boolean
  goal_blockers: string[]
  course_publishable: boolean
  course_publish_blockers: string[]
}

/** 只读投影：将课程的既有 slides/practice/test 投影为 Typed Block 视图（legacy 只读，不写库）。 */
export interface TypedBlockRequestContext {
  courseId: number
  scope: DataScope
}

/** An untrusted Typed Block response must never become a partially-rendered lesson. */
export class TypedBlockContractError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'TypedBlockContractError'
  }
}

const BLOCK_CATEGORIES = [
  'required_knowledge',
  'required_assessment',
  'optional_presentation',
  'knowledge_gap',
] as const satisfies readonly BlockCategory[]
const BLOCK_TYPES = [
  'paragraph', 'concept', 'example', 'steps', 'code', 'summary', 'quiz', 'diagram', 'concept_map', 'knowledge_gap',
] as const satisfies readonly BlockType[]
const DATA_SCOPES = ['formal', 'demo', 'test'] as const satisfies readonly DataScope[]
const DIFFICULTIES = ['foundational', 'intermediate', 'advanced'] as const satisfies readonly DifficultyMarker[]
const EXECUTION_MODES = [
  'real_provider', 'offline_rule', 'seed', 'mock', 'fallback', 'human_authored', 'unknown',
] as const satisfies readonly ExecutionMode[]
const PROVIDER_ROLES = ['generation', 'embedding', 'reranker', 'parser', 'media', 'none'] as const satisfies readonly ProviderRole[]
const AUDIT_STATUSES = ['pending', 'passed', 'warning', 'rejected'] as const satisfies readonly AuditStatus[]
const FORMAL_GATE_STATUSES = ['PASS', 'FAIL', 'BLOCKED', 'NOT_VERIFIED', 'UNKNOWN'] as const satisfies readonly FormalGateStatus[]
const LEGACY_PRODUCTION_MODES = ['legacy_unknown', 'unverified'] as const satisfies readonly LegacyProductionMode[]

const CATEGORY_BY_TYPE: Record<BlockType, BlockCategory> = {
  paragraph: 'required_knowledge',
  concept: 'required_knowledge',
  example: 'required_knowledge',
  steps: 'required_knowledge',
  code: 'required_knowledge',
  summary: 'required_knowledge',
  quiz: 'required_assessment',
  diagram: 'optional_presentation',
  concept_map: 'optional_presentation',
  knowledge_gap: 'knowledge_gap',
}

/**
 * The server-side Pydantic contract uses ``extra=forbid``.  Keep the same
 * boundary in the browser: a response must not smuggle an unreviewed field
 * into a future renderer simply because the current view does not use it.
 */
const BLOCK_ENVELOPE_KEYS = [
  'schema_version', 'block_id', 'block_type', 'block_category', 'course_id', 'position',
  'title', 'body', 'difficulty', 'display_hint', 'knowledge_point_key',
  'knowledge_point_id', 'knowledge_point_version', 'canonical_source_anchor',
  'inherits_from', 'knowledge_tags', 'execution_mode', 'provider_role', 'data_scope',
  'formal_gate_refs', 'audit_status', 'validator_version', 'stale', 'governance_revision',
  'revision_hash', 'legacy', 'legacy_from', 'legacy_production_mode', 'created_at',
  'updated_at',
] as const
const PROJECTION_KEYS = ['block', 'publishable', 'publish_blockers'] as const
const CONTENT_BLOCKS_RESPONSE_KEYS = [
  'contract_version', 'course_id', 'data_scope', 'blocks', 'required_goals',
  'goals_covered', 'goal_blockers', 'course_publishable', 'course_publish_blockers',
] as const

type UnknownRecord = Record<string, unknown>

function fail(path: string, reason: string): never {
  throw new TypedBlockContractError(`${path}: ${reason}`)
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

function asEnum<T extends string>(
  value: unknown,
  allowed: readonly T[],
  path: string,
): T {
  if (typeof value !== 'string' || !(allowed as readonly string[]).includes(value)) {
    fail(path, `must be one of ${allowed.join(', ')}`)
  }
  return value as T
}

function asStringArray(
  value: unknown,
  path: string,
  options: { min?: number; max?: number; itemMax?: number } = {},
): string[] {
  const { min = 0, max = 100, itemMax = 1000 } = options
  if (!Array.isArray(value) || value.length < min || value.length > max) {
    fail(path, `must be an array with ${min}..${max} items`)
  }
  return value.map((item, index) => asString(item, `${path}[${index}]`, itemMax))
}

function assertOnlyKeys(record: UnknownRecord, allowed: readonly string[], path: string) {
  for (const key of Object.keys(record)) {
    if (!allowed.includes(key)) fail(`${path}.${key}`, 'is not allowed by this body schema')
  }
}

function parseCanonicalSource(value: unknown, path: string): CanonicalSourceAnchor | null {
  if (value === undefined || value === null) return null
  const source = asRecord(value, path)
  assertOnlyKeys(source, ['document_version_id', 'canonical_chunk_id', 'index_version_id'], path)
  const indexVersion = source.index_version_id
  return {
    document_version_id: asPositiveInt(source.document_version_id, `${path}.document_version_id`),
    canonical_chunk_id: asPositiveInt(source.canonical_chunk_id, `${path}.canonical_chunk_id`),
    index_version_id: indexVersion === undefined || indexVersion === null
      ? null
      : asPositiveInt(indexVersion, `${path}.index_version_id`),
  }
}

function asHash(value: unknown, path: string): string {
  const hash = asString(value, path, 64)
  if (!/^[0-9a-fA-F]{64}$/.test(hash)) fail(path, 'must be a SHA-256 hex digest')
  return hash
}

function asBlockId(value: unknown, path: string): string {
  const blockId = asString(value, path, 64)
  if (blockId.length < 3) {
    fail(path, 'must be at least 3 characters')
  }
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(blockId)) {
    fail(path, 'must be a stable lower-case block id')
  }
  return blockId
}

function parseRevisionRef(value: unknown, path: string): BlockRevisionRef | null {
  if (value === undefined || value === null) return null
  const ref = asRecord(value, path)
  assertOnlyKeys(ref, ['block_id', 'revision_hash'], path)
  return {
    block_id: asBlockId(ref.block_id, `${path}.block_id`),
    revision_hash: asHash(ref.revision_hash, `${path}.revision_hash`),
  }
}

function parseFormalGateRefs(value: unknown, path: string): FormalGateRef[] {
  if (value === undefined) return []
  if (!Array.isArray(value)) fail(path, 'must be an array')
  const seenGates = new Set<string>()
  const seenArtifactIds = new Set<number>()
  return value.map((item, index) => {
    const itemPath = `${path}[${index}]`
    const ref = asRecord(item, itemPath)
    assertOnlyKeys(ref, ['gate', 'status', 'artifact_id', 'artifact_hash', 'session_id'], itemPath)
    const gate = asString(ref.gate, `${itemPath}.gate`, 64)
    if (seenGates.has(gate)) fail(`${itemPath}.gate`, 'must not duplicate a gate')
    seenGates.add(gate)
    const artifactId = ref.artifact_id === undefined || ref.artifact_id === null
      ? null
      : asPositiveInt(ref.artifact_id, `${itemPath}.artifact_id`)
    if (artifactId !== null) {
      if (seenArtifactIds.has(artifactId)) fail(`${itemPath}.artifact_id`, 'must not be reused across gates')
      seenArtifactIds.add(artifactId)
    }
    return {
      gate,
      status: asEnum(ref.status, FORMAL_GATE_STATUSES, `${itemPath}.status`),
      artifact_id: artifactId,
      artifact_hash: ref.artifact_hash === undefined || ref.artifact_hash === null
        ? null
        : asHash(ref.artifact_hash, `${itemPath}.artifact_hash`),
      session_id: asNullableString(ref.session_id, `${itemPath}.session_id`, 128),
    }
  })
}

function parseBody(type: BlockType, value: unknown, legacy: boolean, path: string): TypedContentBlock['body'] {
  const body = asRecord(value, path)
  const bodyType = asString(body.block_type, `${path}.block_type`, 64)
  if (bodyType !== type) fail(`${path}.block_type`, 'must match the enclosing block_type')

  switch (type) {
    case 'paragraph':
      assertOnlyKeys(body, ['block_type', 'text'], path)
      return { block_type: 'paragraph', text: asString(body.text, `${path}.text`, 2000) }
    case 'concept':
      assertOnlyKeys(body, ['block_type', 'text', 'key_terms'], path)
      return {
        block_type: 'concept',
        text: asString(body.text, `${path}.text`, 2000),
        key_terms: body.key_terms === undefined ? [] : asStringArray(body.key_terms, `${path}.key_terms`, { max: 8, itemMax: 60 }),
      }
    case 'example':
      assertOnlyKeys(body, ['block_type', 'text', 'title'], path)
      return {
        block_type: 'example',
        text: asString(body.text, `${path}.text`, 2000),
        title: asNullableString(body.title, `${path}.title`, 120),
      }
    case 'steps':
      assertOnlyKeys(body, ['block_type', 'steps'], path)
      return {
        block_type: 'steps',
        steps: asStringArray(body.steps, `${path}.steps`, { min: 1, max: 20, itemMax: 500 }),
      }
    case 'code':
      assertOnlyKeys(body, ['block_type', 'language', 'code', 'explanation'], path)
      return {
        block_type: 'code',
        language: asString(body.language, `${path}.language`, 60),
        code: asString(body.code, `${path}.code`, 8000),
        explanation: asNullableString(body.explanation, `${path}.explanation`, 1000),
      }
    case 'summary':
      assertOnlyKeys(body, ['block_type', 'text'], path)
      return { block_type: 'summary', text: asString(body.text, `${path}.text`, 2000) }
    case 'quiz': {
      assertOnlyKeys(body, ['block_type', 'question', 'options', 'answer_index', 'explanation'], path)
      const options = asStringArray(body.options, `${path}.options`, { min: 2, max: 8, itemMax: 500 })
      const answerIndex = body.answer_index === undefined || body.answer_index === null
        ? null
        : asNonNegativeInt(body.answer_index, `${path}.answer_index`)
      if (answerIndex !== null && answerIndex >= options.length) {
        fail(`${path}.answer_index`, 'must be within the options array')
      }
      if (!legacy && answerIndex === null) fail(`${path}.answer_index`, 'is required for a non-legacy quiz')
      return {
        block_type: 'quiz',
        question: asString(body.question, `${path}.question`, 1000),
        options,
        answer_index: answerIndex,
        explanation: asNullableString(body.explanation, `${path}.explanation`, 1000),
      }
    }
    case 'diagram':
      assertOnlyKeys(body, ['block_type', 'description', 'caption'], path)
      return {
        block_type: 'diagram',
        description: asNullableString(body.description, `${path}.description`, 1000),
        caption: asNullableString(body.caption, `${path}.caption`, 120),
      }
    case 'concept_map':
      assertOnlyKeys(body, ['block_type', 'description', 'nodes', 'edges'], path)
      return {
        block_type: 'concept_map',
        description: asNullableString(body.description, `${path}.description`, 1000),
        nodes: body.nodes === undefined ? [] : asStringArray(body.nodes, `${path}.nodes`, { max: 30, itemMax: 120 }),
        edges: body.edges === undefined ? [] : asStringArray(body.edges, `${path}.edges`, { max: 50, itemMax: 500 }),
      }
    case 'knowledge_gap':
      assertOnlyKeys(body, ['block_type', 'note', 'missing_goals'], path)
      return {
        block_type: 'knowledge_gap',
        note: asString(body.note, `${path}.note`, 1000),
        missing_goals: body.missing_goals === undefined
          ? []
          : asStringArray(body.missing_goals, `${path}.missing_goals`, { max: 10, itemMax: 120 }),
      }
  }
}

function parseKnownBlock(value: unknown, path: string): TypedContentBlock {
  const raw = asRecord(value, path)
  assertOnlyKeys(raw, BLOCK_ENVELOPE_KEYS, path)
  if (raw.schema_version !== TYPED_BLOCK_CONTRACT_VERSION) {
    fail(`${path}.schema_version`, `must equal ${TYPED_BLOCK_CONTRACT_VERSION}`)
  }
  const blockType = asEnum(raw.block_type, BLOCK_TYPES, `${path}.block_type`)
  const category = asEnum(raw.block_category, BLOCK_CATEGORIES, `${path}.block_category`)
  if (CATEGORY_BY_TYPE[blockType] !== category) {
    fail(`${path}.block_category`, 'does not match block_type')
  }
  const legacy = asBoolean(raw.legacy, `${path}.legacy`)
  const source = parseCanonicalSource(raw.canonical_source_anchor, `${path}.canonical_source_anchor`)
  const inheritsFrom = parseRevisionRef(raw.inherits_from, `${path}.inherits_from`)
  const knowledgePointKey = asNullableString(raw.knowledge_point_key, `${path}.knowledge_point_key`, 200)
  const knowledgePointId = raw.knowledge_point_id === undefined || raw.knowledge_point_id === null
    ? null
    : asPositiveInt(raw.knowledge_point_id, `${path}.knowledge_point_id`)
  const knowledgePointVersion = raw.knowledge_point_version === undefined || raw.knowledge_point_version === null
    ? null
    : asPositiveInt(raw.knowledge_point_version, `${path}.knowledge_point_version`)
  const dataScope = asEnum(raw.data_scope, DATA_SCOPES, `${path}.data_scope`)
  const executionMode = asEnum(raw.execution_mode, EXECUTION_MODES, `${path}.execution_mode`)
  const providerRole = asEnum(raw.provider_role, PROVIDER_ROLES, `${path}.provider_role`)
  const legacyFrom = asNullableString(raw.legacy_from, `${path}.legacy_from`, 200)
  const legacyProductionMode = raw.legacy_production_mode === undefined || raw.legacy_production_mode === null
    ? null
    : asEnum(raw.legacy_production_mode, LEGACY_PRODUCTION_MODES, `${path}.legacy_production_mode`)

  if (category === 'required_knowledge' && !legacy && source === null) {
    fail(`${path}.canonical_source_anchor`, 'is required for a non-legacy required knowledge block')
  }
  if ((category === 'required_knowledge' || category === 'required_assessment') && !legacy) {
    if (knowledgePointKey === null || knowledgePointId === null || knowledgePointVersion === null) {
      fail(path, 'a non-legacy required block must bind a knowledge point key, id, and version')
    }
  }
  if (category === 'optional_presentation' && !legacy && source === null && inheritsFrom === null) {
    fail(path, 'a non-legacy optional presentation block must inherit a source or an approved revision')
  }
  if (category === 'knowledge_gap' && (source !== null || inheritsFrom !== null || dataScope === 'formal')) {
    fail(path, 'a knowledge gap cannot carry a source/revision or use formal scope')
  }
  if (legacy) {
    if (legacyFrom === null || legacyProductionMode === null || source !== null || inheritsFrom !== null) {
      fail(path, 'a legacy block must carry legacy truth metadata and no canonical source/revision')
    }
    if (dataScope === 'formal') {
      fail(`${path}.data_scope`, 'a legacy block must not use formal scope')
    }
    if (executionMode === 'real_provider' && (
      providerRole !== 'generation' || legacyProductionMode !== 'unverified'
    )) {
      fail(
        `${path}.execution_mode`,
        'a legacy real_provider block must be generation with unverified provenance',
      )
    }
  } else if (legacyFrom !== null || legacyProductionMode !== null) {
    fail(path, 'a non-legacy block must not carry legacy metadata')
  }

  const body = parseBody(blockType, raw.body, legacy, `${path}.body`)
  return {
    schema_version: TYPED_BLOCK_CONTRACT_VERSION,
    block_id: asBlockId(raw.block_id, `${path}.block_id`),
    block_type: blockType,
    block_category: category,
    course_id: asPositiveInt(raw.course_id, `${path}.course_id`),
    position: asPositiveInt(raw.position, `${path}.position`),
    title: asString(raw.title, `${path}.title`, 200),
    body,
    difficulty: asEnum(raw.difficulty, DIFFICULTIES, `${path}.difficulty`),
    display_hint: asNullableString(raw.display_hint, `${path}.display_hint`, 240),
    knowledge_point_key: knowledgePointKey,
    knowledge_point_id: knowledgePointId,
    knowledge_point_version: knowledgePointVersion,
    canonical_source_anchor: source,
    inherits_from: inheritsFrom,
    knowledge_tags: raw.knowledge_tags === undefined
      ? []
      : asStringArray(raw.knowledge_tags, `${path}.knowledge_tags`, { max: 8, itemMax: 40 }),
    execution_mode: executionMode,
    provider_role: providerRole,
    data_scope: dataScope,
    formal_gate_refs: parseFormalGateRefs(raw.formal_gate_refs, `${path}.formal_gate_refs`),
    audit_status: asEnum(raw.audit_status, AUDIT_STATUSES, `${path}.audit_status`),
    validator_version: asString(raw.validator_version, `${path}.validator_version`, 200),
    stale: asBoolean(raw.stale, `${path}.stale`),
    governance_revision: asNonNegativeInt(raw.governance_revision, `${path}.governance_revision`),
    revision_hash: raw.revision_hash === undefined || raw.revision_hash === null
      ? null
      : asHash(raw.revision_hash, `${path}.revision_hash`),
    legacy,
    legacy_from: legacyFrom,
    legacy_production_mode: legacyProductionMode,
    created_at: asNullableString(raw.created_at, `${path}.created_at`, 100),
    updated_at: asNullableString(raw.updated_at, `${path}.updated_at`, 100),
  } as TypedContentBlock
}

function parseOptionalUnknownVersionBlock(value: unknown, path: string): OptionalUnknownVersionBlock {
  const raw = asRecord(value, path)
  assertOnlyKeys(raw, BLOCK_ENVELOPE_KEYS, path)
  const schemaVersion = asString(raw.schema_version, `${path}.schema_version`, 100)
  if (schemaVersion === TYPED_BLOCK_CONTRACT_VERSION) {
    fail(`${path}.schema_version`, 'v1 must use the complete v1 decoder')
  }
  const category = asEnum(raw.block_category, BLOCK_CATEGORIES, `${path}.block_category`)
  if (category !== 'optional_presentation') {
    fail(`${path}.block_category`, 'only explicit optional_presentation may degrade for an unknown schema version')
  }
  return {
    schema_version: schemaVersion,
    block_id: asBlockId(raw.block_id, `${path}.block_id`),
    block_type: asString(raw.block_type, `${path}.block_type`, 64),
    block_category: 'optional_presentation',
    course_id: asPositiveInt(raw.course_id, `${path}.course_id`),
    position: asPositiveInt(raw.position, `${path}.position`),
    title: asString(raw.title, `${path}.title`, 200),
    body: null,
    difficulty: asEnum(raw.difficulty, DIFFICULTIES, `${path}.difficulty`),
    display_hint: asNullableString(raw.display_hint, `${path}.display_hint`, 240),
    knowledge_point_key: asNullableString(raw.knowledge_point_key, `${path}.knowledge_point_key`, 200),
    knowledge_point_id: raw.knowledge_point_id === undefined || raw.knowledge_point_id === null
      ? null
      : asPositiveInt(raw.knowledge_point_id, `${path}.knowledge_point_id`),
    knowledge_point_version: raw.knowledge_point_version === undefined || raw.knowledge_point_version === null
      ? null
      : asPositiveInt(raw.knowledge_point_version, `${path}.knowledge_point_version`),
    canonical_source_anchor: parseCanonicalSource(raw.canonical_source_anchor, `${path}.canonical_source_anchor`),
    inherits_from: parseRevisionRef(raw.inherits_from, `${path}.inherits_from`),
    knowledge_tags: raw.knowledge_tags === undefined
      ? []
      : asStringArray(raw.knowledge_tags, `${path}.knowledge_tags`, { max: 8, itemMax: 40 }),
    execution_mode: asEnum(raw.execution_mode, EXECUTION_MODES, `${path}.execution_mode`),
    provider_role: asEnum(raw.provider_role, PROVIDER_ROLES, `${path}.provider_role`),
    data_scope: asEnum(raw.data_scope, DATA_SCOPES, `${path}.data_scope`),
    formal_gate_refs: parseFormalGateRefs(raw.formal_gate_refs, `${path}.formal_gate_refs`),
    audit_status: asEnum(raw.audit_status, AUDIT_STATUSES, `${path}.audit_status`),
    validator_version: asString(raw.validator_version, `${path}.validator_version`, 200),
    stale: asBoolean(raw.stale, `${path}.stale`),
    governance_revision: asNonNegativeInt(raw.governance_revision, `${path}.governance_revision`),
    revision_hash: raw.revision_hash === undefined || raw.revision_hash === null
      ? null
      : asHash(raw.revision_hash, `${path}.revision_hash`),
    legacy: asBoolean(raw.legacy, `${path}.legacy`),
    legacy_from: asNullableString(raw.legacy_from, `${path}.legacy_from`, 200),
    legacy_production_mode: raw.legacy_production_mode === undefined || raw.legacy_production_mode === null
      ? null
      : asEnum(raw.legacy_production_mode, LEGACY_PRODUCTION_MODES, `${path}.legacy_production_mode`),
    created_at: asNullableString(raw.created_at, `${path}.created_at`, 100),
    updated_at: asNullableString(raw.updated_at, `${path}.updated_at`, 100),
  }
}

function parseRenderableBlock(value: unknown, path: string): { block: RenderableContentBlock; renderState: BlockRenderState } {
  const raw = asRecord(value, path)
  const schemaVersion = asString(raw.schema_version, `${path}.schema_version`, 100)
  if (schemaVersion === TYPED_BLOCK_CONTRACT_VERSION) {
    return { block: parseKnownBlock(raw, path), renderState: 'validated' }
  }
  return { block: parseOptionalUnknownVersionBlock(raw, path), renderState: 'optional_unknown_version' }
}

export function decodeBlockProjection(
  value: unknown,
  expected?: TypedBlockRequestContext,
): BlockProjection {
  const raw = asRecord(value, 'projection')
  assertOnlyKeys(raw, PROJECTION_KEYS, 'projection')
  const parsed = parseRenderableBlock(raw.block, 'projection.block')
  if (expected && parsed.block.course_id !== expected.courseId) {
    fail('projection.block.course_id', `must equal requested course ${expected.courseId}`)
  }
  if (expected && parsed.block.data_scope !== expected.scope) {
    fail('projection.block.data_scope', `must equal requested scope ${expected.scope}`)
  }
  return {
    block: parsed.block,
    publishable: asBoolean(raw.publishable, 'projection.publishable'),
    publish_blockers: asStringArray(raw.publish_blockers, 'projection.publish_blockers', { max: 100, itemMax: 1000 }),
    render_state: parsed.renderState,
  }
}

/**
 * Runtime decoder for every inbound response. It binds the response and each
 * projection to the caller's course/scope so stale or cross-scope payloads
 * cannot become a legitimate-looking view.
 */
export function decodeContentBlocksResponse(
  value: unknown,
  expected: TypedBlockRequestContext,
): ContentBlocksResponse {
  const raw = asRecord(value, 'content-blocks response')
  assertOnlyKeys(raw, CONTENT_BLOCKS_RESPONSE_KEYS, 'content-blocks response')
  if (raw.contract_version !== CONTENT_BLOCKS_READ_CONTRACT_VERSION) {
    fail('content-blocks response.contract_version', `must equal ${CONTENT_BLOCKS_READ_CONTRACT_VERSION}`)
  }
  const courseId = asPositiveInt(raw.course_id, 'content-blocks response.course_id')
  const dataScope = asEnum(raw.data_scope, DATA_SCOPES, 'content-blocks response.data_scope')
  if (courseId !== expected.courseId) {
    fail('content-blocks response.course_id', `must equal requested course ${expected.courseId}`)
  }
  if (dataScope !== expected.scope) {
    fail('content-blocks response.data_scope', `must equal requested scope ${expected.scope}`)
  }
  if (!Array.isArray(raw.blocks)) fail('content-blocks response.blocks', 'must be an array')
  return {
    contract_version: CONTENT_BLOCKS_READ_CONTRACT_VERSION,
    course_id: courseId,
    data_scope: dataScope,
    blocks: raw.blocks.map((projection) => decodeBlockProjection(projection, expected)),
    required_goals: asStringArray(raw.required_goals, 'content-blocks response.required_goals', { max: 100, itemMax: 200 }),
    goals_covered: asBoolean(raw.goals_covered, 'content-blocks response.goals_covered'),
    goal_blockers: asStringArray(raw.goal_blockers, 'content-blocks response.goal_blockers', { max: 100, itemMax: 1000 }),
    course_publishable: asBoolean(raw.course_publishable, 'content-blocks response.course_publishable'),
    course_publish_blockers: asStringArray(
      raw.course_publish_blockers,
      'content-blocks response.course_publish_blockers',
      { max: 100, itemMax: 1000 },
    ),
  }
}

export function isValidatedTypedContentBlock(
  block: RenderableContentBlock,
): block is TypedContentBlock {
  return block.schema_version === TYPED_BLOCK_CONTRACT_VERSION
}

/** Read-only typed projection; request parameters are explicit and decoded before use. */
export async function getCourseContentBlocks(courseId: number, scope: DataScope): Promise<ContentBlocksResponse> {
  if (!Number.isInteger(courseId) || courseId <= 0) {
    throw new TypedBlockContractError('course id must be a positive integer')
  }
  const raw = await api.get<unknown>(`/courses/${courseId}/content-blocks`, { scope })
  return decodeContentBlocksResponse(raw, { courseId, scope })
}
