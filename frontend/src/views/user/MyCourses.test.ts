import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ApiRequestError } from '@/api/request'
import { generationSourceFixture } from '@/test/generation-source-fixture'
import MyCourses from './MyCourses.vue'

const mocks = vi.hoisted(() => ({
  getMyCourses: vi.fn(),
  deleteMyCourse: vi.fn(),
  push: vi.fn(),
  promptLoginRequired: vi.fn(),
  isLoggedIn: true,
}))
const routeQuery: Record<string, string> = {}
const source = generationSourceFixture({ content_source: 'seed', seed_involved: true })

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRoute: () => ({ path: '/my-courses', fullPath: '/my-courses', query: routeQuery }),
  useRouter: () => ({ push: mocks.push }),
}))
vi.mock('@/api/mock-switch', () => ({ isMockEnabled: () => false }))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({
    isLoggedIn: mocks.isLoggedIn,
    ensureValidSession: () => mocks.isLoggedIn,
  }),
}))
vi.mock('@/utils/login-required', () => ({
  promptLoginRequired: mocks.promptLoginRequired,
}))
vi.mock('@/api/learning', () => ({
  learningApi: { getMyCourses: mocks.getMyCourses },
  deleteMyCourse: mocks.deleteMyCourse,
}))

const realCourse = {
  id: 7,
  title: 'RAG 课程',
  domain: 'AI',
  topic: 'RAG',
  difficulty: 'easy',
  difficultyLabel: '入门',
  summary: 'RAG 课程',
  status: 'learning' as const,
  statusLabel: '学习中',
  progress: 20,
  createdAt: '2026-07-14',
  updatedAt: '2026-07-14',
  isFavorite: false,
  tags: ['RAG'],
  generationSource: source,
}

function mountPage() {
  return shallowMount(MyCourses, {
    global: {
      directives: { loading: () => undefined },
    },
  })
}

