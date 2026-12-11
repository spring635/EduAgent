import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import GenerationSourceNotice from './GenerationSourceNotice.vue'
import type { GenerationSourceSummary, StageSourceSummary } from '@/types/generation-source'

function stageSummary(
  overrides: Partial<StageSourceSummary>
    & Pick<StageSourceSummary, 'stage_code' | 'agent_name' | 'display_name'>,
): StageSourceSummary {
  return {
    source: 'unknown',
    execution_mode: 'deterministic',
    provider: null,
    model: null,
    attempt_count: 0,
    final_attempt_count: 0,
    retry_count: 0,
    repair_count: 0,
    fallback_used: false,
    fallback_reason: null,
    partial_output: false,
    partial_recovered: false,
    output_complete: false,
    contributes_to_result: false,
    synthetic_trace: false,
    seed_family: null,
    seed_key: null,
    seed_version: null,
    origin_task_id: null,
    origin_source: null,
    origin_content_sha256: null,
    error_code: null,
    ...overrides,
  }
}

function summary(overrides: Partial<GenerationSourceSummary> = {}): GenerationSourceSummary {
  return {
    contract_version: '1.0', content_source: 'real_llm', execution_mode: 'live',
    profile_source: 'questionnaire', profile_seed_family: null, profile_seed_key: null,
    profile_seed_version: null, required_llm_stages: ['profile_diagnosis', 'planning',
      'content_generation', 'assessment', 'review', 'decision'], current_stage: 'completed',
    source_breakdown: {}, fallback_used: false, fallback_stages: [], fallback_reason: null,
    fallback_reasons: [], provider: 'openai_compatible', model: 'approved-model',
    attempt_count: 6, retry_count: 1, repair_count: 2, partial_output: true,
    partial_recovered: true, output_complete: true, seed_involved: false, seed_family: null,
    seed_key: null, seed_version: null, source_notice: null, metrics_status: 'not_measured',
    synthetic_trace: false, origin_task_id: null, origin_source: null,
    origin_content_sha256: null, error_code: null, recoverable: false,
    resource_contract_version: 'phase4.rag.v1',
    quality_gate_version: 'phase4.rag.quality.v1', ...overrides,
  }
}

