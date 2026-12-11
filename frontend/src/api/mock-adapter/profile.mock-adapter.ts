// 该文件仅用于后端未完成时的 service 层 mock fallback。

import {
  mockProfileResult,
  questionnaireConfig,
} from '@/mock/profile.mock'
import type { ProfileResult, QuestionnaireConfig } from '@/types/profile'
import type { ProfileUpdateLog, SubmitQuestionnairePayload, SubmitQuestionnaireResult } from '../profile'
import type { PaginatedData, PaginationParams } from '../types'

function cloneMock<T>(data: T): T {
  return JSON.parse(JSON.stringify(data)) as T
}

function resolveMock<T>(data: T): Promise<T> {
  return Promise.resolve(cloneMock(data))
}

export function getMockQuestionnaire(): Promise<QuestionnaireConfig> {
  return resolveMock(questionnaireConfig)
}

export function submitMockQuestionnaire(
  payload: SubmitQuestionnairePayload,
): Promise<SubmitQuestionnaireResult> {
  const answers = payload.answers

  return resolveMock({
    profile_id: 1,
    current_level: typeof answers.current_level === 'string' ? answers.current_level : '',
    weak_points: mockProfileResult.ability_profile.weak_points,
    recommended_difficulty: mockProfileResult.recommended_courses[0]?.difficulty ?? '',
  })
}

export function getMockMyProfile(): Promise<ProfileResult> {
  return resolveMock(mockProfileResult)
}

export function getMockProfileUpdateLogs(
  _params?: PaginationParams,
): Promise<PaginatedData<ProfileUpdateLog>> {
  return resolveMock({
    items: [],
    page: 1,
    page_size: 10,
    total: 0,
  })
}

export const profileMockAdapter = {
  getMockQuestionnaire,
  submitMockQuestionnaire,
  getMockMyProfile,
  getMockProfileUpdateLogs,
}
