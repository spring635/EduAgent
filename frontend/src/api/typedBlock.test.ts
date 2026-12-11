import { describe, expect, it } from 'vitest'

import {
  decodeContentBlocksResponse,
  TypedBlockContractError,
} from './typedBlock'

function block(overrides: Record<string, unknown> = {}) {
  return {
    schema_version: 'typed.block.v1',
    block_id: 'rag-concept-01',
    block_type: 'concept',
    block_category: 'required_knowledge',
    course_id: 7,
    position: 1,
    title: 'RAG concept',
    body: { block_type: 'concept', text: 'Retrieval and generation', key_terms: ['retrieval'] },
    difficulty: 'foundational',
    knowledge_point_key: 'rag:concept',
    knowledge_point_id: 1,
    knowledge_point_version: 1,
    canonical_source_anchor: { document_version_id: 1, canonical_chunk_id: 1 },
    inherits_from: null,
    knowledge_tags: ['rag'],
    execution_mode: 'real_provider',
    provider_role: 'generation',
    data_scope: 'formal',
    formal_gate_refs: [],
    audit_status: 'passed',
    validator_version: 'typed.block.v1.validator.3',
    stale: false,
    governance_revision: 0,
    revision_hash: null,
    legacy: false,
    legacy_from: null,
    legacy_production_mode: null,
    created_at: null,
    updated_at: null,
    ...overrides,
  }
}

function response(overrides: Record<string, unknown> = {}) {
  return {
    contract_version: 'typed.block.read.v1',
    course_id: 7,
    data_scope: 'formal',
    blocks: [
      {
        block: block(),
        publishable: true,
        publish_blockers: [],
      },
    ],
    required_goals: ['rag:concept'],
    goals_covered: true,
    goal_blockers: [],
    course_publishable: true,
    course_publish_blockers: [],
    ...overrides,
  }
}

