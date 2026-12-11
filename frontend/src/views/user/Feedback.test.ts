import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import Feedback from './Feedback.vue'

const route = reactive({
  params: { courseId: '7' },
  query: {},
  fullPath: '/feedback/7',
})

const mocks = vi.hoisted(() => ({
  submitFeedback: vi.fn(),
  getLearningRecords: vi.fn(),
  push: vi.fn(),
  ensureValidSession: vi.fn(() => true),
  promptLoginRequired: vi.fn(),
  success: vi.fn(),
  warning: vi.fn(),
  error: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: mocks.push }),
}))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({ ensureValidSession: mocks.ensureValidSession }),
}))
vi.mock('@/utils/login-required', () => ({
  promptLoginRequired: mocks.promptLoginRequired,
}))
vi.mock('@/api/learning', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/learning')>()
  return {
    ...actual,
    learningApi: {
      ...actual.learningApi,
      submitFeedback: mocks.submitFeedback,
      getLearningRecords: mocks.getLearningRecords,
    },
  }
})
vi.mock('element-plus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('element-plus')>()),
  ElMessage: {
    success: mocks.success,
    warning: mocks.warning,
    error: mocks.error,
  },
}))

describe('Feedback', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    route.params.courseId = '7'
    route.query = {}
    mocks.ensureValidSession.mockReturnValue(true)
    mocks.submitFeedback.mockResolvedValue(null)
    mocks.getLearningRecords.mockResolvedValue({
      items: [{ courseId: 7 }], page: 1, page_size: 1, total: 1,
    })
  })

  it('renders the approved four-question feedback form', async () => {
    const wrapper = mount(Feedback)
    await flushPromises()

    expect(wrapper.get('h1').text()).toBe('课程反馈')
    expect(wrapper.text()).toContain('你的反馈会帮助 EduAgent 持续改善后续课程。')
    expect(wrapper.text()).toContain('你觉得当前课程难度：')
    expect(wrapper.text()).toContain('你觉得实践内容：')
    expect(wrapper.text()).toContain('课程是否帮助你达到学习目标：')
    expect(wrapper.text()).toContain('其他建议：')
    expect(wrapper.findAll('[data-testid^="difficulty-"]')).toHaveLength(3)
    expect(wrapper.findAll('[data-testid^="practice-"]')).toHaveLength(3)
    expect(wrapper.findAll('[data-testid^="goal-rating-"]')).toHaveLength(5)
  })

  it('maps the visual answers onto the existing feedback API contract', async () => {
    const wrapper = mount(Feedback)
    await flushPromises()

    await wrapper.get('[data-testid="difficulty-suitable"]').trigger('click')
    await wrapper.get('[data-testid="practice-suitable"]').trigger('click')
    await wrapper.get('[data-testid="goal-rating-4"]').trigger('click')
    await wrapper.get('[data-testid="feedback-comment"]').setValue('希望增加更多企业案例。')
    await wrapper.get('[data-testid="submit-feedback"]').trigger('click')
    await flushPromises()

    expect(mocks.submitFeedback).toHaveBeenCalledWith({
      course_id: 7,
      difficulty_feedback: 'suitable',
      content_rating: 5,
      usefulness_rating: 4,
      feedback_text: '希望增加更多企业案例。',
    })
    expect(mocks.success).toHaveBeenCalledWith('反馈已提交，感谢你的建议。')
    expect(mocks.push).toHaveBeenCalledWith('/learning-records')
  })

  it('requires all structured answers before submission', async () => {
    const wrapper = mount(Feedback)
    await flushPromises()

    await wrapper.get('[data-testid="submit-feedback"]').trigger('click')

    expect(mocks.submitFeedback).not.toHaveBeenCalled()
    expect(mocks.warning).toHaveBeenCalledWith('请先完成前三项反馈。')
  })

  it('prompts signed-out users before submitting private feedback', async () => {
    mocks.ensureValidSession.mockReturnValue(false)
    const wrapper = mount(Feedback)
    await flushPromises()

    await wrapper.get('[data-testid="difficulty-suitable"]').trigger('click')
    await wrapper.get('[data-testid="practice-suitable"]').trigger('click')
    await wrapper.get('[data-testid="goal-rating-5"]').trigger('click')
    await wrapper.get('[data-testid="submit-feedback"]').trigger('click')

    expect(mocks.submitFeedback).not.toHaveBeenCalled()
    expect(mocks.promptLoginRequired).toHaveBeenCalledOnce()
  })

  it('keeps invalid routes and API failures user-safe', async () => {
    route.params.courseId = 'invalid'
    const invalid = mount(Feedback)
    await flushPromises()
    expect(invalid.text()).toContain('课程参数无效，请返回课程重新选择。')

    route.params.courseId = '7'
    mocks.submitFeedback.mockRejectedValueOnce(new Error('database internal secret'))
    const failed = mount(Feedback)
    await flushPromises()
    await failed.get('[data-testid="difficulty-suitable"]').trigger('click')
    await failed.get('[data-testid="practice-suitable"]').trigger('click')
    await failed.get('[data-testid="goal-rating-5"]').trigger('click')
    await failed.get('[data-testid="submit-feedback"]').trigger('click')
    await flushPromises()

    expect(mocks.error).toHaveBeenCalledWith('反馈暂未提交，请稍后重试。')
    expect(mocks.error).not.toHaveBeenCalledWith('database internal secret')
  })
})
