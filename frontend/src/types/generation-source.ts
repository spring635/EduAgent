export type GenerationStageCode =
  | 'target_recognition'
  | 'profile_diagnosis'
  | 'retrieval'
  | 'planning'
  | 'content_generation'
  | 'assessment'
  | 'review'
  | 'decision'
  | 'correction'
  | 'completed'
  | 'failed'
  | 'cancelled'

export type GenerationContentSource =
  | 'real_llm'
  | 'mixed'
  | 'rule_fallback'
  | 'seed'
  | 'mock'
  | 'unknown'

export type GenerationExecutionMode =
  | 'live'
  | 'seed_fixture'
  | 'test_double'
  | 'reused'
  | 'deterministic'

export type GenerationProfileSource = 'questionnaire' | 'diagnosed' | 'seed' | 'unknown'

export type GenerationFailureCategory =
  | 'provider'
  | 'contract'
  | 'quality'
  | 'evidence'
  | 'budget'
  | 'cancelled'
  | 'internal'

export type GenerationFailureStageCode =
  | GenerationStageCode
  | 'package_build'
  | 'quality_gate'
  | 'persistence'
  | 'unknown'

export type GenerationFailureRecommendedAction =
  | 'edit_goal'
  | 'retry_later'
  | 'review_sources'
  | 'contact_admin'
  | 'none'

/** Code-only terminal receipt; it intentionally never carries Provider output or prompts. */
export interface GenerationFailurePublicV1 {
  contract_version: 'generation.failure.v1'
  category: GenerationFailureCategory
  stage_code: GenerationFailureStageCode
  reason_code: string
  retryable: boolean
  recommended_action: GenerationFailureRecommendedAction
  fallback_used: boolean
  quality_reason_codes: string[]
  rollback_completed: boolean
  artifacts_persisted: boolean
}

export interface StageSourceSummary {
  stage_code: GenerationStageCode
  agent_name: string
  display_name: string
  source: 'llm' | 'deterministic' | 'rule_fallback' | 'seed' | 'mock' | 'unknown'
  execution_mode: GenerationExecutionMode
  provider: string | null
  model: string | null
  attempt_count: number
  final_attempt_count: number
  retry_count: number
  repair_count: number
  fallback_used: boolean
  fallback_reason: string | null
  partial_output: boolean
  partial_recovered: boolean
  output_complete: boolean
  contributes_to_result: boolean
  synthetic_trace: boolean
  seed_family: string | null
  seed_key: string | null
  seed_version: string | null
  origin_task_id: number | null
  origin_source: GenerationContentSource | null
  origin_content_sha256: string | null
  error_code: string | null
}

export interface GenerationSourceSummary {
  contract_version: '1.0'
  content_source: GenerationContentSource
  execution_mode: GenerationExecutionMode
  profile_source: GenerationProfileSource
  profile_seed_family: string | null
  profile_seed_key: string | null
  profile_seed_version: string | null
  required_llm_stages: GenerationStageCode[]
  current_stage: GenerationStageCode
  source_breakdown: Partial<Record<GenerationStageCode, StageSourceSummary>>
  fallback_used: boolean
  fallback_stages: GenerationStageCode[]
  fallback_reason: string | null
  fallback_reasons: string[]
  provider: string | null
  model: string | null
  attempt_count: number
  retry_count: number
  repair_count: number
  partial_output: boolean
  partial_recovered: boolean
  output_complete: boolean
  seed_involved: boolean
  seed_family: string | null
  seed_key: string | null
  seed_version: string | null
  source_notice: string | null
  metrics_status: 'measured' | 'not_measured' | 'unavailable'
  synthetic_trace: boolean
  origin_task_id: number | null
  origin_source: GenerationContentSource | null
  origin_content_sha256: string | null
  error_code: string | null
  recoverable: boolean
  resource_contract_version: 'phase4.rag.v1' | null
  quality_gate_version: 'phase4.rag.quality.v1' | null
}
