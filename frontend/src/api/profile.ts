import { api } from './request'
import { isMockEnabled } from './mock-switch'
import { profileMockAdapter } from './mock-adapter/profile.mock-adapter'
import { localizeProfileDimensionLabel } from '@/utils/profile-display'
import type { PaginationParams, PaginatedData } from './types'
import type { AbilityScore, ProfileResult, QuestionnaireAnswers, QuestionnaireConfig } from '@/types/profile'

export interface SubmitQuestionnairePayload {
  questionnaire_version: string
  answers: Partial<QuestionnaireAnswers> | Record<string, string | string[]>
}

export interface SubmitQuestionnaireResult {
  profile_id: number
  current_level: string
  weak_points: string[]
  recommended_difficulty: string
}

export interface LearningProfile {
  profile_id: number
  education_level: string
  major: string
  grade: string
  skill_tags: string[]
  project_experience: string
  learning_goal: string
  target_level: string
  learning_preference: unknown
  weekly_time: string
  current_level: string
  /** 后端不同画像来源存的是不同形状（数值 / null / 字符串档位 / 元数据键），运行时需净化。 */
  ability_scores: Record<string, unknown>
  weak_points: string[]
  strong_points: string[]
  recommended_difficulty: string
  profile_source: string
  last_diagnosis_at: string
  updated_at: string
}

export interface ProfileUpdateLog {
  id: number
  profile_id: number
  update_type: string
  summary: string
  created_at: string
}

export interface RagDemoProfile {
  seed_key: string
  profile_name: string
  domain: string
  learning_goal: string
  background: string
  weak_points: string[]
  learning_preference: Record<string, unknown>
  recommended_difficulty: string
  personalized_outline: string[]
  resource_difficulty: string
  practice_task: Record<string, unknown>
  assessment_method: string
  learning_path_advice: string
  available: boolean
  profile_source: 'seed'
  content_source: 'seed'
  seed_version: string
  public_demo_course_id: number | null
}

export interface RagDemoCatalog {
  enabled: boolean
  seed_family: string
  seed_version: string
  profiles: RagDemoProfile[]
}

function normalizePublicPreference(value: unknown): string[] {
  const values: unknown[] = Array.isArray(value)
    ? value
    : value && typeof value === 'object'
      ? Object.values(value as Record<string, unknown>).flatMap((item) => (
          Array.isArray(item) ? item : [item]
        ))
      : [value]

  return [...new Set(
    values
      .filter((item): item is string => typeof item === 'string')
      .map((item) => item.trim())
      .filter(Boolean),
  )]
}

/** ability_scores 里的非评分元数据键（seed 契约版本等），不作为能力维度展示。 */
const ABILITY_SCORE_META_KEYS = new Set(['contract_version'])

/**
 * 后端 learner_profile.ability_scores 的形状随画像来源不同：
 * - 问卷轨：{ "Python": 75, ... }（数值，可直接展示）
 * - seed / 竞赛轨：{ contract_version: "phase4.rag.v1", concept_understanding: null, ... }
 *   或 { python: "intermediate", ... }（字符串档位，无数值语义）
 * 这里只保留可用的数值型评分，过滤元数据键与非数值，避免页面算出 NaN / 全 0 雷达图。
 */
function toAbilityScores(raw: Record<string, unknown> | null | undefined): AbilityScore[] {
  if (!raw || typeof raw !== 'object') {
    return []
  }

  const scores: AbilityScore[] = []
  for (const [rawDimension, rawScore] of Object.entries(raw)) {
    const dimension = localizeProfileDimensionLabel(String(rawDimension).trim())
    if (!dimension || ABILITY_SCORE_META_KEYS.has(rawDimension) || rawDimension.startsWith('_')) {
      continue
    }
    // null / undefined / 空字符串会被 Number() 归零成假评分，必须先排除
    if (rawScore === null || rawScore === undefined || rawScore === '') {
      continue
    }
    const score = typeof rawScore === 'number' ? rawScore : Number(rawScore)
    if (!Number.isFinite(score)) {
      continue
    }
    scores.push({ dimension, score: Math.max(0, Math.min(100, Math.round(score))) })
  }
  return scores
}

function toProfileResult(profile: LearningProfile | ProfileResult): ProfileResult {
  if ('goal_summary' in profile) {
    return profile
  }

  const preferences = normalizePublicPreference(profile.learning_preference)
  const strongPoints = profile.strong_points?.length
    ? profile.strong_points
    : profile.skill_tags

  return {
    goal_summary: profile.learning_goal,
    ability_profile: {
      strong_points: strongPoints,
      weak_points: profile.weak_points,
      ability_scores: toAbilityScores(profile.ability_scores),
    },
    preference_tags: preferences.map((label) => ({ label, type: 'method' })),
    learning_path: [],
    improvement_suggestions: [],
    recommended_courses: [],
    updated_at: profile.updated_at,
    basic_profile: {
      education_level: profile.education_level || '',
      major: profile.major || '',
      grade: profile.grade || '',
      skill_tags: profile.skill_tags || [],
      project_experience: profile.project_experience || '',
      target_level: profile.target_level || '',
      learning_preference: preferences,
      weekly_time: profile.weekly_time || '',
      current_level: profile.current_level || '',
      recommended_difficulty: profile.recommended_difficulty || '',
      profile_source: profile.profile_source || '',
      last_diagnosis_at: profile.last_diagnosis_at || '',
    },
  }
}

export function getQuestionnaire() {
  if (isMockEnabled('profile')) {
    return profileMockAdapter.getMockQuestionnaire()
  }

  return api.get<QuestionnaireConfig>('/profile/questionnaire')
}

export function submitQuestionnaire(payload: SubmitQuestionnairePayload) {
  if (isMockEnabled('profile')) {
    return profileMockAdapter.submitMockQuestionnaire(payload)
  }

  return api.post<SubmitQuestionnaireResult>('/profile/questionnaire', payload)
}

export async function getMyProfile() {
  if (isMockEnabled('profile')) {
    return profileMockAdapter.getMockMyProfile()
  }

  const profile = await api.get<LearningProfile | ProfileResult>('/profile/me')
  return toProfileResult(profile)
}

export function getProfileUpdateLogs(params?: PaginationParams) {
  if (isMockEnabled('profile')) {
    return profileMockAdapter.getMockProfileUpdateLogs(params)
  }

  return api.get<PaginatedData<ProfileUpdateLog>>('/profile/update-logs', params)
}

export function getRagDemoProfiles() {
  return api.get<RagDemoCatalog>('/profiles/rag-demo')
}

export const profileApi = {
  getQuestionnaire,
  submitQuestionnaire,
  getMyProfile,
  getProfileUpdateLogs,
  getRagDemoProfiles,
}
