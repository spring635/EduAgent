import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Profile from './Profile.vue'

const route = reactive({ query: {}, fullPath: '/profile' })
const mocks = vi.hoisted(() => ({
  getMyProfile: vi.fn(),
  getProfileUpdateLogs: vi.fn(),
  push: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: mocks.push }),
}))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({ ensureValidSession: () => true }),
}))
vi.mock('@/api/profile', () => ({
  profileApi: {
    getMyProfile: mocks.getMyProfile,
    getProfileUpdateLogs: mocks.getProfileUpdateLogs,
  },
}))

function profileFixture() {
  return {
    goal_summary: '掌握完整 RAG 工程开发流程',
    ability_profile: {
      strong_points: ['Python 后端开发'],
      weak_points: ['检索效果评估'],
      ability_scores: [{ dimension: 'Python 后端开发', score: 80 }],
    },
    preference_tags: [{ label: '项目实践优先', type: 'method' as const }],
    learning_path: [],
    improvement_suggestions: [],
    recommended_courses: [],
    updated_at: '2026-08-10T08:00:00Z',
    basic_profile: {
      education_level: '本科',
      major: '后端开发者',
      skill_tags: ['Python', 'FastAPI'],
      project_experience: '有完整项目经验',
      target_level: '独立交付项目',
      learning_preference: ['项目实践优先'],
      weekly_time: '每周 8 小时',
      current_level: '有基础',
      recommended_difficulty: '中级到进阶',
      profile_source: 'questionnaire',
      last_diagnosis_at: '2026-08-10T08:00:00Z',
    },
  }
}

describe('Profile view', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    route.query = {}
    mocks.push.mockReset()
    mocks.getMyProfile.mockReset().mockResolvedValue(profileFixture())
    mocks.getProfileUpdateLogs.mockReset().mockResolvedValue({
      items: [
        { id: 1, profile_id: 1, update_type: 'questionnaire_resubmitted', summary: '', created_at: '' },
        { id: 2, profile_id: 1, update_type: 'feedback_loop:test_completed', summary: '', created_at: '' },
      ],
      page: 1,
      page_size: 100,
      total: 2,
    })
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('renders the complete profile from real public fields without inventing unmeasured abilities', async () => {
    const wrapper = mount(Profile)
    await flushPromises()

    expect(wrapper.get('h1').text()).toBe('学习画像')
    expect(wrapper.text()).toContain('基础情况')
    expect(wrapper.text()).toContain('能力观察')
    expect(wrapper.text()).toContain('画像来源')
    expect(wrapper.text()).toContain('后端开发者')
    expect(wrapper.text()).toContain('有基础')
    expect(wrapper.text()).toContain('掌握完整 RAG 工程开发流程')
    expect(wrapper.text()).toContain('项目实践优先')
    expect(wrapper.text()).toContain('Python 后端开发')
    expect(wrapper.text()).toContain('检索效果评估')
    expect(wrapper.text()).toContain('暂无明确记录')
    expect(wrapper.text()).not.toContain('企业知识运营')
  })

  it('derives public source labels from the real profile and update-log types', async () => {
    const wrapper = mount(Profile)
    await flushPromises()

    expect(wrapper.text()).toContain('问卷')
    expect(wrapper.text()).toContain('实际学习活动')
    expect(wrapper.text()).not.toContain('questionnaire_resubmitted')
    expect(wrapper.text()).not.toContain('feedback_loop:test_completed')
  })

  it('uses the only primary action to improve the profile through the questionnaire', async () => {
    const wrapper = mount(Profile)
    await flushPromises()

    expect(wrapper.text()).not.toContain('保存画像')
    expect(wrapper.text()).not.toContain('根据画像生成课程')
    await wrapper.get('[data-testid="improve-profile"]').trigger('click')
    expect(mocks.push).toHaveBeenCalledWith('/questionnaire')
  })

  it('uses deterministic data only for the explicit development visual fixture', async () => {
    vi.stubEnv('VITE_VISUAL_FIXTURES', 'true')
    route.query = { __visual: 'profile-complete' }

    const wrapper = mount(Profile)
    await flushPromises()

    expect(mocks.getMyProfile).not.toHaveBeenCalled()
    expect(mocks.getProfileUpdateLogs).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Python / 后端开发者')
    expect(wrapper.text()).toContain('企业知识运营')
    expect(wrapper.text()).toContain('2026-08-10')
  })
})
