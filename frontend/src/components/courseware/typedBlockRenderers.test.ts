/**
 * Stage 9 Typed Block renderer registry 测试（整改：per-block_type 类型化渲染）。
 */
import { describe, expect, it } from 'vitest'

import type { TypedContentBlock } from '@/api/typedBlock'
import { renderBlockBody } from './typedBlockRenderers'

function makeBlock(block_type: TypedContentBlock['block_type'], body: unknown): TypedContentBlock {
  return {
    schema_version: 'typed.block.v1',
    block_id: 'test-block',
    block_type,
    block_category:
      block_type === 'quiz'
        ? 'required_assessment'
        : block_type === 'diagram' || block_type === 'concept_map'
          ? 'optional_presentation'
          : block_type === 'knowledge_gap'
            ? 'knowledge_gap'
            : 'required_knowledge',
    course_id: 1,
    position: 1,
    title: 't',
    body: body as never,
    difficulty: 'foundational',
    execution_mode: 'real_provider',
    provider_role: 'none',
    data_scope: 'demo',
    audit_status: 'passed',
    validator_version: 'typed.block.v1.validator.3',
    governance_revision: 0,
    stale: false,
    legacy: false,
  }
}

describe('typedBlockRenderers', () => {
  it('renders concept body via key_terms', () => {
    const lines = renderBlockBody(
      makeBlock('concept', { text: 'RAG 概念', key_terms: ['检索', '生成'] }),
    )
    expect(lines[0]).toBe('RAG 概念')
    expect(lines[1]).toContain('关键术语')
  })

  it('renders steps with numbering', () => {
    const lines = renderBlockBody(makeBlock('steps', { steps: ['建索引', '检索'] }))
    expect(lines).toEqual(['1. 建索引', '2. 检索'])
  })

  it('renders quiz options with letters and answer', () => {
    const lines = renderBlockBody(
      makeBlock('quiz', {
        question: 'R 代表？',
        options: ['Retrieval', 'Random'],
        answer_index: 0,
      }),
    )
    expect(lines[0]).toBe('R 代表？')
    expect(lines[1]).toBe('A. Retrieval')
    expect(lines[2]).toBe('B. Random')
    expect(lines[3]).toBe('答案：A')
  })

  it('does not render answer line when quiz answer unknown (legacy)', () => {
    const lines = renderBlockBody(
      makeBlock('quiz', {
        question: 'R 代表？',
        options: ['Retrieval', 'Random'],
        answer_index: null,
      }),
    )
    expect(lines.some((l) => l.startsWith('答案'))).toBe(false)
  })

  it('renders knowledge_gap note and missing goals', () => {
    const lines = renderBlockBody(
      makeBlock('knowledge_gap', { note: '资料不足', missing_goals: ['rag:routing'] }),
    )
    expect(lines[0]).toBe('资料不足')
    expect(lines[1]).toContain('rag:routing')
  })

  it('renders code with language and body', () => {
    const lines = renderBlockBody(
      makeBlock('code', { language: 'python', code: 'print(1)', explanation: '输出' }),
    )
    expect(lines.some((l) => l.includes('python'))).toBe(true)
    expect(lines.some((l) => l.includes('print(1)'))).toBe(true)
  })
})
