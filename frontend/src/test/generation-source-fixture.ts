import type { GenerationSourceSummary } from '@/types/generation-source'

export function generationSourceFixture(
  overrides: Partial<GenerationSourceSummary> = {},
): GenerationSourceSummary {
  return {
    contract_version: '1.0', content_source: 'real_llm', execution_mode: 'live',
    profile_source: 'questionnaire', profile_seed_family: null, profile_seed_key: null,
    profile_seed_version: null, required_llm_stages: ['planning'], current_stage: 'completed',
    source_breakdown: {}, fallback_used: false, fallback_stages: [], fallback_reason: null,
    fallback_reasons: [], provider: 'approved-provider', model: 'approved-model',
    attempt_count: 1, retry_count: 0, repair_count: 0, partial_output: false,
    partial_recovered: false, output_complete: true, seed_involved: false, seed_family: null,
    seed_key: null, seed_version: null, source_notice: null, metrics_status: 'not_measured',
    synthetic_trace: false, origin_task_id: null, origin_source: null,
    origin_content_sha256: null, error_code: null, recoverable: false,
    resource_contract_version: null, quality_gate_version: null, ...overrides,
  }
}
