import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import SlideThumbnail from './SlideThumbnail.vue'
import type { CourseSlide, CoursewareSlide } from '@/api/course'

function makeLegacySlide(overrides: Partial<CourseSlide> = {}): CourseSlide {
  return {
    slide_no: 3,
    title: 'RAG 流程',
    content_html: '<section><h2>RAG 流程</h2><ul><li>要点一</li><li>要点二</li></ul></section>',
    content_md: '',
    layout_type: 'content',
    used_chunk_ids: [],
    ...overrides,
  } as CourseSlide
}

function makeStructuredSlide(overrides: Partial<CoursewareSlide> = {}): CoursewareSlide {
  return {
    slide_id: 'slide-3',
    slide_no: 3,
    teaching_objective: '理解 RAG 流程',
    title: 'RAG 流程',
    subtitle: '',
    key_points: ['要点一', '要点二'],
    example: null,
    speaker_notes: '',
    layout_hint: 'concept',
    knowledge_tags: [],
    citations: [],
    difficulty_marker: 'foundational',
    ...overrides,
  }
}

describe('SlideThumbnail', () => {
  it('renders the real legacy template for legacy variant', () => {
    const wrapper = mount(SlideThumbnail, {
      props: { variant: 'legacy', slide: makeLegacySlide() },
    })
    // 缩略图复用观看画布的模板组件：标题与要点与真实幻灯片一致
    expect(wrapper.find('h2.rv-slide__heading').text()).toBe('RAG 流程')
    expect(wrapper.findAll('.rv-slide__points li')).toHaveLength(2)
  })

  it('renders the real structured template for structured variant', () => {
    const wrapper = mount(SlideThumbnail, {
      props: { variant: 'structured', slide: makeStructuredSlide() },
    })
    expect(wrapper.find('h2.rv-slide__heading').text()).toBe('RAG 流程')
    expect(wrapper.findAll('.rv-slide__points li')).toHaveLength(2)
  })

  it('scales a 960x540 design canvas into a 240x135 (16:9) viewport', () => {
    const wrapper = mount(SlideThumbnail, {
      props: { variant: 'legacy', slide: makeLegacySlide() },
    })
    const viewport = wrapper.get('.slide-thumbnail').element as HTMLElement
    expect(viewport.className).toContain('slide-thumbnail')
    const design = wrapper.get('.slide-thumbnail__design')
    expect(design.attributes('style')).toContain('scale(0.25)')
  })

  it('never shows creator metadata lines in the thumbnail', () => {
    const slide = makeLegacySlide({
      content_html:
        '<section><h2>标题</h2><ul><li>要点</li></ul>'
        + '<p><strong>视觉提示：</strong>用流程图呈现。</p>'
        + '<p><strong>讲者备注：</strong>本页对应讲义小节。</p></section>',
    })
    const wrapper = mount(SlideThumbnail, {
      props: { variant: 'legacy', slide },
    })
    expect(wrapper.text()).not.toContain('视觉提示')
    expect(wrapper.text()).not.toContain('讲者备注')
    expect(wrapper.text()).toContain('要点')
  })
})
