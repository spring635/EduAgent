// This file is only used by service-level mock fallback before the backend is ready.
import type { LoginPayload, LoginResult, RegisterPayload, RegisterResult } from '../auth'

const USER_INFO_STORAGE_KEY = 'user_info'

function cloneMock<T>(data: T): T {
  return JSON.parse(JSON.stringify(data)) as T
}

function resolveMock<T>(data: T): Promise<T> {
  return Promise.resolve(cloneMock(data))
}

function getMockRole(account: string): LoginResult['user']['role'] {
  return account.toLowerCase().includes('admin') ? 'admin' : 'user'
}

export function loginMock(payload: LoginPayload): Promise<LoginResult> {
  const account = payload.account.trim()
  const role = getMockRole(account)

  return resolveMock({
    access_token: `mock_access_token_${role}_${Date.now()}`,
    token_type: 'Bearer',
    expires_in: 7200,
    user: {
      id: role === 'admin' ? 1 : 1001,
      username: account,
      role,
      nickname: role === 'admin' ? 'Admin' : account,
      avatar_url: null,
    },
    is_first_login: false,
    need_profile_questionnaire: false,
  })
}

export function registerMock(payload: RegisterPayload): Promise<RegisterResult> {
  return resolveMock({
    user_id: Date.now(),
    username: payload.username.trim(),
  })
}

/**
 * Mock sessions are deliberately local-only.  Route restoration calls
 * ``/auth/me`` after login, so this supplies the same persisted mock identity
 * instead of accidentally crossing into the real backend.
 */
export function getCurrentUserMock(): Promise<LoginResult['user']> {
  if (typeof localStorage === 'undefined') {
    return Promise.reject(new Error('mock_auth_session_missing'))
  }

  const raw = localStorage.getItem(USER_INFO_STORAGE_KEY)
  if (!raw) return Promise.reject(new Error('mock_auth_session_missing'))

  try {
    const value: unknown = JSON.parse(raw)
    if (!value || typeof value !== 'object') {
      throw new Error('mock_auth_session_invalid')
    }
    const candidate = value as Record<string, unknown>
    const id = candidate.id
    const username = candidate.username
    const role = candidate.role
    if (
      typeof id !== 'number'
      || !Number.isFinite(id)
      || typeof username !== 'string'
      || !username.trim()
      || (role !== 'user' && role !== 'admin')
    ) {
      throw new Error('mock_auth_session_invalid')
    }

    return resolveMock({
      id,
      username: username.trim(),
      role,
      nickname: typeof candidate.nickname === 'string' ? candidate.nickname : undefined,
      avatar_url: typeof candidate.avatar_url === 'string' ? candidate.avatar_url : null,
    })
  } catch {
    return Promise.reject(new Error('mock_auth_session_invalid'))
  }
}

export const authMockAdapter = {
  loginMock,
  registerMock,
  getCurrentUserMock,
}
