import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  getMockRuntimeState,
  getSeedRuntimeState,
  getVisibleMockRuntimeStates,
} from './mock-switch'

describe('production Mock safety', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('blocks silent Mock activation in a production build', () => {
    const state = getMockRuntimeState('generation', {
      production: true, globalValue: 'true', moduleValue: undefined,
    })
    expect(state.enabled).toBe(false)
    expect(state.blocked).toBe(true)
    expect(state.dismissible).toBe(false)
    expect(state.notice).toContain('生产环境')
  })

  it('allows explicitly labelled Mock only outside production', () => {
    const state = getMockRuntimeState('course', {
      production: false, globalValue: 'false', moduleValue: 'true',
    })
    expect(state.enabled).toBe(true)
    expect(state.blocked).toBe(false)
    expect(state.notice).toContain('模拟数据')
  })

  it('keeps requested development Mock states visible', () => {
    vi.stubEnv('VITE_MOCK_COURSE', 'true')
    const states = getVisibleMockRuntimeStates()

    expect(states).toContainEqual(
      expect.objectContaining({
        module: 'course',
        enabled: true,
        notice: expect.stringContaining('模拟数据'),
      }),
    )
  })

  it('labels Seed runtime data and blocks it in production', () => {
    const development = getSeedRuntimeState({
      production: false,
      seedValue: 'true',
    })
    const production = getSeedRuntimeState({
      production: true,
      seedValue: 'true',
    })

    expect(development.enabled).toBe(true)
    expect(development.notice).toContain('Seed 固定演示数据')
    expect(production.enabled).toBe(false)
    expect(production.blocked).toBe(true)
    expect(production.notice).toContain('生产环境')
  })
})
