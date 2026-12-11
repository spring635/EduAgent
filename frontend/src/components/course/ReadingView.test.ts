import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ReadingView from './ReadingView.vue'
import type { RagHandout } from '@/api/course'

function makeHandout(overrides: Partial<RagHandout['chapters'][number]> = {}): RagHandout {
  return {
    contract_version: 'phase4.rag.v1',
    learner_segment: 'beginner',
    resource_source: 'real_llm',
    title: 'RAG 系统讲义',
    summary: '一份关于检索增强生成的入门讲义。',
    learning_objectives: ['理解 RAG 的动机', '掌握基本流程'],
    chapters: [
      {
        contract_version: 'phase4.rag.v1',
        chapter_id: 'ch-1',
        title: '什么是 RAG',
        learning_objectives: ['说出 RAG 的定义'],
        knowledge_tags: ['RAG', '检索'],
        explanation:
          'RAG 是检索增强生成。<br>这一行来自 BR 标签之后的文本。',
        worked_example: '假设我们要回答产品问题……',
        common_misunderstandings: ['RAG 等于微调'],
        checkpoint: '请用自己的话说明 RAG 与微调的区别。',
        ...overrides,
      },
    ],
  }
}

/** 渲染后的可见文本中不允许出现字面 HTML 标签（历史 bug：html:false 转义直出） */
function literalTagCount(wrapper: ReturnType<typeof mount>) {
  const text = wrapper.text()
  return (text.match(/<[a-zA-Z/][^>]*>/g) ?? []).length
}

describe('ReadingView', () => {
  it('renders checkpoint as a real styled block, not literal html text', () => {
    const wrapper = mount(ReadingView, { props: { handout: makeHandout() } })
    expect(wrapper.find('.md-checkpoint').exists()).toBe(true)
    expect(wrapper.find('.md-checkpoint').text()).toContain('RAG 与微调的区别')
    // 内容不再以 `<div class="md-checkpoint">…` 字面形式出现
    expect(wrapper.text()).not.toContain('md-checkpoint')
  })

  it('renders knowledge tags as styled code chips, not escaped html', () => {
    const wrapper = mount(ReadingView, { props: { handout: makeHandout() } })
    const tags = wrapper.find('.md-tags')
    expect(tags.exists()).toBe(true)
    const codes = tags.findAll('code')
    expect(codes.map((c) => c.text())).toEqual(['RAG', '检索'])
    expect(wrapper.text()).not.toContain('md-tags')
  })

  it('shows no literal html tags anywhere in the rendered text', () => {
    const wrapper = mount(ReadingView, { props: { handout: makeHandout() } })
    expect(literalTagCount(wrapper)).toBe(0)
  })

  it('converts embedded html in explanation into readable plain text', () => {
    const wrapper = mount(ReadingView, {
      props: {
        handout: makeHandout({
          explanation: '<html><head><title>x</title></head><body><h1>接口规范</h1><p>第一段正文。</p></body></html>',
        }),
      },
    })
    const text = wrapper.text()
    expect(text).toContain('接口规范')
    expect(text).toContain('第一段正文。')
    expect(text).not.toContain('<html>')
    expect(text).not.toContain('<p>')
    expect(literalTagCount(wrapper)).toBe(0)
  })

  it('keeps chapter id injection aligned with the toc (data-chapter-id present)', () => {
    const wrapper = mount(ReadingView, { props: { handout: makeHandout() } })
    const heading = wrapper.find('[data-chapter-id="ch-1"]')
    expect(heading.exists()).toBe(true)
    expect(heading.text()).toContain('什么是 RAG')
  })

  it('strips html markup inside checkpoint/tags content (defense in depth)', () => {
    const wrapper = mount(ReadingView, {
      props: {
        handout: makeHandout({
          checkpoint: '比较 <b>加粗</b> 与 & 符号',
          knowledge_tags: ['<script>'],
        }),
      },
    })
    // 清洗阶段（normalizeReadingMarkdown）就剥掉标签，实体自然解码
    expect(wrapper.find('.md-checkpoint').text()).toContain('比较 加粗 与 & 符号')
    // 不产生真实元素（防注入），escapeHtml 仅作注入通道的兜底
    expect(wrapper.find('.md-checkpoint').find('b').exists()).toBe(false)
    // '<script>' 整体属于不可见标签，清洗后为空 → 不产生任何 script 元素或字面残留
    expect(wrapper.findAll('.md-tags script').length).toBe(0)
    expect(wrapper.find('.md-tags').text()).not.toContain('<script>')
  })

  it('renders empty state when handout is null', () => {
    const wrapper = mount(ReadingView, { props: { handout: null } })
    expect(wrapper.find('.md-checkpoint').exists()).toBe(false)
    expect(wrapper.text()).toContain('暂无讲义内容')
  })
})
