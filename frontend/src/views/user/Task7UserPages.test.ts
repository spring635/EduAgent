import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import TutorView from './TutorView.vue'
import Recommendations from './Recommendations.vue'
import LearningNotes from './LearningNotes.vue'
import WrongAnswers from './WrongAnswers.vue'
import UserSettings from './UserSettings.vue'
import UserNotFound from './UserNotFound.vue'

const mocks = vi.hoisted(() => ({
  getSessions: vi.fn(),
  getRecommendations: vi.fn(),
  getDecisionEvents: vi.fn(),
  actOnRecommendation: vi.fn(),
  getNotes: vi.fn(),
  createNote: vi.fn(),
  updateNote: vi.fn(),
  deleteNote: vi.fn(),
  getWrongAnswers: vi.fn(),
  updateWrongAnswer: vi.fn(),
  getCurrentUser: vi.fn(),
  updateCurrentUser: vi.fn(),
  changePassword: vi.fn(),
  push: vi.fn(),
  back: vi.fn(),
  restoreSession: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { courseId: '7' }, query: {}, fullPath: '/courses/7/tutor' }),
  useRouter: () => ({ push: mocks.push, back: mocks.back }),
}))
vi.mock('@/api/tutor', () => ({
  tutorApi: { getSessions: mocks.getSessions },
}))
vi.mock('@/api/learning', () => ({
  getTask7Recommendations: mocks.getRecommendations,
  getTask7DecisionEvents: mocks.getDecisionEvents,
  actOnTask7Recommendation: mocks.actOnRecommendation,
  getLearningNotes: mocks.getNotes,
  createLearningNote: mocks.createNote,
  updateLearningNote: mocks.updateNote,
  deleteLearningNote: mocks.deleteNote,
  getWrongAnswers: mocks.getWrongAnswers,
  updateWrongAnswer: mocks.updateWrongAnswer,
}))
vi.mock('@/api/auth', () => ({
  authApi: {
    getCurrentUser: mocks.getCurrentUser,
    updateCurrentUser: mocks.updateCurrentUser,
    changePassword: mocks.changePassword,
  },
}))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({ restoreSession: mocks.restoreSession, ensureValidSession: () => true }),
}))

const pageStubs = {
  PageHeader: { template: '<section><slot /><slot name="actions" /></section>' },
  ContentCard: { template: '<section><slot name="header" /><slot /><slot name="footer" /></section>' },
  EmptyState: { props: ['title', 'description'], template: '<section>{{ title }}{{ description }}<slot name="action" /></section>' },
  ActionButton: { template: '<button><slot /></button>' },
  TutorSessionList: { template: '<div />' },
  TutorConversation: { template: '<div />' },
  TutorComposer: { template: '<div />' },
  RecommendationCard: { template: '<div />' },
  RecommendationHistory: { template: '<div />' },
  LearningNoteCard: { template: '<div />' },
  LearningNoteEditor: { template: '<div />' },
  WrongAnswerCard: { template: '<div />' },
  WrongAnswerFilters: { template: '<div />' },
  AccountProfileForm: { template: '<div />' },
  PasswordChangeForm: { template: '<div />' },
  'el-skeleton': { template: '<div />' },
  'el-input': { template: '<div />' },
  'el-input-number': { template: '<div />' },
  'el-button': { template: '<button><slot /></button>' },
}

const mountOptions = { global: { directives: { loading: () => undefined }, stubs: pageStubs } }

describe('Task7 user pages', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getSessions.mockResolvedValue({ items: [] })
    mocks.getRecommendations.mockResolvedValue({ items: [] })
    mocks.getNotes.mockResolvedValue({ items: [] })
    mocks.getWrongAnswers.mockResolvedValue({ items: [] })
    mocks.getCurrentUser.mockResolvedValue({ id: 1, username: 'learner', nickname: '学习者', role: 'user', email: null, phone: null, avatar_url: null })
  })

  it('loads the Tutor empty session state from its server API', async () => {
    const wrapper = shallowMount(TutorView, mountOptions)
    await flushPromises()

    expect(mocks.getSessions).toHaveBeenCalledWith(7)
    expect(wrapper.text()).toContain('新建对话')
  })

  it('shows the verified recommendation empty state without local examples', async () => {
    const wrapper = shallowMount(Recommendations, mountOptions)
    await flushPromises()

    expect(mocks.getRecommendations).toHaveBeenCalledWith({ page: 1, page_size: 50 })
    expect(wrapper.text()).toContain('暂无经验证的动态推荐')
  })

  it('loads notes and wrong answers through their private APIs', async () => {
    const notes = shallowMount(LearningNotes, mountOptions)
    const wrongAnswers = shallowMount(WrongAnswers, mountOptions)
    await flushPromises()

    expect(mocks.getNotes).toHaveBeenCalledWith(expect.objectContaining({ page: 1, page_size: 100 }))
    expect(mocks.getWrongAnswers).toHaveBeenCalledWith(expect.objectContaining({ page: 1, page_size: 100 }))
    expect(notes.text()).toContain('还没有学习笔记')
    expect(wrongAnswers.text()).toContain('暂时没有错题')
  })

  it('loads settings from /auth/me instead of local account data', async () => {
    const wrapper = shallowMount(UserSettings, mountOptions)
    await flushPromises()

    expect(mocks.getCurrentUser).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('不使用浏览器本地清空来伪造删除结果')
  })

  it('provides a recoverable user-side 404 page', () => {
    const wrapper = shallowMount(UserNotFound, mountOptions)
    expect(wrapper.text()).toContain('页面不存在')
    expect(wrapper.text()).toContain('返回首页')
    expect(wrapper.text()).toContain('返回上一页')
  })
})
