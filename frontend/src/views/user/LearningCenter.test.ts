import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import GenerationSourceNotice from '@/components/common/GenerationSourceNotice.vue'
import { generationSourceFixture } from '@/test/generation-source-fixture'
import LearningCenter from './LearningCenter.vue'

const mocks = vi.hoisted(() => ({
  getOverview: vi.fn(),
  push: vi.fn(),
  promptLoginRequired: vi.fn(),
  isLoggedIn: true,
}))
const routeQuery: Record<string, string> = {}
const source = generationSourceFixture({ content_source: 'seed', seed_involved: true })

vi.mock('vue-router', () => ({
  useRoute: () => ({ path: '/learning-center', fullPath: '/learning-center', query: routeQuery }),
  useRouter: () => ({ push: mocks.push }),
}))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({
    isLoggedIn: mocks.isLoggedIn,
    ensureValidSession: () => mocks.isLoggedIn,
  }),
}))
vi.mock('@/utils/login-required', () => ({
  promptLoginRequired: mocks.promptLoginRequired,
}))
vi.mock('@/api/learning', () => ({ learningApi: { getLearningCenterOverview: mocks.getOverview } }))

const baseOverview = {
  courses: [],
  stats: { totalCourses: 0, totalLearningTime: '', avgCorrectRate: 0, weakPoints: [] },
  pathStages: [],
  resourceEntries: [],
  todos: [],
  recommendations: [],
}

const currentCourse = {
  id: 7,
  title: '真实 RAG 课程',
  domain: 'AI',
  topic: 'RAG',
  difficulty: 'easy',
  difficultyLabel: '入门',
  summary: '真实课程摘要',
  status: 'learning' as const,
  statusLabel: '学习中',
  progress: 27,
  createdAt: '2026-07-14',
  updatedAt: '2026-07-14',
  isFavorite: false,
  tags: ['RAG'],
  generationSource: source,
}

function mountPage() {
  return shallowMount(LearningCenter, {
    global: {
      directives: { loading: () => undefined },
      stubs: { GenerationSourceNotice: false },
    },
  })
}

describe('LearningCenter', () => {
  beforeEach(() => {
    mocks.getOverview.mockReset()
    mocks.push.mockReset()
    mocks.promptLoginRequired.mockReset()
    mocks.isLoggedIn = true
    Object.keys(routeQuery).forEach((key) => delete routeQuery[key])
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('uses the shared user-page intro contract and requested copy', async () => {
    mocks.getOverview.mockResolvedValue(baseOverview)

    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.get('.ea-user-page-intro').classes()).toContain('learning-center-intro')
    expect(wrapper.get('#learning-center-title').text()).toBe('学习中心')
    expect(wrapper.get('.ea-user-page-intro p').text()).toBe(
      '继续当前学习，完成今天最重要的学习任务。',
    )
  })

  it('renders the real current-course progress and keeps source transparency', async () => {
    mocks.getOverview.mockResolvedValue({ ...baseOverview, courses: [currentCourse] })

    const wrapper = mountPage()
    await flushPromises()

    expect(mocks.getOverview).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('学习进度 27%')
    expect(wrapper.text()).not.toContain('学习进度 35%')
    expect(wrapper.get('.continue-learning-card__progress span').attributes('style')).toContain('width: 27%')
    expect(wrapper.getComponent(GenerationSourceNotice).props('summary')).toStrictEqual(source)
  })

  it('does not treat a saved course as a fake current course', async () => {
    mocks.getOverview.mockResolvedValue({
      ...baseOverview,
      courses: [{ ...currentCourse, status: 'saved', statusLabel: '已保存', progress: 0 }],
    })

    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('暂时没有进行中的课程')
    expect(wrapper.text()).not.toContain('学习进度 0%')
  })

  it('uses the complete reference state only in the explicit development visual fixture', async () => {
    vi.stubEnv('VITE_VISUAL_FIXTURES', 'true')
    routeQuery.__visual = 'learning-center'

    const wrapper = mountPage()
    await flushPromises()

    expect(mocks.getOverview).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('学习进度 35%')
    expect(wrapper.get('.continue-learning-card__progress span').attributes('style')).toContain('width: 45.4%')
    expect(wrapper.findAll('[data-testid="learning-todo"]')).toHaveLength(3)
    expect(wrapper.findAll('[data-testid="learning-path-stage"]')).toHaveLength(4)
    expect(wrapper.findAll('[data-testid="learning-recommendation"]')).toHaveLength(2)
  })

  it('shows honest empty sections and hides recommendation when no trusted items exist', async () => {
    mocks.getOverview.mockResolvedValue({ ...baseOverview, courses: [currentCourse] })

    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('暂无待办')
    expect(wrapper.text()).toContain('暂无学习路径')
    expect(wrapper.find('[data-testid="recommendation-card"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('先完成第3章练习')
  })

  it('lets a guest inspect the landing page and asks for login only after the personal-data action', async () => {
    mocks.isLoggedIn = false

    const wrapper = mountPage()
    await flushPromises()

    expect(mocks.getOverview).not.toHaveBeenCalled()
    expect(mocks.promptLoginRequired).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('登录后查看你的学习任务与进度')

    await wrapper.get('[data-testid="learning-center-login-action"]').trigger('click')
    expect(mocks.promptLoginRequired).toHaveBeenCalledTimes(1)
  })

  it('keeps continue-learning and task rows connected to existing routes', async () => {
    vi.stubEnv('VITE_VISUAL_FIXTURES', 'true')
    routeQuery.__visual = 'learning-center'
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.get('[data-testid="continue-current-course"]').trigger('click')
    await wrapper.findAll('[data-testid="learning-todo"]')[0].trigger('click')

    expect(mocks.push).toHaveBeenNthCalledWith(1, '/courses/101/slides')
    expect(mocks.push).toHaveBeenNthCalledWith(2, '/courses/101/practice')
  })
})
