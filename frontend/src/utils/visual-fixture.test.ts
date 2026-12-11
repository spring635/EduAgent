import { describe, expect, it } from 'vitest'
import { fixtureUsesLearnerNavigation, resolveVisualFixture } from './visual-fixture'

describe('resolveVisualFixture', () => {
  it('fails closed unless both development mode and the explicit switch are enabled', () => {
    expect(resolveVisualFixture('home', { DEV: false, VITE_VISUAL_FIXTURES: 'true' })).toBeNull()
    expect(resolveVisualFixture('home', { DEV: true, VITE_VISUAL_FIXTURES: 'false' })).toBeNull()
  })

  it('accepts only allow-listed deterministic fixtures when explicitly enabled', () => {
    const env = { DEV: true, VITE_VISUAL_FIXTURES: 'true' }

    expect(resolveVisualFixture('home', env)).toBe('home')
    expect(resolveVisualFixture('agent-collaboration', env)).toBe('agent-collaboration')
    expect(resolveVisualFixture('generation-clarification', env)).toBe('generation-clarification')
    expect(resolveVisualFixture('generation-knowledge-insufficient', env)).toBe('generation-knowledge-insufficient')
    expect(resolveVisualFixture('generation-failed', env)).toBe('generation-failed')
    expect(resolveVisualFixture('profile-questionnaire', env)).toBe('profile-questionnaire')
    expect(resolveVisualFixture('profile-complete', env)).toBe('profile-complete')
    expect(resolveVisualFixture('learning-records', env)).toBe('learning-records')
    expect(resolveVisualFixture('learning-report-empty', env)).toBe('learning-report-empty')
    expect(resolveVisualFixture('course-detail', env)).toBe('course-detail')
    expect(resolveVisualFixture('course-path', env)).toBe('course-path')
    expect(resolveVisualFixture('course-slides', env)).toBe('course-slides')
    expect(resolveVisualFixture('course-practice', env)).toBe('course-practice')
    expect(resolveVisualFixture('course-test', env)).toBe('course-test')
    expect(resolveVisualFixture('course-test-result', env)).toBe('course-test-result')
    expect(resolveVisualFixture('wrong-book', env)).toBe('wrong-book')
    expect(resolveVisualFixture('course-feedback', env)).toBe('course-feedback')
    expect(resolveVisualFixture('made-up-page', env)).toBeNull()
  })

  it('uses the signed-out header only for the homepage fixture', () => {
    expect(fixtureUsesLearnerNavigation('home')).toBe(false)
    expect(fixtureUsesLearnerNavigation('generation-initial')).toBe(true)
    expect(fixtureUsesLearnerNavigation(null)).toBe(false)
  })
})
