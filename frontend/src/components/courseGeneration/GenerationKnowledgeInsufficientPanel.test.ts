import { shallowMount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import GenerationKnowledgeInsufficientPanel from './GenerationKnowledgeInsufficientPanel.vue'

function baseProps() {
  return {
    goal: '掌握完整的 RAG 工程开发流程',
    knowledgeGap: {
      blocks_learning: true,
      searched_topics: ['RAG 基础概念', '文档加载', '向量检索'],
      supported_topics: ['RAG 基础概念', '文档加载'],
      missing_topics: ['完整工程实践', '评估方法', '企业级案例'],
      retrieved_evidence_count: 2,
    },
  }
}

describe('GenerationKnowledgeInsufficientPanel', () => {
  it('renders only the safe public knowledge summary', () => {
    const wrapper = shallowMount(GenerationKnowledgeInsufficientPanel, {
      props: baseProps(),
    })

    expect(wrapper.text()).toContain('当前知识不足以生成可靠课程')
    expect(wrapper.text()).toContain('已检索内容')
    expect(wrapper.text()).toContain('有效内容')
    expect(wrapper.text()).toContain('不足的学习范围')
    expect(wrapper.text()).toContain('完整工程实践、评估方法、企业级案例')
    expect(wrapper.text()).not.toMatch(/provider|模型|Schema|prompt|原始日志|chunk_id/i)
  })

  it('opens the same-page knowledge scope dialog', async () => {
    const wrapper = shallowMount(GenerationKnowledgeInsufficientPanel, {
      props: baseProps(),
    })

    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    await wrapper.get('[data-testid="open-knowledge-scope"]').trigger('click')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('本次知识范围')
  })

  it('emits goal adjustment and blank generation actions separately', async () => {
    const wrapper = shallowMount(GenerationKnowledgeInsufficientPanel, {
      props: baseProps(),
    })

    await wrapper.get('[data-testid="adjust-learning-goal"]').trigger('click')
    await wrapper.get('[data-testid="back-to-generation"]').trigger('click')

    expect(wrapper.emitted('adjust-goal')).toEqual([['掌握完整的 RAG 工程开发流程']])
    expect(wrapper.emitted('back-to-generation')).toEqual([[]])
  })

  it('uses honest empty copy when a safe topic list is absent', () => {
    const wrapper = shallowMount(GenerationKnowledgeInsufficientPanel, {
      props: {
        goal: '',
        knowledgeGap: {
          blocks_learning: true,
          searched_topics: [],
          supported_topics: [],
          missing_topics: [],
          retrieved_evidence_count: 0,
        },
      },
    })

    expect(wrapper.text()).toContain('暂无可展示的主题明细')
    expect(wrapper.text()).toContain('未找到可用于正式课程的有效内容')
    expect(wrapper.text()).toContain('尚未返回明确的缺失主题')
  })
})
