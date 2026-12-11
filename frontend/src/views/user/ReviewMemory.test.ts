import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  LearningMemoryReadResponse,
  ReviewAttemptResult,
  ReviewQueueResponse,
  ReviewSession,
} from '@/api/learning'

const mocks = vi.hoisted(() => ({
  getReviewQueue: vi.fn(),
  getLearningMemory: vi.fn(),
  createReviewSession: vi.fn(),
  requestReviewHint: vi.fn(),
  submitReviewAttempt: vi.fn(),
  updateLearningMemoryConsent: vi.fn(),
  actOnLearningMemoryFact: vi.fn(),
  forgetLearningMemory: vi.fn(),
  isMockEnabled: vi.fn(),
}))

vi.mock('@/api/learning', () => ({
  learningApi: {
    getReviewQueue: mocks.getReviewQueue,
    getLearningMemory: mocks.getLearningMemory,
    createReviewSession: mocks.createReviewSession,
    requestReviewHint: mocks.requestReviewHint,
    submitReviewAttempt: mocks.submitReviewAttempt,
    updateLearningMemoryConsent: mocks.updateLearningMemoryConsent,
    actOnLearningMemoryFact: mocks.actOnLearningMemoryFact,
    forgetLearningMemory: mocks.forgetLearningMemory,
  },
}))
vi.mock('@/api/mock-switch', () => ({ isMockEnabled: mocks.isMockEnabled }))

import ReviewMemory from './ReviewMemory.vue'

const formalQueue: ReviewQueueResponse = {
  contract_version: 'review.queue.v1',
  data_scope: 'formal',
  as_of: '2026-08-03T08:00:00Z',
  timezone_name: 'UTC',
  parameter_set: {
    parameter_key: 'fsrs-6-default-unoptimized-v1',
    algorithm_version: 'fsrs-6/py-fsrs-6.3.1',
    desired_retention: 0.9,
    learning_steps_seconds: [60, 600],
    relearning_steps_seconds: [600],
    enable_fuzzing: false,
    timezone_name: 'UTC',
    optimization_status: 'default_unoptimized',
  },
  summary: { overdue: 0, due: 0, upcoming: 0, blocked: 0 },
  items: [],
}

const formalMemory: LearningMemoryReadResponse = {
  contract_version: 'memory.read.v1',
  model_contract_version: 'memory.evidence.v1',
  projection_contract_version: 'memory.projection.v1',
  data_scope: 'formal',
  as_of: '2026-08-03T08:00:00Z',
  algorithm_version: 'memory.rules.v1',
  consents: [
    { purpose: 'scene_learning_memory', decision: 'withdrawn', occurred_at: null, active: false },
    { purpose: 'cross_scene_personalization', decision: 'withdrawn', occurred_at: null, active: false },
  ],
  facts: [],
  conflicts: [],
  expired_fact_count: 0,
  invalidated_fact_count: 0,
}

const componentStubs = {
  PageHeader: { template: '<header><slot /><slot name="actions" /></header>' },
  ContentCard: { template: '<section><slot name="header" /><slot /></section>' },
  EmptyState: { props: ['title', 'description'], template: '<div class="empty-state">{{ title }} {{ description }}</div>' },
  StatusTag: { props: ['label'], template: '<span>{{ label }}</span>' },
  ActionButton: { template: '<button><slot /></button>' },
  'el-icon': { template: '<i><slot /></i>' },
  'el-skeleton': { template: '<div />' },
  'el-radio-group': { template: '<div><slot /></div>' },
  'el-radio-button': { template: '<button><slot /></button>' },
  'el-radio': { props: ['label'], template: '<label class="radio-option" :data-answer="label"><slot /></label>' },
  'el-switch': { template: '<button />' },
  'el-checkbox': { template: '<label><slot /></label>' },
  'el-input': { template: '<input />' },
}

describe('ReviewMemory formal/demo boundary', () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => mock.mockReset())
    mocks.isMockEnabled.mockReturnValue(false)
    mocks.getReviewQueue.mockResolvedValue(formalQueue)
    mocks.getLearningMemory.mockResolvedValue(formalMemory)
  })

  it('opens in formal scope and never renders demo records when formal is empty', async () => {
    const wrapper = shallowMount(ReviewMemory, { global: { stubs: componentStubs } })
    await flushPromises()

    expect(mocks.getReviewQueue).toHaveBeenCalledWith(expect.objectContaining({ data_scope: 'formal' }))
    expect(mocks.getLearningMemory).toHaveBeenCalledWith(expect.objectContaining({ data_scope: 'formal' }))
    expect(wrapper.text()).toContain('正式学习证据视图')
    expect(wrapper.text()).toContain('暂无正式复习卡片')
    expect(wrapper.text()).toContain('不会回退到演示数据')
    expect(wrapper.text()).not.toContain('需要间隔复习')
  })

  it('submits the canonical option text that the server-side choice grader accepts', async () => {
    const queue: ReviewQueueResponse = {
      ...formalQueue,
      summary: { overdue: 0, due: 1, upcoming: 0, blocked: 0 },
      items: [{
        card_id: 801,
        course_id: 2,
        knowledge_point_key: 'retrieval',
        knowledge_point_label: '检索策略',
        state: 'due',
        fsrs_state: 'Review',
        difficulty: 4.5,
        stability: 3.2,
        retrievability: 0.9,
        next_due_at: '2026-08-03T07:00:00Z',
        last_reviewed_at: '2026-08-01T07:00:00Z',
        source_status: 'eligible',
        source_reason_code: 'eligible_current',
        default_parameter_set: true,
      }],
    }
    const session: ReviewSession = {
      session_id: 9801,
      card_id: 801,
      data_scope: 'formal',
      status: 'open',
      opened_at: '2026-08-03T08:00:00Z',
      expires_at: '2026-08-03T08:30:00Z',
      attempt_count: 0,
      hint_used: false,
      prompt: {
        question: '选择正确答案',
        options: [{ label: 'A', text: '正确' }],
        knowledge_point_label: '检索策略',
        grading_mode: 'option_match',
      },
    }
    const retry: ReviewAttemptResult = {
      session_id: session.session_id,
      status: 'open',
      accepted: true,
      is_correct: false,
      attempt_count: 1,
      retry_available: true,
      rating: null,
      rating_reason_code: 'retry_available',
      qualification_status: null,
      next_due_at: null,
      source_reason_code: 'eligible_current',
    }
    mocks.getReviewQueue.mockResolvedValue(queue)
    mocks.createReviewSession.mockResolvedValue(session)
    mocks.submitReviewAttempt.mockResolvedValue(retry)

    const wrapper = shallowMount(ReviewMemory, { global: { stubs: componentStubs } })
    await flushPromises()
    const view = wrapper.vm as unknown as {
      answerValue: string
      startReview(cardId: number): Promise<void>
      submitAttempt(giveUp: boolean): Promise<void>
    }
    await view.startReview(801)
    await flushPromises()

    const option = wrapper.find('.radio-option')
    const submittedAnswer = option.attributes('data-answer')
    expect(submittedAnswer).toBe('正确')
    view.answerValue = submittedAnswer ?? ''
    await view.submitAttempt(false)
    await flushPromises()

    expect(mocks.submitReviewAttempt).toHaveBeenCalledWith(
      9801,
      expect.objectContaining({ answer: '正确', give_up: false, easy: false }),
    )
  })
})
