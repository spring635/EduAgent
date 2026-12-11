import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import Generation from './Generation.vue'

const mocks = vi.hoisted(() => ({
  submitGoal: vi.fn(),
  promptLoginRequired: vi.fn(),
  sessionValid: false,
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { taskId: '0' }, query: {}, fullPath: '/generation/0' }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({
    isLoggedIn: mocks.sessionValid,
    ensureValidSession: () => mocks.sessionValid,
  }),
}))
vi.mock('@/utils/login-required', () => ({
  promptLoginRequired: mocks.promptLoginRequired,
}))
vi.mock('@/components/common', () => ({
  GenerationSourceNotice: { template: '<div />' },
}))
vi.mock('@/components/courseGeneration', () => ({
  CourseGenerationWorkbench: {
    emits: ['submit'],
    template: '<button data-testid="submit-generation" @click="$emit(\'submit\', \'学习 RAG\')">开始生成课程</button>',
  },
}))
vi.mock('@/composables/useGenerationTask', () => ({
  useGenerationTask: () => ({
    task: { value: null },
    progress: { value: null },
    result: { value: null },
    sourceSummary: { value: null },
    isSubmitting: { value: false },
    isPolling: { value: false },
    isCancelling: { value: false },
    isResuming: { value: false },
    isOffline: { value: false },
    events: { value: [] },
    userAction: { value: null },
    pendingClarification: { value: null },
    submitGoal: mocks.submitGoal,
    restoreFromRoute: vi.fn(),
    stop: vi.fn(),
    dismissClarification: vi.fn(),
    continueAfterClarification: vi.fn(),
    cancel: vi.fn(),
    retry: vi.fn(),
    resume: vi.fn(),
  }),
}))

describe('Generation guest boundary', () => {
  it('shows the generator shell but prompts for login when the guest starts generation', async () => {
    mocks.sessionValid = false
    mocks.submitGoal.mockReset()
    mocks.promptLoginRequired.mockReset()
    const wrapper = mount(Generation)

    expect(mocks.promptLoginRequired).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="submit-generation"]').trigger('click')

    expect(mocks.submitGoal).not.toHaveBeenCalled()
    expect(mocks.promptLoginRequired).toHaveBeenCalledTimes(1)
  })

  it('submits a direct personal full-course generation (plan-first contract)', async () => {
    mocks.sessionValid = true
    mocks.submitGoal.mockReset()
    mocks.submitGoal.mockResolvedValue(undefined)
    const wrapper = mount(Generation)

    await wrapper.get('[data-testid="submit-generation"]').trigger('click')

    // 决策 A/E：旧 preview→formal 两段式已停用；用户直建的是 full+personal 正式课。
    expect(mocks.submitGoal).toHaveBeenCalledWith({
      rawInput: '学习 RAG',
      generationOptions: expect.objectContaining({
        generation_mode: 'full',
        course_variant: 'personal',
      }),
    })
  })
})
