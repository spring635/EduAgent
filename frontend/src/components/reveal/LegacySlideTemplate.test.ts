import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { nextTick } from 'vue'
import LegacySlideTemplate from './LegacySlideTemplate.vue'
import type { CourseSlide } from '@/api/course'

function makeSlide(overrides: Partial<CourseSlide> = {}): CourseSlide {
  return {
    slide_no: 1,
    title: '本节标题',
    content_html: '',
    content_md: '',
    layout_type: 'content',
    used_chunk_ids: [],
    ...overrides,
  } as CourseSlide
}

const STRUCTURED_HTML = (title: string) => `
<section>
  <h2>${title}</h2>
  <ul>
    <li>要点一：把资料按章节切片</li>
    <li>要点二：召回候选后再交给模型</li>
    <li>要点三：复述原文以验证生成结果</li>
  </ul>
  <p><strong>视觉提示：</strong>用流程图、字段示例或步骤清单呈现本页内容。</p>
  <p><strong>讲者备注：</strong>本页内容必须对应讲义中的小节，不扩展无关主题。</p>
  <p><small>来源章节：环境搭建与 RAG 基础</small></p>
</section>`

const STRUCTURED_COVER_HTML = (title: string) => `
<section>
  <h1>${title}</h1>
  <p>本课程专为零基础学习者设计，通过可视化引导、分步实践和频繁检查点。</p>
  <ul>
    <li>对RAG和知识库问答感兴趣</li>
    <li>缺乏Python编程基础和AI技术背景</li>
  </ul>
  <p><small>来源章节：课程目标</small></p>
</section>`

describe('LegacySlideTemplate', () => {
  it('renders the universal structured template with consistent layout', () => {
    const wrapper = mount(LegacySlideTemplate, {
      props: { slide: makeSlide({ slide_no: 3, title: 'RAG 流程', content_html: STRUCTURED_HTML('RAG 流程') }) },
    })
    // 标题：使用大号深色 heading，与 markdown 分支一致
    const heading = wrapper.get('h2.rv-slide__heading')
    expect(heading.text()).toBe('RAG 流程')
    // 三个要点
    const bullets = wrapper.findAll('.rv-slide__points li')
    expect(bullets).toHaveLength(3)
    expect(bullets[0].text()).toContain('要点一')
    // 视觉提示 / 讲者备注是制作者元数据，不渲染给学员；仅保留来源章节页脚
    expect(wrapper.find('.rv-slide__example--hint').exists()).toBe(false)
    expect(wrapper.find('.rv-slide__example--note').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('视觉提示')
    expect(wrapper.text()).not.toContain('讲者备注')
    const source = wrapper.find('.rv-slide__source')
    expect(source.exists()).toBe(true)
    expect(source.text()).toContain('环境搭建与 RAG 基础')
  })

  it('uses the cover template when content_html starts with <h1>', () => {
    const wrapper = mount(LegacySlideTemplate, {
      props: { slide: makeSlide({ slide_no: 1, title: '为什么需要 RAG', layout_type: 'cover', content_html: STRUCTURED_COVER_HTML('从零开始') }) },
    })
    // 标题优先使用 slide.title（数据库里的权威标题），外层呈现
    const h1 = wrapper.get('h1.rv-slide__title')
    expect(h1.text()).toBe('为什么需要 RAG')
    const coverPoints = wrapper.findAll('.rv-slide__cover-points li')
    expect(coverPoints.length).toBeGreaterThan(0)
  })

  it('falls back to the markdown branch when content_html has no structured template', () => {
    const wrapper = mount(LegacySlideTemplate, {
      props: { slide: makeSlide({ slide_no: 1, title: '课件', content_md: '副标题\n- 第一个要点\n- 第二个要点', content_html: '' }) },
    })
    const heading = wrapper.get('h2.rv-slide__heading')
    expect(heading.text()).toBe('课件')
    const bullets = wrapper.findAll('.rv-slide__points li')
    expect(bullets.length).toBe(2)
  })

  it('keeps raw html for slides that have unrelated rich content', () => {
    // 包含 <table> 但没有 <h2>/<ul> → 不识别为结构化模板 → 走 rich 分支。
    const html = '<section><h2>对比</h2><table><tr><th>左</th><th>右</th></tr><tr><td>A</td><td>B</td></tr></table></section>'
    const wrapper = mount(LegacySlideTemplate, {
      props: { slide: makeSlide({ slide_no: 5, title: '对比', content_html: html }) },
    })
    // 没有 <ul> → 不算结构化 → 走 rich 分支（v-html）
    const structured = wrapper.find('.rv-slide__source')
    expect(structured.exists()).toBe(false)
    const raw = wrapper.find('.rv-slide__raw')
    expect(raw.exists()).toBe(true)
  })

  it('strips the leading h1/h2 from raw html to avoid double-titling', () => {
    // content_html 自带 h1 + p，hasRichHtml=true → 走 rich 分支；外层 slide.title 已作为标题。
    const html = '<section><h1>RAG应用入门</h1><p>课程围绕...</p><p>适合零基础学习者</p></section>'
    const wrapper = mount(LegacySlideTemplate, {
      props: { slide: makeSlide({ slide_no: 1, title: '课程目标', layout_type: 'cover', content_html: html }) },
    })
    // 外层 h1 应当是 slide.title
    const h1 = wrapper.get('h1.rv-slide__title')
    expect(h1.text()).toBe('课程目标')
    // raw 容器内应当不再有 h1
    const raw = wrapper.get('.rv-slide__raw')
    expect(raw.findAll('h1').length).toBe(0)
    // 但 p 仍然保留
    expect(raw.text()).toContain('课程围绕')
    expect(raw.text()).toContain('适合零基础学习者')
  })

  it('handles empty content gracefully (no crash, no empty list items)', () => {
    const wrapper = mount(LegacySlideTemplate, {
      props: { slide: makeSlide({ slide_no: 1, title: '空', content_html: '', content_md: '' }) },
    })
    expect(wrapper.findAll('li').length).toBe(0)
  })

  it('maps extended layout_type (e.g. content_with_diagram) to content visual', async () => {
    const wrapper = mount(LegacySlideTemplate, {
      props: {
        slide: makeSlide({
          slide_no: 9,
          title: '步骤一',
          layout_type: 'content_with_diagram',
          content_html: STRUCTURED_HTML('步骤一'),
        }),
      },
    })
    expect(wrapper.find('h2.rv-slide__heading').exists()).toBe(true)
    const root = wrapper.element as HTMLElement
    expect(root.classList.contains('rv-slide--content')).toBe(true)
    await nextTick()
  })
})