describe('GenerationSourceNotice', () => {
  it('renders only the trusted server DTO for a real model result', () => {
    const wrapper = mount(GenerationSourceNotice, { props: { summary: summary() } })
    expect(wrapper.text()).toContain('真实模型生成')
    expect(wrapper.text()).toContain('openai_compatible')
    expect(wrapper.text()).toContain('approved-model')
    expect(wrapper.text()).toContain('重试 1 次')
    expect(wrapper.text()).toContain('修复 2 次')
    expect(wrapper.text()).toContain('部分输出已恢复')
    expect(wrapper.text()).toContain('REAL_LLM')
    expect(wrapper.text()).toContain('phase4.rag.v1')
    expect(wrapper.text()).toContain('phase4.rag.quality.v1')
  })

  it.each([
    ['real_llm', 'REAL_LLM'],
    ['rule_fallback', 'RULE_FALLBACK'],
    ['seed', 'SEED'],
    ['mock', 'MOCK'],
  ] as const)('distinguishes the %s source explicitly', (contentSource, label) => {
    const wrapper = mount(GenerationSourceNotice, {
      props: { summary: summary({ content_source: contentSource }) },
    })
    expect(wrapper.text()).toContain(label)
  })

  it('shows fallback reason, canonical stages, and source breakdown', () => {
    const wrapper = mount(GenerationSourceNotice, { props: { summary: summary({
      content_source: 'rule_fallback', fallback_used: true,
      fallback_reason: 'provider_disabled', fallback_reasons: ['provider_disabled'],
      fallback_stages: ['planning', 'assessment'], source_breakdown: { planning: stageSummary({
        stage_code: 'planning', agent_name: 'CoursePlanningAgent', display_name: '课程规划',
        source: 'rule_fallback', execution_mode: 'live', provider: 'fallback-provider',
        model: 'fallback-model', fallback_used: true, fallback_reason: 'provider_disabled',
        output_complete: true, contributes_to_result: true,
      }) },
    }) } })
    expect(wrapper.text()).toContain('规则回退')
    expect(wrapper.text()).toContain('provider_disabled')
    expect(wrapper.text()).toContain('planning')
    expect(wrapper.text()).toContain('assessment')
    expect(wrapper.text()).toContain('课程规划')
    expect(wrapper.text()).toContain('openai_compatible')
    expect(wrapper.get('[data-testid="stage-provider-model"]').text()).toContain('fallback-provider')
    expect(wrapper.get('[data-testid="stage-provider-model"]').text()).toContain('fallback-model')
  })

  it('keeps mixed Seed warnings visible and non-dismissible', () => {
    const wrapper = mount(GenerationSourceNotice, { props: { summary: summary({
      content_source: 'mixed', seed_involved: true, seed_family: 'eduagent-rag-profiles',
      seed_version: 'phase4-rag-v3', source_notice: '最终课程包含 Seed 演示内容',
    }) } })
    expect(wrapper.get('[data-testid="seed-warning"]').text()).toContain('phase4-rag-v3')
    expect(wrapper.find('[aria-label="关闭"]').exists()).toBe(false)
  })

  it('labels a Seed course as fixed demonstration data and never as live model generation', () => {
    const wrapper = mount(GenerationSourceNotice, { props: { summary: summary({
      content_source: 'seed', execution_mode: 'seed_fixture', seed_involved: true,
      seed_version: 'phase4-rag-v3', provider: null, model: null,
    }) } })
    expect(wrapper.text()).toContain('SEED')
    expect(wrapper.text()).toContain('phase4-rag-v3')
    expect(wrapper.text()).toContain('固定演示数据')
    expect(wrapper.text()).not.toContain('实时模型生成')
  })

  it('does not turn a Seed profile into a course Seed warning', () => {
    const wrapper = mount(GenerationSourceNotice, { props: { summary: summary({
      profile_source: 'seed', profile_seed_version: 'phase4-rag-v3',
      content_source: 'real_llm', seed_involved: false,
    }) } })
    expect(wrapper.find('[data-testid="profile-source"]').text()).toContain('Seed 画像')
    expect(wrapper.find('[data-testid="seed-warning"]').exists()).toBe(false)
  })

  it('shows non-dismissible Mock and honest unknown warnings', async () => {
    const wrapper = mount(GenerationSourceNotice, { props: { summary: summary({
      content_source: 'mock', execution_mode: 'test_double',
    }) } })
    expect(wrapper.get('[data-testid="mock-warning"]').text()).toContain('模拟')
    expect(wrapper.find('[aria-label="关闭"]').exists()).toBe(false)
    await wrapper.setProps({ summary: summary({ content_source: 'unknown' }) })
    expect(wrapper.text()).toContain('来源未验证')
    expect(wrapper.text()).toContain('openai_compatible')
    expect(wrapper.text()).toContain('approved-model')
  })

  it('makes reused task and stage execution visible instead of implying a fresh live run', () => {
    const wrapper = mount(GenerationSourceNotice, { props: { summary: summary({
      execution_mode: 'reused',
      origin_task_id: null,
      origin_source: null,
      origin_content_sha256: null,
      source_breakdown: { planning: stageSummary({
        stage_code: 'planning', agent_name: 'CoursePlanningAgent', display_name: '课程规划',
        source: 'llm', execution_mode: 'reused', output_complete: true,
        contributes_to_result: true, origin_task_id: 12, origin_source: 'real_llm',
        origin_content_sha256: 'a'.repeat(64),
      }) },
    }) } })

    expect(wrapper.get('[data-testid="reuse-warning"]').text()).toContain('复用')
    expect(wrapper.get('[data-testid="stage-execution-mode"]').text()).toContain('复用')
    expect(wrapper.get('[data-testid="stage-origin"]').text()).toContain('任务 12')
    expect(wrapper.get('[data-testid="stage-origin"]').text()).toContain('real_llm')
  })
})
