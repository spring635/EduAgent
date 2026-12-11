import { flushPromises, shallowMount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import Feedback from './Feedback.vue'

const mocks = vi.hoisted(() => ({ submitFeedback: vi.fn(), getLearningRecords: vi.fn(), push: vi.fn() }))
vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { courseId: '7' }, fullPath: '/feedback/7' }),
  useRouter: () => ({ push: mocks.push }),
}))
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ ensureValidSession: () => true }) }))
vi.mock('@/api/learning', () => ({ learningApi: {
  submitFeedback: mocks.submitFeedback,
  getLearningRecords: mocks.getLearningRecords,
} }))

describe('Feedback API submission', () => {
  it('shows the persisted decision receipt instead of redirecting immediately', async () => {
    mocks.getLearningRecords.mockResolvedValue({ items: [{ courseId: 7 }], page: 1, page_size: 1, total: 1 })
    mocks.submitFeedback.mockResolvedValue({
      decision_receipt: {
        event_ids: [41],
        observation_status: 'observed_no_canonical_recommendation',
        profile_projection_changed: false,
        recommendation_id: null,
        recommendation_status: 'not_created',
        knowledge_status: 'knowledge_insufficient',
        next_page: '/recommendations',
      },
    })
    const wrapper = shallowMount(Feedback, {
      global: {
        stubs: {
          PageHeader: { template: '<header><slot name="actions" /></header>' },
          ContentCard: { props: ['title'], template: '<section><h2>{{ title }}</h2><slot /><slot name="footer" /></section>' },
          ActionButton: { template: '<button @click="$emit(\'click\')"><slot /></button>' },
          'el-form': { template: '<form><slot /></form>' },
          'el-form-item': { template: '<div><slot /></div>' },
          'el-radio-group': { template: '<div><slot /></div>' },
          'el-radio-button': { template: '<button><slot /></button>' },
          'el-rate': { template: '<div />' },
          'el-input': { template: '<div />' },
        },
      },
    })
    await flushPromises()

    await wrapper.get('[data-testid="difficulty-suitable"]').trigger('click')
    await wrapper.get('[data-testid="practice-suitable"]').trigger('click')
    await wrapper.get('[data-testid="goal-rating-5"]').trigger('click')

    await wrapper.findAll('button').find((button) => button.text() === '提交反馈')?.trigger('click')
    await flushPromises()

    expect(mocks.submitFeedback).toHaveBeenCalledWith(expect.objectContaining({ course_id: 7, difficulty_feedback: 'suitable', content_rating: 5, usefulness_rating: 5 }))
    expect(mocks.push).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('已持久化的决策回执')
    expect(wrapper.text()).toContain('知识证据不足')
    expect(wrapper.text()).toContain('41')

    await wrapper.findAll('button').find((button) => button.text() === '查看下一步')?.trigger('click')
    expect(mocks.push).toHaveBeenCalledWith('/recommendations')
  })
})
