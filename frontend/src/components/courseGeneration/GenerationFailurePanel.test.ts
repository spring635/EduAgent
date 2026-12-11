import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import GenerationFailurePanel from './GenerationFailurePanel.vue'

describe('GenerationFailurePanel', () => {
  it('renders the safe failure outcome and preserved user context', () => {
    const wrapper = mount(GenerationFailurePanel, {
      props: {
        goal: '掌握完整的 RAG 工程开发流程',
        submitting: false,
        message: '本次生成已达到最长运行时间，请稍后重新生成。',
      },
    })

    expect(wrapper.get('h1').text()).toBe('课程生成没有完成')
    expect(wrapper.text()).toContain('本次生成已达到最长运行时间')
    expect(wrapper.text()).toContain('已保留的内容')
    expect(wrapper.text()).toContain('学习目标和学习者画像信息已保存')
    expect(wrapper.text()).not.toMatch(/provider|模型名|Schema|prompt|原始日志|error_message/i)
  })

  it('emits regenerate, adjust and back as separate explicit actions', async () => {
    const wrapper = mount(GenerationFailurePanel, {
      props: {
        goal: '掌握完整的 RAG 工程开发流程',
        submitting: false,
      },
    })

    await wrapper.get('[data-testid="regenerate-course"]').trigger('click')
    await wrapper.get('[data-testid="adjust-failed-goal"]').trigger('click')
    await wrapper.get('[data-testid="back-from-failure"]').trigger('click')

    expect(wrapper.emitted('regenerate')).toEqual([['掌握完整的 RAG 工程开发流程']])
    expect(wrapper.emitted('adjust-goal')).toEqual([['掌握完整的 RAG 工程开发流程']])
    expect(wrapper.emitted('back-to-generation')).toEqual([[]])
  })

  it('prevents duplicate regeneration while the explicit retry is submitting', () => {
    const wrapper = mount(GenerationFailurePanel, {
      props: {
        goal: '学习 RAG',
        submitting: true,
      },
    })

    const button = wrapper.get('[data-testid="regenerate-course"]')
    expect(button.attributes('disabled')).toBeDefined()
    expect(button.text()).toContain('正在重新生成')
  })

  it('honestly falls back to goal editing when the failed task has no reusable goal', async () => {
    const wrapper = mount(GenerationFailurePanel, {
      props: {
        goal: '',
        submitting: false,
      },
    })

    await wrapper.get('[data-testid="regenerate-course"]').trigger('click')

    expect(wrapper.emitted('regenerate')).toBeUndefined()
    expect(wrapper.emitted('adjust-goal')).toEqual([['']])
  })
})
