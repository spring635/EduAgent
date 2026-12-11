import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import type {
  CoursewareDeck,
  CoursewareEvidenceOverlay,
  CoursewareSlide,
} from '@/api/course'
import CoursewarePlayer from './CoursewarePlayer.vue'
import coursewarePlayerSource from './CoursewarePlayer.vue?raw'

function slide(index: number): CoursewareSlide {
  return {
    slide_id: `courseware-slide-${String(index).padStart(2, '0')}`,
    slide_no: index,
    teaching_objective: `完成第 ${index} 页的教学目的`,
    title: index === 1 ? '课程封面' : `课堂页 ${index}`,
    subtitle: '结构化 RAG 课堂课件',
    key_points: ['先检索', '再生成'],
    example: index === 1 ? '课堂例子' : null,
    speaker_notes: `第 ${index} 页讲者备注`,
    layout_hint: index === 1 ? 'cover' : index === 14 ? 'summary' : 'concept',
    knowledge_tags: ['rag_overview'],
    citations: [],
    difficulty_marker: 'foundational',
  }
}

function deck(overrides: Partial<CoursewareDeck> = {}): CoursewareDeck {
  return {
    contract_version: 'phase5.courseware.v1',
    learner_profile_id: 'backend_developer',
    title: '后端开发者 RAG 课堂课件',
    generation_source: 'rule_transform',
    upstream_resource_source: 'rule_fallback',
    fallback_used: false,
    evidence_chain_status: 'not_enabled',
    slides: Array.from({ length: 14 }, (_, index) => slide(index + 1)),
    ...overrides,
  }
}

function evidence(): CoursewareEvidenceOverlay {
  return {
    contract_version: 'phase5.courseware-evidence.v1',
    status: 'partially_supported',
    slides: [
      {
        slide_id: 'courseware-slide-01',
        status: 'supported',
        citations: [
          {
            chunk_id: 'knowledge://rag-guide/chunk-001',
            chunk_version: 'a'.repeat(64),
            document_title: 'RAG 工程实践指南',
            heading: '检索链路',
            heading_path: ['RAG 工程实践指南', '检索链路'],
            source_path: 'rag/rag-engineering-guide.md',
            excerpt: '当前页使用的已核验知识片段。',
            parser_version: 'markdown-parser.v1',
            source_version: '2026-07-18',
            content_sha256: 'b'.repeat(64),
            verification_status: 'verified',
          },
        ],
        missing_points: [],
      },
      {
        slide_id: 'courseware-slide-02',
        status: 'knowledge_insufficient',
        citations: [],
        missing_points: ['第二页仍需补充依据'],
      },
    ],
    missing_points: ['第二页仍需补充依据'],
  }
}

describe('CoursewarePlayer', () => {
  it('navigates slides, emits changes, and shows speaker notes on demand', async () => {
    const wrapper = mount(CoursewarePlayer, { props: { deck: deck() } })

    expect(wrapper.text()).toContain('1 / 14')
    expect(wrapper.text()).toContain('知识证据链未启用')
    expect(wrapper.text()).toContain('基于规则教学转换')
    expect(wrapper.text()).not.toContain('暂无引用')
    expect(wrapper.text()).not.toContain('第 1 页讲者备注')

    const previous = wrapper.get('[data-testid="courseware-prev"]')
    const next = wrapper.get('[data-testid="courseware-next"]')
    expect(previous.attributes('disabled')).toBeDefined()

    await next.trigger('click')
    expect(wrapper.text()).toContain('2 / 14')
    expect(wrapper.emitted('change')?.[0]).toEqual([2])

    await wrapper.get('[data-testid="courseware-notes-toggle"]').trigger('click')
    expect(wrapper.text()).toContain('第 2 页讲者备注')
  })

  it('uses honest labels for each generation source and visible fallback state', () => {
    const sourceCases: Array<[CoursewareDeck['generation_source'], string]> = [
      ['seed', '固定演示数据，不代表实时模型生成'],
      ['rule_transform', '基于规则教学转换'],
      ['derived_from_course', '基于已生成课程资源转换'],
      ['fallback', '当前为回退内容'],
      ['real_llm_generated', '模型直接生成课件'],
    ]

    for (const [generationSource, label] of sourceCases) {
      const wrapper = mount(CoursewarePlayer, {
        props: {
          deck: deck({
            generation_source: generationSource,
            fallback_used: generationSource === 'fallback',
          }),
        },
      })
      expect(wrapper.text()).toContain(label)
      expect(wrapper.get('[data-testid="courseware-source"]').classes()).toContain(
        `courseware-player__source--${generationSource}`,
      )
      if (generationSource === 'fallback') {
        expect(wrapper.text()).toContain('已使用回退课件')
      }
    }
  })

  it('uses the sibling overlay as the only evidence authority while navigating', async () => {
    const strictDeck = deck()
    strictDeck.slides[0].citations = ['Deck 内非权威引用']
    const wrapper = mount(CoursewarePlayer, {
      props: {
        deck: strictDeck,
        evidence: evidence(),
      },
    })

    expect(wrapper.get('[data-testid="courseware-evidence-summary"]').text()).toBe(
      '证据链：部分依据待补充',
    )
    expect(wrapper.text()).toContain('当前页使用的已核验知识片段。')
    expect(wrapper.text()).not.toContain('Deck 内非权威引用')
    expect(wrapper.text()).not.toContain('知识证据链未启用')

    await wrapper.get('[data-testid="courseware-next"]').trigger('click')

    expect(wrapper.text()).toContain('知识依据不足')
    expect(wrapper.text()).toContain('第二页仍需补充依据')
    expect(wrapper.text()).not.toContain('当前页使用的已核验知识片段。')
  })

  it('constrains the desktop player so controls remain in the first viewport', () => {
    expect(coursewarePlayerSource).toContain('width: min(100%, 860px);')
    expect(coursewarePlayerSource).toContain('margin-inline: auto;')
  })
})
