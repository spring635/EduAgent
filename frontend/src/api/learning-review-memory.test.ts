import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  isMockEnabled: vi.fn(),
  getMockReviewQueue: vi.fn(),
  createMockReviewSession: vi.fn(),
  requestMockReviewHint: vi.fn(),
  submitMockReviewAttempt: vi.fn(),
  getMockReviewLogs: vi.fn(),
  getMockLearningMemory: vi.fn(),
  updateMockLearningMemoryConsent: vi.fn(),
  actOnMockLearningMemoryFact: vi.fn(),
  forgetMockLearningMemory: vi.fn(),
}))

vi.mock('./request', () => ({
  api: { get: mocks.get, post: mocks.post, put: mocks.put },
}))
vi.mock('./mock-switch', () => ({ isMockEnabled: mocks.isMockEnabled }))
vi.mock('./mock-adapter/learning.mock-adapter', () => ({
  learningMockAdapter: {
    getMockReviewQueue: mocks.getMockReviewQueue,
    createMockReviewSession: mocks.createMockReviewSession,
    requestMockReviewHint: mocks.requestMockReviewHint,
    submitMockReviewAttempt: mocks.submitMockReviewAttempt,
    getMockReviewLogs: mocks.getMockReviewLogs,
    getMockLearningMemory: mocks.getMockLearningMemory,
    updateMockLearningMemoryConsent: mocks.updateMockLearningMemoryConsent,
    actOnMockLearningMemoryFact: mocks.actOnMockLearningMemoryFact,
    forgetMockLearningMemory: mocks.forgetMockLearningMemory,
  },
}))

import {
  actOnLearningMemoryFact,
  forgetLearningMemory,
  getLearningMemory,
  getReviewQueue,
  requestReviewHint,
  submitReviewAttempt,
  updateLearningMemoryConsent,
} from './learning'

describe('Stage 8 review and evidence-memory API contracts', () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => mock.mockReset())
    mocks.isMockEnabled.mockReturnValue(false)
    mocks.get.mockResolvedValue({})
    mocks.post.mockResolvedValue({})
    mocks.put.mockResolvedValue({})
  })

  it('defaults queue and memory reads to explicit formal scope', async () => {
    await getReviewQueue()
    await getLearningMemory()

    expect(mocks.get).toHaveBeenNthCalledWith(1, '/learning/reviews', { data_scope: 'formal' })
    expect(mocks.get).toHaveBeenNthCalledWith(2, '/learning/memory', { data_scope: 'formal' })
  })

  it('keeps an explicitly selected demo scope in the mock adapter', async () => {
    mocks.isMockEnabled.mockReturnValue(true)
    mocks.getMockReviewQueue.mockResolvedValue({})
    mocks.getMockLearningMemory.mockResolvedValue({})

    await getReviewQueue({ data_scope: 'demo', course_id: 3 })
    await getLearningMemory({ data_scope: 'demo', layer: 'L2' })

    expect(mocks.getMockReviewQueue).toHaveBeenCalledWith({ data_scope: 'demo', course_id: 3 })
    expect(mocks.getMockLearningMemory).toHaveBeenCalledWith({ data_scope: 'demo', layer: 'L2' })
    expect(mocks.get).not.toHaveBeenCalled()
  })

  it('uses numeric session and fact identifiers with server-owned scoring payloads', async () => {
    await requestReviewHint(18)
    await submitReviewAttempt(18, {
      answer: 'A', give_up: false, easy: false, client_request_id: 'review-attempt-1234',
    })
    await actOnLearningMemoryFact(44, {
      action: 'withdraw', client_request_id: 'memory-withdraw-1234',
    })

    expect(mocks.post).toHaveBeenNthCalledWith(1, '/learning/review-sessions/18/hint')
    expect(mocks.post).toHaveBeenNthCalledWith(2, '/learning/review-sessions/18/attempts', {
      answer: 'A', give_up: false, easy: false, client_request_id: 'review-attempt-1234',
    })
    expect(mocks.post).toHaveBeenNthCalledWith(3, '/learning/memory/facts/44/actions', {
      action: 'withdraw', client_request_id: 'memory-withdraw-1234',
    })
  })

  it('passes memory scope as a query parameter for consent and forget actions', async () => {
    await updateLearningMemoryConsent('scene_learning_memory', 'demo', {
      action: 'grant', client_request_id: 'memory-consent-1234',
    })
    await forgetLearningMemory('demo', {
      action: 'forget_all', client_request_id: 'memory-forget-1234',
    })

    expect(mocks.put).toHaveBeenCalledWith(
      '/learning/memory/consents/scene_learning_memory',
      { action: 'grant', client_request_id: 'memory-consent-1234' },
      { params: { data_scope: 'demo' } },
    )
    expect(mocks.post).toHaveBeenLastCalledWith(
      '/learning/memory/actions',
      { action: 'forget_all', client_request_id: 'memory-forget-1234' },
      { params: { data_scope: 'demo' } },
    )
  })
})
