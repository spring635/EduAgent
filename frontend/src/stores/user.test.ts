import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useUserStore } from './user'

const mocks = vi.hoisted(() => ({
  getCurrentUser: vi.fn(),
  logout: vi.fn(),
}))

vi.mock('@/api/auth', () => ({
  authApi: {
    getCurrentUser: mocks.getCurrentUser,
    logout: mocks.logout,
  },
}))

describe('user store session restoration', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    vi.clearAllMocks()
  })

  it('restores current user with /auth/me when a token exists', async () => {
    localStorage.setItem('access_token', 'opaque-token')
    localStorage.setItem('token_type', 'Bearer')
    mocks.getCurrentUser.mockResolvedValue({
      id: 1,
      username: 'xiaoming',
      nickname: '小明',
      role: 'user',
      avatar_url: null,
    })
    const store = useUserStore()

    await expect(store.restoreSession()).resolves.toBe(true)

    expect(mocks.getCurrentUser).toHaveBeenCalledTimes(1)
    expect(store.userName).toBe('小明')
    expect(JSON.parse(localStorage.getItem('user_info') || '{}')).toMatchObject({
      username: 'xiaoming',
      role: 'user',
    })
  })

  it('clears local auth state when /auth/me fails', async () => {
    localStorage.setItem('access_token', 'opaque-token')
    localStorage.setItem('user_info', JSON.stringify({ username: 'stale' }))
    mocks.getCurrentUser.mockRejectedValue(new Error('unauthorized'))
    const store = useUserStore()

    await expect(store.restoreSession(true)).resolves.toBe(false)

    expect(store.isLoggedIn).toBe(false)
    expect(localStorage.getItem('access_token')).toBeNull()
    expect(localStorage.getItem('user_info')).toBeNull()
  })
})
