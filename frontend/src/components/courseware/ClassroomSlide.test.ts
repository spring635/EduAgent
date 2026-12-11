import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import type { CoursewareSlide } from '@/api/course'
import ClassroomSlide from './ClassroomSlide.vue'
import classroomSlideSource from './ClassroomSlide.vue?raw'

const slide: CoursewareSlide = {
  slide_id: 'courseware-slide-05',
  slide_no: 5,
  teaching_objective: '让学习者能说明分块策略如何影响检索质量。',
  title: '文档分块：控制上下文颗粒度',
  subtitle: '把长资料拆成可检索、可复核的小段',
  key_points: [
    '按主题和长度拆分文档',
    '用 overlap 保留必要上下文',
    '通过召回样例检查分块质量',
  ],
  example: '课堂例子：比较 300 字与 800 字 chunk 对同一问题的召回结果。',
  speaker_notes: '讲者备注由播放器显示，不进入投影舞台。',
  layout_hint: 'concept',
  knowledge_tags: ['text_chunking', 'retrieval', 'effect_evaluation'],
  citations: [],
  difficulty_marker: 'intermediate',
}

describe('ClassroomSlide', () => {
  it('renders classroom fields while hiding empty citations and speaker notes', () => {
    const wrapper = mount(ClassroomSlide, { props: { slide } })
    const stage = wrapper.get('[data-testid="classroom-slide"]')

    expect(stage.classes()).toContain('classroom-slide--concept')
    expect(wrapper.text()).toContain('第 5 页')
    expect(wrapper.text()).toContain('让学习者能说明分块策略如何影响检索质量。')
    expect(wrapper.text()).toContain('文档分块：控制上下文颗粒度')
    expect(wrapper.text()).toContain('把长资料拆成可检索、可复核的小段')
    expect(wrapper.text()).toContain('按主题和长度拆分文档')
    expect(wrapper.text()).toContain('用 overlap 保留必要上下文')
    expect(wrapper.text()).toContain('通过召回样例检查分块质量')
    expect(wrapper.text()).toContain('课堂例子')
    expect(wrapper.text()).toContain('比较 300 字与 800 字 chunk')
    expect(wrapper.text()).toContain('text_chunking')
    expect(wrapper.text()).toContain('retrieval')
    expect(wrapper.text()).toContain('effect_evaluation')
    expect(wrapper.text()).toContain('中级')
    expect(wrapper.text()).not.toContain('暂无引用')
    expect(wrapper.text()).not.toContain('讲者备注由播放器显示')
    expect(wrapper.find('[data-testid="courseware-citations"]').exists()).toBe(false)
  })

  it('caps the classroom title at the approved 42px maximum', () => {
    expect(classroomSlideSource).toContain('font-size: clamp(28px, 2.6vw, 38px);')
    expect(classroomSlideSource).not.toContain('font-size: clamp(34px, 5vw, 68px);')
  })

  it('uses a desktop-safe base density without centering overflowing content', () => {
    expect(classroomSlideSource).not.toContain('align-content: center;')
    expect(classroomSlideSource).not.toContain('padding: clamp(22px, 3vw, 44px);')
    expect(classroomSlideSource).toContain('font-size: clamp(14px, 1vw, 15px);')
    expect(classroomSlideSource).toContain('line-height: 1.35;')
  })

  it('keeps wrapped point cards clear of the example row', () => {
    expect(classroomSlideSource).toContain('padding: 6px 12px;')
  })

  it('applies a focused density treatment to process and practice layouts', () => {
    expect(classroomSlideSource).toMatch(
      /\.classroom-slide--process \.classroom-slide__main,\r?\n\.classroom-slide--practice \.classroom-slide__main/,
    )
    expect(classroomSlideSource).toMatch(
      /\.classroom-slide--process \.classroom-slide__points li,\r?\n\.classroom-slide--practice \.classroom-slide__points li/,
    )
    expect(classroomSlideSource).toContain('padding: 4px 10px;')
  })

  it('keeps dense summary slides inside their assigned grid row', () => {
    expect(classroomSlideSource).toContain('.classroom-slide--summary .classroom-slide__main')
    expect(classroomSlideSource).toContain('align-content: start;')
    expect(classroomSlideSource).toContain('font-size: clamp(26px, 2.5vw, 36px);')
    expect(classroomSlideSource).toContain('padding: 8px 12px;')
  })
})
