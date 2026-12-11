import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { ApiRequestError } from '@/api/request'
import { profileApi, type SubmitQuestionnairePayload } from '@/api/profile'
import type { ProfileResult } from '@/types/profile'
import type { UserProfileSummary } from '@/types/generation'
import { localizeProfileDisplayLabel } from '@/utils/profile-display'

export const PROFILE_UPDATED_EVENT = 'profile:updated'

function hasText(value: string | null | undefined) {
  return typeof value === 'string' && value.trim().length > 0
}

function toPreferenceText(profile: ProfileResult | null) {
  return profile?.preference_tags
    .map((tag) => localizeProfileDisplayLabel(tag.label))
    .filter(Boolean)
    .join('、') || ''
}

function toRecommendationText(profile: ProfileResult | null) {
  const currentPath = profile?.learning_path.find((node) => node.status === 'current')
  if (currentPath) {
    return currentPath.title
  }

  return profile?.recommended_courses.map((course) => course.title).filter(Boolean).join('、') || ''
}

function inferLevel(profile: ProfileResult | null) {
  const scores = profile?.ability_profile.ability_scores ?? []
  if (scores.length === 0) {
    return profile?.recommended_courses[0]?.difficulty || ''
  }

  const average = scores.reduce((sum, item) => sum + item.score, 0) / scores.length
  if (average >= 80) return '高阶能力'
  if (average >= 60) return '进阶能力'
  if (average >= 40) return '基础能力'
  return '入门能力'
}

function emitProfileUpdated(profile: ProfileResult | null) {
  if (typeof window === 'undefined') return
  window.dispatchEvent(new CustomEvent(PROFILE_UPDATED_EVENT, { detail: profile }))
}

export const useProfileStore = defineStore('profile', () => {
  const profileData = ref<ProfileResult | null>(null)
  const profileLoading = ref(false)
  const profileError = ref('')
  const needsQuestionnaire = ref(false)
  const needsLogin = ref(false)
  const revision = ref(0)

  const hasProfileSummary = computed(() => {
    const profile = profileData.value
    if (!profile) return false

    return (
      hasText(profile.goal_summary) ||
      profile.ability_profile.strong_points.length > 0 ||
      profile.ability_profile.weak_points.length > 0 ||
      profile.preference_tags.length > 0 ||
      profile.learning_path.length > 0 ||
      profile.recommended_courses.length > 0
    )
  })

  const generationProfileSummary = computed<UserProfileSummary>(() => ({
    goal: profileData.value?.goal_summary || '',
    level: inferLevel(profileData.value),
    strengths: profileData.value?.ability_profile.strong_points ?? [],
    weaknesses: profileData.value?.ability_profile.weak_points ?? [],
    preference: toPreferenceText(profileData.value),
    recommendation: toRecommendationText(profileData.value),
  }))

  function setProfile(profile: ProfileResult | null) {
    profileData.value = profile
    needsQuestionnaire.value = false
    needsLogin.value = false
    profileError.value = ''
    revision.value += 1
    emitProfileUpdated(profile)
  }

  function clearProfile() {
    profileData.value = null
    revision.value += 1
    emitProfileUpdated(null)
  }

  function showLoginRequired(message = '当前为游客浏览状态，请登录后查看你的学习画像。') {
    clearProfile()
    needsLogin.value = true
    needsQuestionnaire.value = false
    profileError.value = message
  }

  async function loadProfile(options: { force?: boolean } = {}) {
    if (profileData.value && !options.force) {
      return profileData.value
    }

    profileLoading.value = true
    profileError.value = ''
    needsQuestionnaire.value = false
    needsLogin.value = false

    try {
      const profile = await profileApi.getMyProfile()
      setProfile(profile)
      return profile
    } catch (error) {
      clearProfile()
      if (error instanceof ApiRequestError && error.status === 401) {
        needsLogin.value = true
        profileError.value = '登录状态已失效，请重新登录后查看学习画像。'
        return null
      }
      if (error instanceof ApiRequestError && error.status === 404) {
        needsQuestionnaire.value = true
        profileError.value = error.message || '请先完成学习问卷，提交后系统会生成你的学习画像。'
        return null
      }

      profileError.value = error instanceof Error ? error.message : '画像加载失败，请稍后重试。'
      return null
    } finally {
      profileLoading.value = false
    }
  }

  async function refreshProfile() {
    return loadProfile({ force: true })
  }

  async function submitQuestionnaireAndRefresh(payload: SubmitQuestionnairePayload) {
    const result = await profileApi.submitQuestionnaire(payload)
    await refreshProfile()
    return result
  }

  return {
    profileData,
    profileLoading,
    profileError,
    needsQuestionnaire,
    needsLogin,
    revision,
    hasProfileSummary,
    generationProfileSummary,
    setProfile,
    clearProfile,
    showLoginRequired,
    loadProfile,
    refreshProfile,
    submitQuestionnaireAndRefresh,
  }
})
