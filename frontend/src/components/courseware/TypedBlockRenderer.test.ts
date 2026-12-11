/**
 * Stage 9 Typed Block 渲染器测试（降级分支与转义为安全敏感路径）。
 *
 * 适配最终冻结合同：body 为判别联合（含 block_type 判别字段）；
 * 生产方式/legacy 真值标签与 Seed/Mock/Fallback 显著提示。
 */
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import TypedBlockRenderer from './TypedBlockRenderer.vue'
import type { BlockProjection } from '@/api/typedBlock'

function makeProjection(
  blockOverrides: Record<string, unknown> = {},
  projectionOverrides: Partial<BlockProjection> = {},
): BlockProjection {
  return {
    block: {
      schema_version: 'typed.block.v1',
      block_id: 'rag-concept-01',
      block_type: 'concept',
      block_category: 'required_knowledge',
      course_id: 1,
      position: 1,
      title: 'RAG 概念',
      body: { block_type: 'concept', text: '检索与生成结合。' },
      difficulty: 'foundational',
      knowledge_point_key: 'rag:rag_concept',
      knowledge_point_id: 1,
      knowledge_point_version: 1,
      canonical_source_anchor: { document_version_id: 1, canonical_chunk_id: 2 },
      execution_mode: 'real_provider',
      provider_role: 'generation',
      data_scope: 'formal',
      audit_status: 'passed',
      validator_version: 'typed.block.v1.validator.3',
      governance_revision: 0,
      stale: false,
      legacy: false,
      ...blockOverrides,
    },
    publishable: true,
    publish_blockers: [],
    ...projectionOverrides,
  }
}

describe('TypedBlockRenderer', () => {
  it('renders known required_knowledge block content', () => {
    const wrapper = mount(TypedBlockRenderer, {
      props: { projection: makeProjection() },
    })
    expect(wrapper.text()).toContain('RAG 概念')
    expect(wrapper.text()).toContain('检索与生成结合。')
    expect(wrapper.find('[data-testid="typed-block-unknown-version"]').exists()).toBe(false)
  })

  it('degrades unknown version on required block', () => {
    const wrapper = mount(TypedBlockRenderer, {
      props: {
        projection: makeProjection({ schema_version: 'typed.block.v99' }),
      },
    })
    expect(wrapper.text()).toContain('内容不可用')
  })

  it('degrades unknown version on optional presentation block', () => {
    const wrapper = mount(TypedBlockRenderer, {
      props: {
        projection: makeProjection({
          schema_version: 'typed.block.v99',
          block_category: 'optional_presentation',
          block_type: 'diagram',
        }),
      },
    })
    expect(wrapper.text()).toContain('安全降级')
  })

  it('fails closed instead of rendering a malformed v1 body as an empty block', () => {
    const wrapper = mount(TypedBlockRenderer, {
      props: {
        projection: makeProjection({
          body: { block_type: 'concept', text: null },
        }) as unknown as BlockProjection,
      },
    })

    expect(wrapper.text()).toContain('内容不可用')
    expect(wrapper.find('[data-testid="typed-block-empty"]').exists()).toBe(false)
  })

  it('uses semantic markup for steps, code, and quiz bodies', () => {
    const steps = mount(TypedBlockRenderer, {
      props: {
        projection: makeProjection({
          block_type: 'steps',
          body: { block_type: 'steps', steps: ['Index', 'Retrieve'] },
        }),
      },
    })
    const code = mount(TypedBlockRenderer, {
      props: {
        projection: makeProjection({
          block_type: 'code',
          body: { block_type: 'code', language: 'python', code: 'print(1)', explanation: 'Run it' },
        }),
      },
    })
    const quiz = mount(TypedBlockRenderer, {
      props: {
        projection: makeProjection({
          block_type: 'quiz',
          block_category: 'required_assessment',
          body: {
            block_type: 'quiz', question: 'What is R?', options: ['Retrieval', 'Random'], answer_index: 0,
          },
        }),
      },
    })

    expect(steps.find('ol').exists()).toBe(true)
    expect(steps.findAll('ol > li')).toHaveLength(2)
    expect(code.find('figure pre code').text()).toBe('print(1)')
    expect(code.find('figure figcaption').text()).toContain('python')
    expect(quiz.find('[role="group"]').attributes('aria-label')).toContain('Quiz')
    expect(quiz.findAll('ol > li')).toHaveLength(2)
  })

  it('shows legacy badge and publish gate for legacy projection', () => {
    const wrapper = mount(TypedBlockRenderer, {
      props: {
        projection: makeProjection(
          {
            legacy: true,
            legacy_from: 'phase5.courseware.v1',
            audit_status: 'warning',
            data_scope: 'demo',
            execution_mode: 'unknown',
            legacy_production_mode: 'legacy_unknown',
            canonical_source_anchor: null,
          },
          { publishable: false, publish_blockers: ['legacy projection must not be published'] },
        ),
      },
    })
    expect(wrapper.text()).toContain('legacy:phase5.courseware.v1')
    expect(wrapper.find('[data-testid^="typed-block-gate-"]').text()).toContain(
      '不可发布为正式内容',
    )
  })

  it('shows prominent non-real production warning for seed content', () => {
    const wrapper = mount(TypedBlockRenderer, {
      props: {
        projection: makeProjection({
          execution_mode: 'seed',
          data_scope: 'demo',
        }),
      },
    })
    expect(wrapper.find('[data-testid="typed-block-nonreal-mode"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Seed 数据')
  })

  it('shows production mode badge (unknown for legacy without evidence)', () => {
    const wrapper = mount(TypedBlockRenderer, {
      props: {
        projection: makeProjection({
          legacy: true,
          legacy_from: 'phase5.courseware.v1',
          data_scope: 'demo',
          execution_mode: 'unknown',
          legacy_production_mode: 'legacy_unknown',
          canonical_source_anchor: null,
        }),
      },
    })
    expect(wrapper.find('[data-testid="typed-block-mode-rag-concept-01"]').text()).toContain(
      '生产方式未知',
    )
    expect(wrapper.find('[data-testid="typed-block-legacy-mode"]').text()).toContain(
      '生产方式无法证明',
    )
  })

  it('escapes body text (no v-html)', () => {
    const wrapper = mount(TypedBlockRenderer, {
      props: {
        projection: makeProjection({
          body: { block_type: 'concept', text: '<img src=x onerror=alert(1)>' },
        }),
      },
    })
    expect(wrapper.html()).not.toContain('<img')
    expect(wrapper.text()).toContain('<img src=x onerror=alert(1)>')
  })
})
