import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import GenerationClarificationPanel from './GenerationClarificationPanel.vue'

const questions = [
  '你希望课程重点偏向哪个方向？',
  '请补充你计划使用的技术栈。',
]

describe('GenerationClarificationPanel', () => {
  it('renders the current goal, dynamic count and the right control for each question', () => {
    const wrapper = mount(GenerationClarificationPanel, {
      props: {
        goal: '我有 Python 后端基础，希望掌握完整的 RAG 开发流程。',
        questions,
        submitting: false,
      },
    })

    expect(wrapper.get('h1').text()).toBe('再确认两个细节')
    expect(wrapper.text()).toContain('当前学习目标')
    expect(wrapper.text()).toContain('工程开发实践')
    expect(wrapper.findAll('[data-testid="clarification-option"]')).toHaveLength(3)
    expect(wrapper.find('[data-testid="clarification-text-input"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="clarification-submit"]').attributes('disabled')).toBeDefined()
  })

  it('starts unselected and emits only complete answers', async () => {
    const wrapper = mount(GenerationClarificationPanel, {
      props: {
        goal: '学习 RAG',
        questions,
        submitting: false,
      },
    })

    expect(wrapper.find('[data-selected="true"]').exists()).toBe(false)
    await wrapper.findAll('[data-testid="clarification-option"]')[1].trigger('click')
    await wrapper.get('[data-testid="clarification-text-input"]').setValue('FastAPI 与 PostgreSQL')
    await wrapper.get('[data-testid="clarification-submit"]').trigger('click')

    expect(wrapper.emitted('clarify')).toEqual([[
      {
        [questions[0]]: '工程开发实践',
        [questions[1]]: 'FastAPI 与 PostgreSQL',
      },
    ]])
  })

  it('returns to the original goal without submitting answers', async () => {
    const wrapper = mount(GenerationClarificationPanel, {
      props: {
        goal: '学习 RAG',
        questions,
        submitting: false,
      },
    })

    await wrapper.get('[data-testid="clarification-back"]').trigger('click')
    expect(wrapper.emitted('back')).toEqual([[]])
    expect(wrapper.emitted('clarify')).toBeUndefined()
  })

  it('uses deterministic selected values only for the visual fixture', () => {
    const wrapper = mount(GenerationClarificationPanel, {
      props: {
        goal: '学习 RAG',
        questions: [
          '你希望课程重点偏向哪个方向？',
          '你希望课程包含多少实践内容？',
        ],
        submitting: false,
        visualFixture: true,
      },
    })

    expect(wrapper.findAll('[data-selected="true"]')).toHaveLength(2)
    expect(wrapper.get('[data-testid="clarification-submit"]').attributes('disabled')).toBeUndefined()
  })
})