describe('MyCourses', () => {
  beforeEach(() => {
    mocks.getMyCourses.mockReset()
    mocks.deleteMyCourse.mockReset()
    mocks.push.mockReset()
    mocks.promptLoginRequired.mockReset()
    mocks.isLoggedIn = true
    Object.keys(routeQuery).forEach((key) => delete routeQuery[key])
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('renders real API courses whose card menu only offers favorite and delete, without the source notice', async () => {
    mocks.getMyCourses.mockResolvedValue({
      items: [realCourse],
      page: 1,
      page_size: 20,
      total: 1,
    })

    const wrapper = mountPage()
    await flushPromises()

    expect(mocks.getMyCourses).toHaveBeenCalledTimes(1)
    expect(wrapper.findAll('[data-testid="course-card"]')).toHaveLength(1)
    expect(wrapper.text()).toContain('学习进度 20%')
    expect(wrapper.text()).not.toContain('已完成 2 / 8 章')
    expect(wrapper.findAll('[data-testid="course-menu-favorite"]')).toHaveLength(1)
    expect(wrapper.findAll('[data-testid="course-menu-delete"]')).toHaveLength(1)
    expect(wrapper.find('[data-testid="generation-source-notice"]').exists()).toBe(false)
  })

  it('uses six deterministic cards only in the explicit development visual fixture', async () => {
    vi.stubEnv('VITE_VISUAL_FIXTURES', 'true')
    routeQuery.__visual = 'my-courses'

    const wrapper = mountPage()
    await flushPromises()

    expect(mocks.getMyCourses).not.toHaveBeenCalled()
    expect(wrapper.findAll('[data-testid="course-card"]')).toHaveLength(6)
    expect(wrapper.findAll('[data-testid="course-card"]')[0].text()).toContain('已完成 3 / 8 章')
  })

  it('gives each visual fixture course a cover derived from its own metadata', async () => {
    vi.stubEnv('VITE_VISUAL_FIXTURES', 'true')
    routeQuery.__visual = 'my-courses'

    const wrapper = mountPage()
    await flushPromises()

    const covers = wrapper.findAll('.course-card__cover')
    expect(covers).toHaveLength(6)
    // 「RAG后端开发实战」命中后端关键词 → api 主题（青色渐变）
    expect(covers[0].attributes('style')).toContain('rgb(13, 148, 136)')
    // 「向量数据库实战」按优先级先于 RAG 标签命中 → vector-db 主题（紫色渐变）
    expect(covers[4].attributes('style')).toContain('rgb(109, 40, 217)')
  })

  it('derives the card cover from real API course metadata instead of a fixed icon', async () => {
    mocks.getMyCourses.mockResolvedValue({
      items: [{ ...realCourse, title: 'MySQL 查询优化实战', domain: '数据库', topic: 'SQL', tags: ['SQL'] }],
      page: 1,
      page_size: 20,
      total: 1,
    })

    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.get('.course-card__cover').attributes('style')).toContain('rgb(14, 116, 144)')
  })

  it('shows the honest empty state when the account has no courses', async () => {
    mocks.getMyCourses.mockResolvedValue({ items: [], page: 1, page_size: 20, total: 0 })

    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('还没有课程')
    expect(wrapper.text()).toContain('从你的学习目标开始')
  })

  it('lets a guest open the page without an API call or redirect, then prompts for login on generation', async () => {
    mocks.isLoggedIn = false

    const wrapper = mountPage()
    await flushPromises()

    expect(mocks.getMyCourses).not.toHaveBeenCalled()
    expect(mocks.promptLoginRequired).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('登录后查看我的课程')

    await wrapper.get('[data-testid="generate-course"]').trigger('click')
    expect(mocks.promptLoginRequired).toHaveBeenCalledTimes(1)
  })

  it('filters favorited courses and searches visible courses in the visual fixture', async () => {
    vi.stubEnv('VITE_VISUAL_FIXTURES', 'true')
    routeQuery.__visual = 'my-courses'
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.get('[data-testid="course-tab-favorite"]').trigger('click')
    expect(wrapper.findAll('[data-testid="course-card"]')).toHaveLength(0)

    await wrapper.get('[data-testid="course-tab-all"]').trigger('click')
    await wrapper.get('[data-testid="course-menu-favorite"]').trigger('click')

    await wrapper.get('[data-testid="course-tab-favorite"]').trigger('click')
    expect(wrapper.findAll('[data-testid="course-card"]')).toHaveLength(1)

    await wrapper.get('[data-testid="course-tab-all"]').trigger('click')
    await wrapper.get('[data-testid="course-search"]').setValue('向量数据库')
    expect(wrapper.findAll('[data-testid="course-card"]')).toHaveLength(1)
  })

  it('keeps the generate and continue actions connected to existing routes', async () => {
    mocks.getMyCourses.mockResolvedValue({
      items: [realCourse],
      page: 1,
      page_size: 20,
      total: 1,
    })
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.get('[data-testid="generate-course"]').trigger('click')
    await wrapper.get('[data-testid="continue-course"]').trigger('click')

    expect(mocks.push).toHaveBeenNthCalledWith(1, '/generation/0')
    expect(mocks.push).toHaveBeenNthCalledWith(2, '/courses/7/slides')
  })

  it('shows a relative recent-study label with the raw date as hover title', async () => {
    vi.useFakeTimers({ now: new Date(2026, 8, 3, 10, 0), toFake: ['Date'] })
    mocks.getMyCourses.mockResolvedValue({
      items: [{ ...realCourse, updatedAt: '2026-09-01' }],
      page: 1,
      page_size: 20,
      total: 1,
    })

    const wrapper = mountPage()
    await flushPromises()

    const label = wrapper.get('.course-card__bottom span')
    expect(label.text()).toBe('最近学习：2天前')
    expect(label.attributes('title')).toBe('2026-09-01')
  })

  it('shows a localized message instead of the raw server error when loading fails', async () => {
    mocks.getMyCourses.mockRejectedValue(new ApiRequestError('forbidden', { status: 403 }))

    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('当前账户没有权限执行此操作。')
    expect(wrapper.text()).not.toContain('forbidden')
  })

  it('falls back to the default copy for non-API loading errors', async () => {
    mocks.getMyCourses.mockRejectedValue(new Error('boom'))

    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('我的课程加载失败，请稍后重试。')
  })

  it('reports course deletion failures with a localized message', async () => {
    mocks.getMyCourses.mockResolvedValue({
      items: [realCourse],
      page: 1,
      page_size: 20,
      total: 1,
    })
    mocks.deleteMyCourse.mockRejectedValue(new ApiRequestError('forbidden', { status: 403 }))
    const confirmSpy = vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    const errorSpy = vi.spyOn(ElMessage, 'error').mockImplementation(() => ({}) as never)

    const wrapper = mountPage()
    await flushPromises()

    await wrapper.get('[data-testid="course-menu-delete"]').trigger('click')
    await flushPromises()

    expect(confirmSpy).toHaveBeenCalled()
    expect(errorSpy).toHaveBeenCalledWith('当前账户没有权限执行此操作。')
  })
})
