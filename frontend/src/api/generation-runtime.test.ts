import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  createGenerationTask,
  generationApi,
  getGenerationTaskEvents,
  resumeGenerationTask,
} from './generation'
import { courseApi } from './course'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}))

vi.mock('./request', () => ({
  api: {
    get: mocks.get,
    post: mocks.post,
  },
}))

vi.mock('./mock-switch', () => ({
  isMockEnabled: () => false,
}))

describe('generation persistent runtime API', () => {
  beforeEach(() => {
    sessionStorage.clear()
    mocks.get.mockReset()
    mocks.post.mockReset()
    mocks.get.mockResolvedValue({})
    mocks.post.mockResolvedValue({})
  })

  it('sends the caller idempotency key without discarding existing headers', async () => {
    const payload = {
      learning_goal_id: 7,
      generation_options: {
        need_courseware: true,
        need_practice_guide: true,
        need_test_items: true,
        need_learning_path: true,
        need_review_report: true,
      },
    }

    await createGenerationTask(payload, {
      idempotencyKey: '3f016ca2-0596-46fd-8fe9-4097f5b43bcc',
      headers: { 'X-Client-Trace': 'runtime-test' },
    })

    expect(mocks.post).toHaveBeenCalledWith(
      '/generation/tasks',
      payload,
      expect.objectContaining({
        timeout: 60000,
        headers: {
          'X-Client-Trace': 'runtime-test',
          'Idempotency-Key': '3f016ca2-0596-46fd-8fe9-4097f5b43bcc',
        },
      }),
    )
  })

  it('uses an explicit event cursor and the dedicated resume endpoint', async () => {
    await getGenerationTaskEvents(19, 42, { signal: new AbortController().signal })
    await resumeGenerationTask(19)

    expect(mocks.get).toHaveBeenCalledWith(
      '/generation/tasks/19/events',
      { after_event_id: 42 },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
    expect(mocks.post).toHaveBeenCalledWith(
      '/generation/tasks/19/resume',
      undefined,
      undefined,
    )
  })

  it('reuses one persisted idempotency key across full-course retry paths', async () => {
    mocks.post
      .mockRejectedValueOnce(new Error('network disconnected'))
      .mockResolvedValueOnce({ task_id: 31 })
      .mockResolvedValueOnce({ task_id: 32 })

    await expect(generationApi.generateFullCourse(23)).rejects.toThrow(
      'network disconnected',
    )
    await courseApi.generateFullCourse(23)
    await generationApi.generateFullCourse(23)

    const firstKey = mocks.post.mock.calls[0]?.[2]?.headers?.['Idempotency-Key']
    const retryKey = mocks.post.mock.calls[1]?.[2]?.headers?.['Idempotency-Key']
    const nextKey = mocks.post.mock.calls[2]?.[2]?.headers?.['Idempotency-Key']

    expect(firstKey).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
    )
    expect(retryKey).toBe(firstKey)
    expect(nextKey).not.toBe(firstKey)
  })
})
