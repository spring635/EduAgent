import { createPinia, setActivePinia } from 'pinia'
import { shallowMount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import GenerationInitialPanel from './GenerationInitialPanel.vue'
import { useProfileStore } from '@/stores/profile'

const routeQuery: Record<string, string> = {}
const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  promptLoginRequired: vi.fn(),
  warning: vi.fn(),
  sessionValid: false,
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: routeQuery }),
  useRouter: () => ({ push: mocks.push }),
}))

vi.mock('@/stores/user', () => ({
  useUserStore: () => ({
    isLoggedIn: mocks.sessionValid,
    ensureValidSession: () => mocks.sessionValid,
  }),
}))

vi.mock('@/utils/login-required', () => ({
  promptLoginRequired: mocks.promptLoginRequired,
}))

vi.mock('element-plus', () => ({ ElMessage: { warning: mocks.warning } }))

vi.mock('@/api/profile', () => ({
  profileApi: { getMyProfile: vi.fn().mockRejectedValue(new Error('mocked')) },
}))

describe('GenerationInitialPanel', () => {
  beforeEach(() => {
    localStorage.clear()
    mocks.push.mockReset()
    mocks.promptLoginRequired.mockReset()
    mocks.warning.mockReset()
    mocks.sessionValid = false
    Object.keys(routeQuery).forEach((key) => delete routeQuery[key])
    setActivePinia(createPinia())
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('renders the approved initial state without invented progress or recent tasks', () => {
    const text = shallowMount(GenerationInitialPanel, {
      props: {
        modelValue: '',
        submitting: false,
        clarificationQuestions: [],
      },
    }).text()

    expect(text).toContain('生成个性化课程')
    expect(text).toContain('课程将如何生成')
    expect(text).not.toContain('0%')
    expect(text).not.toContain('生成中')
    expect(text).not.toContain('最近任务')
  })

  it('uses the deterministic learner profile only in the explicit visual fixture', () => {
    vi.stubEnv('VITE_VISUAL_FIXTURES', 'true')
    routeQuery.__visual = 'generation-initial'
    const text = shallowMount(GenerationInitialPanel, {
      props: {
        modelValue: '',
        submitting: false,
        clarificationQuestions: [],
      },
    }).text()

    expect(text).toContain('Python / 后端开发者')
    expect(text).toContain('已有基础')
    expect(text).toContain('偏好项目实战')
  })

  it('shows an honest profile empty state instead of hard-coded learner details', () => {
    const text = shallowMount(GenerationInitialPanel, {
      props: {
        modelValue: '',
        submitting: false,
        clarificationQuestions: [],
      },
    }).text()

    expect(text).toContain('暂未获取到学习画像')
    expect(text).not.toContain('Python / 后端开发者')
    expect(text).not.toContain('偏好项目实战')
  })

  it('localizes known profile codes without changing the stored profile contract', () => {
    const profileStore = useProfileStore()
    profileStore.setProfile({
      goal_summary: '完成验收流程',
      ability_profile: {
        strong_points: ['Python'],
        weak_points: [],
        ability_scores: [{ dimension: '工程能力', score: 70 }],
      },
      preference_tags: [
        { label: 'project_based', type: 'method' },
        { label: 'step_by_step', type: 'style' },
        { label: 'slides', type: 'output' },
        { label: 'practice', type: 'output' },
        { label: 'test', type: 'output' },
        { label: 'completed_acceptance_flow', type: 'method' },
      ],
      learning_path: [],
      improvement_suggestions: [],
      recommended_courses: [],
      updated_at: '2026-08-13T00:00:00Z',
    })

    const text = shallowMount(GenerationInitialPanel, {
      props: {
        modelValue: '',
        submitting: false,
        clarificationQuestions: [],
      },
    }).text()

    expect(text).toContain('项目驱动')
    expect(text).toContain('分步学习')
    expect(text).toContain('课件学习')
    expect(text).toContain('实操练习')
    expect(text).toContain('阶段测评')
    expect(text).toContain('完整验收流程')
    expect(text).not.toContain('project_based')
    expect(profileStore.profileData?.preference_tags[0].label).toBe('project_based')
  })

  it('fills a preset and submits the current goal through component events', async () => {
    const wrapper = shallowMount(GenerationInitialPanel, {
      props: {
        modelValue: '',
        submitting: false,
        clarificationQuestions: [],
      },
    })

    await wrapper.get('[data-testid="generation-preset"]').trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['零基础理解 RAG 完整流程'])

    await wrapper.setProps({ modelValue: '构建真实 RAG API' })
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('submit')).toEqual([['构建真实 RAG API']])
  })

  it('warns the learner to enter content before starting generation', async () => {
    const wrapper = shallowMount(GenerationInitialPanel, {
      props: {
        modelValue: '   ',
        submitting: false,
        clarificationQuestions: [],
      },
    })

    await wrapper.get('form').trigger('submit')

    expect(mocks.warning).toHaveBeenCalledWith('请输入想要学习的内容')
    expect(wrapper.emitted('submit')).toBeUndefined()
  })

  it('prompts signed-out users before completing the learner profile', async () => {
    mocks.sessionValid = false
    const wrapper = shallowMount(GenerationInitialPanel, {
      props: {
        modelValue: '',
        submitting: false,
        clarificationQuestions: [],
      },
    })

    await wrapper.get('[data-testid="improve-profile"]').trigger('click')

    expect(mocks.promptLoginRequired).toHaveBeenCalledTimes(1)
    expect(mocks.push).not.toHaveBeenCalled()
  })

  it('opens the questionnaire directly when the learner is signed in', async () => {
    mocks.sessionValid = true
    const wrapper = shallowMount(GenerationInitialPanel, {
      props: {
        modelValue: '',
        submitting: false,
        clarificationQuestions: [],
      },
    })

    await wrapper.get('[data-testid="improve-profile"]').trigger('click')

    expect(mocks.push).toHaveBeenCalledWith('/questionnaire')
    expect(mocks.promptLoginRequired).not.toHaveBeenCalled()
  })
})