describe('Typed Block runtime decoder', () => {
  it('accepts a complete v1 response only for the requested course and scope', () => {
    const decoded = decodeContentBlocksResponse(response(), { courseId: 7, scope: 'formal' })

    expect(decoded.course_id).toBe(7)
    expect(decoded.data_scope).toBe('formal')
    expect(decoded.blocks[0]?.render_state).toBe('validated')
  })

  it.each([
    ['course id', response({ course_id: 8 })],
    ['scope', response({ data_scope: 'demo' })],
  ])('rejects a response with a mismatched %s', (_label, raw) => {
    expect(() => decodeContentBlocksResponse(raw, { courseId: 7, scope: 'formal' })).toThrow(TypedBlockContractError)
  })

  it.each([
    ['unknown category', block({ block_category: 'future_category' })],
    ['unknown v1 type', block({ block_type: 'future_type' })],
    ['short block identity', block({ block_id: 'x' })],
    ['unknown top-level block field', block({ future_render_flag: true })],
    ['mismatched discriminant', block({ body: { block_type: 'paragraph', text: 'wrong body' } })],
    ['malformed steps body', block({ block_type: 'steps', body: { block_type: 'steps', steps: 'not an array' } })],
    ['malformed quiz answer', block({
      block_type: 'quiz',
      block_category: 'required_assessment',
      body: { block_type: 'quiz', question: 'Which?', options: ['A', 'B'], answer_index: 3 },
    })],
  ])('fails closed for %s', (_label, malformedBlock) => {
    expect(() => decodeContentBlocksResponse(response({ blocks: [{
      block: malformedBlock,
      publishable: false,
      publish_blockers: ['invalid'],
    }] }), { courseId: 7, scope: 'formal' })).toThrow(TypedBlockContractError)
  })

  it('degrades only an explicit optional presentation block with an unknown schema version', () => {
    const decoded = decodeContentBlocksResponse(response({
      blocks: [{
        block: block({
          schema_version: 'typed.block.v99',
          block_id: 'future-diagram-01',
          block_type: 'future_diagram',
          block_category: 'optional_presentation',
          title: 'Future diagram',
          body: { proprietary: 'untrusted' },
        }),
        publishable: false,
        publish_blockers: ['unsupported version'],
      }],
    }), { courseId: 7, scope: 'formal' })

    expect(decoded.blocks[0]?.render_state).toBe('optional_unknown_version')
  })

  it.each([
    ['required block', block({ schema_version: 'typed.block.v99' })],
    ['knowledge gap', block({
      schema_version: 'typed.block.v99',
      block_type: 'future_gap',
      block_category: 'knowledge_gap',
    })],
    ['known schema with unknown optional type', block({
      block_type: 'future_diagram',
      block_category: 'optional_presentation',
    })],
  ])('does not downgrade %s', (_label, malformedBlock) => {
    expect(() => decodeContentBlocksResponse(response({ blocks: [{
      block: malformedBlock,
      publishable: false,
      publish_blockers: [],
    }] }), { courseId: 7, scope: 'formal' })).toThrow(TypedBlockContractError)
  })

  it('permits an unverified real-provider source label only for a non-formal legacy view', () => {
    const legacyRealProvider = block({
      block_id: 'legacy-rag-concept-01',
      canonical_source_anchor: null,
      knowledge_point_key: null,
      knowledge_point_id: null,
      knowledge_point_version: null,
      data_scope: 'demo',
      legacy: true,
      legacy_from: 'phase5.courseware.v1',
      legacy_production_mode: 'unverified',
    })

    const decoded = decodeContentBlocksResponse(response({
      data_scope: 'demo',
      blocks: [{ block: legacyRealProvider, publishable: false, publish_blockers: ['legacy'] }],
    }), { courseId: 7, scope: 'demo' })

    expect(decoded.blocks[0]?.block.execution_mode).toBe('real_provider')
  })

  it('rejects a legacy block in formal scope', () => {
    const legacyFormal = block({
      canonical_source_anchor: null,
      knowledge_point_key: null,
      knowledge_point_id: null,
      knowledge_point_version: null,
      legacy: true,
      legacy_from: 'phase5.courseware.v1',
      legacy_production_mode: 'unverified',
    })

    expect(() => decodeContentBlocksResponse(response({
      blocks: [{ block: legacyFormal, publishable: false, publish_blockers: ['legacy'] }],
    }), { courseId: 7, scope: 'formal' })).toThrow(TypedBlockContractError)
  })

  it.each([
    ['paragraph', { block_type: 'paragraph', text: '正文' }],
    ['example', { block_type: 'example', text: '示例', title: '标题' }],
    ['code', { block_type: 'code', language: 'python', code: 'print(1)' }],
    ['summary', { block_type: 'summary', text: '总结' }],
    ['diagram', { block_type: 'diagram', description: '图', caption: '图注' }],
    ['concept_map', { block_type: 'concept_map', nodes: ['a'], edges: ['a->b'] }],
  ])('decodes a valid %s body', (_type, body) => {
    const decoded = decodeContentBlocksResponse(response({
      blocks: [{
        block: block({
          block_type: _type,
          block_category: (_type === 'diagram' || _type === 'concept_map')
            ? 'optional_presentation'
            : 'required_knowledge',
          body,
        }),
        publishable: false,
        publish_blockers: [],
      }],
    }), { courseId: 7, scope: 'formal' })
    expect(decoded.blocks[0]?.render_state).toBe('validated')
  })

  it('decodes a valid knowledge_gap body (demo scope, no source)', () => {
    const decoded = decodeContentBlocksResponse(response({
      data_scope: 'demo',
      blocks: [{
        block: block({
          block_type: 'knowledge_gap',
          block_category: 'knowledge_gap',
          body: { block_type: 'knowledge_gap', note: '缺口', missing_goals: ['rag:x'] },
          canonical_source_anchor: null,
          knowledge_point_key: null,
          knowledge_point_id: null,
          knowledge_point_version: null,
          data_scope: 'demo',
        }),
        publishable: false,
        publish_blockers: ['knowledge_gap'],
      }],
    }), { courseId: 7, scope: 'demo' })
    expect(decoded.blocks[0]?.render_state).toBe('validated')
  })

  it.each([
    ['concept body extra field', block({ body: { block_type: 'concept', text: 'x', extra_flag: true } })],
    ['quiz body extra field', block({
      block_type: 'quiz',
      block_category: 'required_assessment',
      body: { block_type: 'quiz', question: 'q', options: ['A', 'B'], answer_index: 0, answer_ref: 'x' },
    })],
    ['diagram body extra field', block({
      block_type: 'diagram',
      block_category: 'optional_presentation',
      body: { block_type: 'diagram', description: 'x', animation_url: 'http://x' },
    })],
  ])('fails closed on unknown body fields (%s)', (_label, malformedBlock) => {
    expect(() => decodeContentBlocksResponse(response({ blocks: [{
      block: malformedBlock,
      publishable: false,
      publish_blockers: [],
    }] }), { courseId: 7, scope: 'formal' })).toThrow(TypedBlockContractError)
  })

  it.each([
    ['display_hint too long', block({ display_hint: 'x'.repeat(241) })],
    ['knowledge_tags too many', block({ knowledge_tags: Array.from({ length: 9 }, (_, i) => `tag${i}`) })],
    ['knowledge_tag item too long', block({ knowledge_tags: ['x'.repeat(41)] })],
    ['block id trailing hyphen', block({ block_id: 'ab-' })],
    ['block id double hyphen', block({ block_id: 'a--b' })],
    ['block id uppercase', block({ block_id: 'AB-01' })],
    ['revision hash malformed', block({ revision_hash: 'z'.repeat(64) })],
  ])('fails closed on field-level constraints (%s)', (_label, malformedBlock) => {
    expect(() => decodeContentBlocksResponse(response({ blocks: [{
      block: malformedBlock,
      publishable: false,
      publish_blockers: [],
    }] }), { courseId: 7, scope: 'formal' })).toThrow(TypedBlockContractError)
  })

  it.each([
    ['unknown gate status', block({
      formal_gate_refs: [{ gate: 'REAL_LLM', status: 'MAYBE' }],
    })],
    ['duplicate gate', block({
      formal_gate_refs: [
        { gate: 'REAL_LLM', status: 'PASS', artifact_id: 1 },
        { gate: 'REAL_LLM', status: 'PASS', artifact_id: 2 },
      ],
    })],
    ['artifact reused across gates', block({
      formal_gate_refs: [
        { gate: 'REAL_LLM', status: 'PASS', artifact_id: 3 },
        { gate: 'quality_gate', status: 'PASS', artifact_id: 3 },
      ],
    })],
    ['gate refs not an array', block({ formal_gate_refs: { gate: 'REAL_LLM' } })],
  ])('fails closed on invalid formal_gate_refs (%s)', (_label, malformedBlock) => {
    expect(() => decodeContentBlocksResponse(response({ blocks: [{
      block: malformedBlock,
      publishable: false,
      publish_blockers: [],
    }] }), { courseId: 7, scope: 'formal' })).toThrow(TypedBlockContractError)
  })

  it('rejects a non-legacy quiz without a definitive answer', () => {
    expect(() => decodeContentBlocksResponse(response({ blocks: [{
      block: block({
        block_type: 'quiz',
        block_category: 'required_assessment',
        body: { block_type: 'quiz', question: 'q', options: ['A', 'B'], answer_index: null },
      }),
      publishable: false,
      publish_blockers: [],
    }] }), { courseId: 7, scope: 'formal' })).toThrow(TypedBlockContractError)
  })

  it('permits a legacy quiz with unknown answer in demo scope', () => {
    const decoded = decodeContentBlocksResponse(response({
      data_scope: 'demo',
      blocks: [{
        block: block({
          block_id: 'legacy-quiz-01',
          block_type: 'quiz',
          block_category: 'required_assessment',
          body: { block_type: 'quiz', question: 'q', options: ['A', 'B'], answer_index: null },
          canonical_source_anchor: null,
          knowledge_point_key: null,
          knowledge_point_id: null,
          knowledge_point_version: null,
          data_scope: 'demo',
          execution_mode: 'unknown',
          legacy: true,
          legacy_from: 'phase5.courseware.v1',
          legacy_production_mode: 'legacy_unknown',
        }),
        publishable: false,
        publish_blockers: ['legacy'],
      }],
    }), { courseId: 7, scope: 'demo' })
    const quizBlock = decoded.blocks[0]?.block
    if (quizBlock?.block_type !== 'quiz' || !quizBlock.body) {
      throw new Error('expected a quiz block with a body')
    }
    expect(quizBlock.body.answer_index).toBeNull()
  })

  it('rejects a non-boolean course_publishable field', () => {
    expect(() => decodeContentBlocksResponse(response({ course_publishable: 'yes' }), {
      courseId: 7,
      scope: 'formal',
    })).toThrow(TypedBlockContractError)
  })
})
