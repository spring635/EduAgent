import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  isMockEnabled: vi.fn(),
  getMockLearningMastery: vi.fn(),
}))

vi.mock('./request', () => ({
  api: { get: mocks.get },
}))

vi.mock('./mock-switch', () => ({
  isMockEnabled: mocks.isMockEnabled,
}))

vi.mock('./mock-adapter/learning.mock-adapter', () => ({
  learningMockAdapter: {
    getMockLearningMastery: mocks.getMockLearningMastery,
  },
}))

import { getLearningMastery } from './learning'

describe('Stage 7 mastery API', () => {
  beforeEach(() => {
    mocks.get.mockReset()
    mocks.isMockEnabled.mockReset()
    mocks.getMockLearningMastery.mockReset()
    mocks.isMockEnabled.mockReturnValue(false)
    mocks.get.mockResolvedValue({})
    mocks.getMockLearningMastery.mockResolvedValue({})
  })

  it('defaults to an explicit formal request', async () => {
    await getLearningMastery()

    expect(mocks.get).toHaveBeenCalledWith('/learning/mastery', { data_scope: 'formal' })
  })

  it('preserves the requested formal scope for a mock adapter instead of falling back to demo', async () => {
    mocks.isMockEnabled.mockReturnValue(true)

    await getLearningMastery({ course_id: 9 })

    expect(mocks.getMockLearningMastery).toHaveBeenCalledWith({
      course_id: 9,
      data_scope: 'formal',
    })
    expect(mocks.get).not.toHaveBeenCalled()
  })

  it('uses demo only when the caller explicitly requests the demo scope', async () => {
    mocks.isMockEnabled.mockReturnValue(true)

    await getLearningMastery({ data_scope: 'demo' })

    expect(mocks.getMockLearningMastery).toHaveBeenCalledWith({ data_scope: 'demo' })
  })
})
