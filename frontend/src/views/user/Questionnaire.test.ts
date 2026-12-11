import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Questionnaire from './Questionnaire.vue'
import type { QuestionnaireConfig } from '@/types/profile'

const route = reactive({
  fullPath: '/questionnaire',
  query: {} as Record<string, string>,
})
const mocks = vi.hoisted(() => ({
  getQuestionnaire: vi.fn(),
  submitQuestionnaireAndRefresh: vi.fn(),
  push: vi.fn(),
  replace: vi.fn(),
  ensureValidSession: vi.fn(() => true),
}))

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('vue-router')>()
  return {
    ...actual,
    useRoute: () => route,
    useRouter: () => ({ push: mocks.push, replace: mocks.replace }),
  }
})
vi.mock('@/api/profile', () => ({
  profileApi: { getQuestionnaire: mocks.getQuestionnaire },
}))
vi.mock('@/stores/profile', () => ({
  useProfileStore: () => ({ submitQuestionnaireAndRefresh: mocks.submitQuestionnaireAndRefresh }),
}))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({ ensureValidSession: mocks.ensureValidSession }),
}))

enableAutoUnmount(afterEach)

const config: QuestionnaireConfig = {
  version: 'v1.0',
  questions: [
    { key: 'education', title: '你的学历阶段是？', type: 'single', required: true, options: ['本科', '研究生'] },
    { key: 'major', title: '你的专业方向是？', type: 'text', required: false },
    { key: 'skills', title: '你已掌握哪些技能？', type: 'multiple', required: true, options: ['Python', '数据库'] },
    { key: 'experience', title: '你的项目经验情况是？', type: 'single', required: false, options: ['暂无', '有经验'] },
    { key: 'goal', title: '你当前最想达成的学习目标是什么？', type: 'text', required: true },
    { key: 'time', title: '你每周可投入多少学习时间？', type: 'single', required: true, options: ['3-5小时', '5-10小时'] },
  ],
}

describe('Questionnaire onboarding', () => {
  beforeEach(() => {
    route.query = {}
    mocks.getQuestionnaire.mockReset().mockResolvedValue(config)
    mocks.submitQuestionnaireAndRefresh.mockReset().mockResolvedValue({})
    mocks.push.mockReset()
    mocks.replace.mockReset()
    mocks.ensureValidSession.mockReset().mockReturnValue(true)
    window.scrollTo = vi.fn()
    vi.unstubAllEnvs()
  })

  it('uses a three-step wizard without preselecting production answers', async () => {
    const wrapper = mount(Questionnaire)
    await flushPromises()

    expect(wrapper.get('[data-testid="questionnaire-step"]').text()).toContain('1 / 3')
    expect(wrapper.findAll('[data-testid="questionnaire-question"]')).toHaveLength(2)
    expect(wrapper.text()).toContain('你的学历阶段是？')
    expect(wrapper.text()).not.toContain('你已掌握哪些技能？')
    expect(wrapper.findAll('[data-testid="questionnaire-option"]')
      .every((option) => option.attributes('data-selected') === 'false')).toBe(true)
    expect(wrapper.get('[data-testid="questionnaire-next"]').attributes('disabled')).toBeDefined()
  })

  it('validates only the current step and preserves answers between steps', async () => {
    const wrapper = mount(Questionnaire)
    await flushPromises()

    await wrapper.findAll('[data-testid="questionnaire-option"]')[0].trigger('click')
    expect(wrapper.get('[data-testid="questionnaire-next"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('[data-testid="questionnaire-next"]').trigger('click')

    expect(wrapper.get('[data-testid="questionnaire-step"]').text()).toContain('2 / 3')
    expect(wrapper.text()).toContain('你已掌握哪些技能？')
    await wrapper.get('[data-testid="questionnaire-back"]').trigger('click')
    expect(wrapper.findAll('[data-testid="questionnaire-option"]')[0].attributes('data-selected')).toBe('true')
  })

  it('submits real questionnaire keys on the final step and opens the profile', async () => {
    const wrapper = mount(Questionnaire)
    await flushPromises()

    await wrapper.findAll('[data-testid="questionnaire-option"]')[0].trigger('click')
    await wrapper.get('[data-testid="questionnaire-next"]').trigger('click')
    await wrapper.findAll('[data-testid="questionnaire-option"]')[0].trigger('click')
    await wrapper.get('[data-testid="questionnaire-next"]').trigger('click')
    await wrapper.get('[data-testid="questionnaire-text-input"]').setValue('完成 RAG 项目')
    await wrapper.findAll('[data-testid="questionnaire-option"]')[0].trigger('click')
    await wrapper.get('[data-testid="questionnaire-submit"]').trigger('click')
    await flushPromises()

    expect(mocks.submitQuestionnaireAndRefresh).toHaveBeenCalledWith({
      questionnaire_version: 'v1.0',
      answers: {
        education: '本科',
        major: '',
        skills: ['Python'],
        experience: '',
        goal: '完成 RAG 项目',
        time: '3-5小时',
      },
    })
    expect(mocks.push).toHaveBeenCalledWith('/profile')
  })

  it('lets the learner postpone without fabricating a profile', async () => {
    route.query = { redirect: '/generation/0' }
    const wrapper = mount(Questionnaire)
    await flushPromises()

    await wrapper.get('[data-testid="questionnaire-skip"]').trigger('click')

    expect(mocks.submitQuestionnaireAndRefresh).not.toHaveBeenCalled()
    expect(mocks.replace).toHaveBeenCalledWith('/generation/0')
  })

  it('uses the explicit development fixture without requesting the questionnaire API', async () => {
    vi.stubEnv('VITE_VISUAL_FIXTURES', 'true')
    route.query = { __visual: 'profile-questionnaire' }
    const wrapper = mount(Questionnaire)
    await flushPromises()

    expect(mocks.getQuestionnaire).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="questionnaire-step"]').text()).toContain('1 / 3')
    expect(wrapper.text()).toContain('你目前对 RAG 的了解程度？')
    expect(wrapper.findAll('[data-testid="questionnaire-option"]')[0].attributes('data-selected')).toBe('true')
  })
})
