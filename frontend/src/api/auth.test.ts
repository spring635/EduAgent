import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { getCurrentUser } from './auth'

describe('auth mock session restoration', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.stubEnv('VITE_MOCK_AUTH', 'true')
  })

  afterEach(() => {
    localStorage.clear()
    vi.unstubAllEnvs()
  })

  it('restores the persisted mock identity without calling /auth/me', async () => {
    localStorage.setItem('user_info', JSON.stringify({
      id: 1001,
      username: 'local-browser-validation',
      nickname: 'local-browser-validation',
      role: 'user',
      avatar_url: null,
    }))

    await expect(getCurrentUser()).resolves.toEqual({
      id: 1001,
      username: 'local-browser-validation',
      nickname: 'local-browser-validation',
      role: 'user',
      avatar_url: null,
    })
  })

  it('fails closed when no valid mock identity was persisted', async () => {
    localStorage.setItem('user_info', JSON.stringify({ id: 1001, role: 'user' }))

    await expect(getCurrentUser()).rejects.toThrow('mock_auth_session_invalid')
  })
})
