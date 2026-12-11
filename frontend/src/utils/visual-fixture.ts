export const VISUAL_FIXTURE_NAMES = [
  'home',
  'generation-initial',
  'generation-clarification',
  'generation-knowledge-insufficient',
  'generation-failed',
  'generation-running',
  'profile-questionnaire',
  'profile-complete',
  'agent-collaboration',
  'my-courses',
  'learning-center',
  'learning-records',
  'learning-report-empty',
  'course-detail',
  'course-path',
  'course-slides',
  'course-practice',
  'course-test',
  'course-test-result',
  'wrong-book',
  'course-feedback',
] as const

export type VisualFixtureName = (typeof VISUAL_FIXTURE_NAMES)[number]

interface VisualFixtureEnvironment {
  DEV?: boolean
  VITE_VISUAL_FIXTURES?: string
}

export function resolveVisualFixture(
  rawValue: unknown,
  environment: VisualFixtureEnvironment = import.meta.env,
): VisualFixtureName | null {
  if (!environment.DEV || environment.VITE_VISUAL_FIXTURES !== 'true') return null

  const value = Array.isArray(rawValue) ? rawValue[0] : rawValue
  if (typeof value !== 'string') return null

  return VISUAL_FIXTURE_NAMES.includes(value as VisualFixtureName)
    ? value as VisualFixtureName
    : null
}

export function fixtureUsesLearnerNavigation(fixture: VisualFixtureName | null) {
  return fixture !== null && fixture !== 'home'
}
