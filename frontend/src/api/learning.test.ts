import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ get: vi.fn() }))

vi.mock('./request', () => ({
  api: {
    get: mocks.get,
    post: vi.fn(),
    patch: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
  },
}))
vi.mock('./mock-switch', () => ({ isMockEnabled: () => false }))
vi.mock('./mock-adapter/learning.mock-adapter', () => ({ learningMockAdapter: {} }))

import { getLearningRecords, getWrongAnswers } from './learning'

describe('getLearningRecords timeline timestamps', () => {
  beforeEach(() => mocks.get.mockReset())

  it('keeps the real ISO timestamps needed for date grouping and time labels', async () => {
    mocks.get.mockResolvedValue({
      items: [{
        record_id: 3,
        course_id: 9,
        course_title: '真实课程',
        domain: 'RAG',
        learning_time: 20,
        completion_status: 'learning',
        progress: 35,
        test_score: null,
        practice_status: 'not_started',
        weak_points: [],
        feedback: null,
        system_suggestion: '',
        created_at: '2026-08-09T18:20:00+08:00',
        updated_at: '2026-08-10T09:30:00+08:00',
      }],
      page: 1,
      page_size: 100,
      total: 1,
    })

    const result = await getLearningRecords({ page: 1, page_size: 100 })

    expect(result.items[0]).toMatchObject({
      createdAt: '2026-08-09',
      updatedAt: '2026-08-10',
      createdTimestamp: '2026-08-09T18:20:00+08:00',
      updatedTimestamp: '2026-08-10T09:30:00+08:00',
    })
  })
})

describe('getWrongAnswers', () => {
  beforeEach(() => mocks.get.mockReset())

  it('uses the authenticated canonical collection without deriving answer data', async () => {
    const response = { items: [], page: 1, page_size: 100, total: 0 }
    mocks.get.mockResolvedValue(response)

    const result = await getWrongAnswers({ page: 1, page_size: 100 })

    expect(mocks.get).toHaveBeenCalledWith('/learning/wrong-answers', {
      page: 1,
      page_size: 100,
    })
    expect(result).toEqual(response)
  })
})
