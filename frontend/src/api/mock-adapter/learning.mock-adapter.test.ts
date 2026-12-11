import { describe, expect, it } from 'vitest'
import { getMockLearningMastery } from './learning.mock-adapter'

describe('learning mastery mock adapter', () => {
  it('keeps a formal request empty rather than substituting demo mastery conclusions', async () => {
    const result = await getMockLearningMastery()

    expect(result.data_scope).toBe('formal')
    expect(result.catalog_status).toBe('not_materialized')
    expect(result.items).toEqual([])
    expect(result.weak_points).toEqual([])
  })

  it('returns fixed example data only for an explicit demo request', async () => {
    const result = await getMockLearningMastery({ data_scope: 'demo' })

    expect(result.data_scope).toBe('demo')
    expect(result.items.map((item) => item.status)).toEqual([
      'unmeasured',
      'exposed',
      'learning',
      'needs_reassessment',
      'mastered',
    ])
  })
})
