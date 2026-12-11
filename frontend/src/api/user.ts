import { api } from './request'
import type { UserRole, UserStatus } from './types'

export interface UserInfo {
  id: number
  username: string
  nickname?: string
  role: UserRole
  avatar_url?: string | null
  email?: string
  phone?: string
  status?: UserStatus
}

export interface UpdateUserInfoPayload {
  nickname?: string
  avatar_url?: string | null
  email?: string
  phone?: string
}

export function getUserInfo() {
  return api.get<UserInfo>('/user/info')
}

export function updateUserInfo(payload: UpdateUserInfoPayload) {
  return api.put<UserInfo>('/user/info', payload)
}

export const userApi = {
  getUserInfo,
  updateUserInfo,
}
