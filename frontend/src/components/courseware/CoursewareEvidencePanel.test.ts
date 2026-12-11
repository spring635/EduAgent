import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import type {
  CoursewareEvidenceCitation,
  CoursewareEvidenceOverlay,
  CoursewareEvidenceStatus,
} from '@/api/course'
import CoursewareEvidencePanel from './CoursewareEvidencePanel.vue'

function citation(
  overrides: Partial<CoursewareEvidenceCitation> = {},
): CoursewareEvidenceCitation {
  return {
    chunk_id: 'knowledge://rag-guide/chunk-001',
    chunk_version: 'a'.repeat(64),
    document_title: 'RAG 工程实践指南',
    heading: '检索结果如何进入生成请求',
    heading_path: ['RAG 工程实践指南', '检索链路'],
    source_path: 'rag/rag-engineering-guide.md',
    excerpt: '检索到的知识片段应作为显式上下文进入模型请求。',
    parser_version: 'markdown-parser.v1',
    source_version: '2026-07-18',
    content_sha256: 'b'.repeat(64),
    verification_status: 'verified',
    ...overrides,
  }
}

function partialOverlay(): CoursewareEvidenceOverlay {
  return {
    contract_version: 'phase5.courseware-evidence.v1',
    status: 'partially_supported',
    slides: [
      {
        slide_id: 'courseware-slide-01',
        status: 'partially_supported',
        citations: [citation()],
        missing_points: ['说明未命中知识时的处理方式'],
      },
    ],
    missing_points: ['说明未命中知识时的处理方式'],
  }
}

describe('CoursewareEvidencePanel', () => {
  it('shows only canonical verified citation fields and current-slide missing points', () => {
    const wrapper = mount(CoursewareEvidencePanel, {
      props: {
        evidence: partialOverlay(),
        slideId: 'courseware-slide-01',
      },
    })

    expect(wrapper.get('[data-testid="courseware-evidence-slide-status"]').text()).toBe(
      '部分依据待补充',
    )
    expect(wrapper.text()).toContain('RAG 工程实践指南')
    expect(wrapper.text()).toContain('检索结果如何进入生成请求')
    expect(wrapper.text()).toContain('检索到的知识片段应作为显式上下文进入模型请求。')
    expect(wrapper.text()).toContain('rag/rag-engineering-guide.md')
    expect(wrapper.text()).toContain('说明未命中知识时的处理方式')
    expect(wrapper.text()).not.toContain('knowledge://rag-guide/chunk-001')
    expect(wrapper.text()).not.toContain('markdown-parser.v1')
    expect(wrapper.text()).not.toContain('2026-07-18')
    expect(wrapper.text()).not.toContain('a'.repeat(64))
    expect(wrapper.text()).not.toContain('b'.repeat(64))
  })

  it('matches evidence by exact slide id and never borrows another slide source', () => {
    const wrapper = mount(CoursewareEvidencePanel, {
      props: {
        evidence: partialOverlay(),
        slideId: 'courseware-slide-02',
      },
    })

    expect(wrapper.get('[data-testid="courseware-evidence-slide-status"]').text()).toBe(
      '本页暂无证据',
    )
    expect(wrapper.text()).toContain('当前页没有精确匹配到可展示的证据记录。')
    expect(wrapper.text()).not.toContain('RAG 工程实践指南')
    expect(wrapper.text()).not.toContain('说明未命中知识时的处理方式')
  })

  it('filters any citation that is not canonically verified', () => {
    const unsafeOverlay = partialOverlay() as unknown as {
      slides: Array<{ citations: Array<Record<string, unknown>> }>
    }
    unsafeOverlay.slides[0].citations[0].verification_status = 'unverified'

    const wrapper = mount(CoursewareEvidencePanel, {
      props: {
        evidence: unsafeOverlay as unknown as CoursewareEvidenceOverlay,
        slideId: 'courseware-slide-01',
      },
    })

    expect(wrapper.find('[data-testid="courseware-evidence-citation"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('检索到的知识片段应作为显式上下文进入模型请求。')
  })

  it.each<[CoursewareEvidenceStatus, string]>([
    ['not_available', '本页暂无证据'],
    ['unverified', '证据尚未核验'],
    ['isolated', '历史证据已隔离'],
    ['tampered', '证据完整性异常'],
    ['missing', '证据记录缺失'],
  ])('fails closed for %s without rendering embedded evidence data', (status, label) => {
    const malformedOverlay = {
      ...partialOverlay(),
      status,
    } as CoursewareEvidenceOverlay
    const wrapper = mount(CoursewareEvidencePanel, {
      props: {
        evidence: malformedOverlay,
        slideId: 'courseware-slide-01',
      },
    })

    expect(wrapper.get('[data-testid="courseware-evidence-slide-status"]').text()).toBe(label)
    expect(wrapper.text()).not.toContain('RAG 工程实践指南')
    expect(wrapper.text()).not.toContain('检索到的知识片段应作为显式上下文进入模型请求。')
    expect(wrapper.text()).not.toContain('说明未命中知识时的处理方式')
  })
})
