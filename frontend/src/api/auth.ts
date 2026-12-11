import { api, clearAuthStorage } from './request'
import { authMockAdapter } from './mock-adapter/auth.mock-adapter'
import { isMockEnabled } from './mock-switch'
import type { UserRole } from './types'

export interface RegisterPayload {
  username: string
  password: string
  email?: string
  phone?: string
}

export interface RegisterResult {
  user_id: number
  username: string
}

export interface LoginPayload {
  account: string
  password: string
}

export interface AuthUser {
  id: number
  username: string
  role: UserRole
  nickname?: string
  avatar_url?: string | null
  email?: string | null
  phone?: string | null
}

export interface LoginResult {
  access_token: string
  token_type: string
  expires_in: number
  user: AuthUser
  is_first_login: boolean
  need_profile_questionnaire: boolean
}

export function register(payload: RegisterPayload) {
  if (isMockEnabled('auth')) {
    return authMockAdapter.registerMock(payload)
  }

  return api.post<RegisterResult>('/auth/register', payload)
}

export async function login(payload: LoginPayload) {
  if (isMockEnabled('auth')) {
    return authMockAdapter.loginMock(payload)
  }

  const result = await api.post<LoginResult>('/auth/login', payload)
  return result
}

export function getCurrentUser() {
  if (isMockEnabled('auth')) {
    return authMockAdapter.getCurrentUserMock()
  }
  return api.get<AuthUser>('/auth/me')
}

export interface AccountUpdatePayload {
  nickname?: string | null
  avatar_url?: string | null
  email?: string | null
  phone?: string | null
}

export interface PasswordChangePayload {
  current_password: string
  new_password: string
}

export function updateCurrentUser(payload: AccountUpdatePayload) {
  return api.patch<AuthUser>('/auth/me', payload)
}

export function changePassword(payload: PasswordChangePayload) {
  return api.post<null>('/auth/change-password', payload)
}

export async function logout() {
  try {
    if (!isMockEnabled('auth')) {
      await api.post<null>('/auth/logout')
    }
  } finally {
    clearAuthStorage()
  }
}

export const authApi = {
  register,
  login,
  getCurrentUser,
  updateCurrentUser,
  changePassword,
  logout,
}
