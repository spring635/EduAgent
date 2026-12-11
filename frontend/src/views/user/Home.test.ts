import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Home from './Home.vue'
import PopularCourseCard from '@/components/course/PopularCourseCard.vue'
import { createPopularCourseFixtures } from '@/data/popular-course-fixtures'

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  promptLoginRequired: vi.fn(),
  warning: vi.fn(),
}))
const routeQuery: Record<string, string> = {}

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: routeQuery }),
  useRouter: () => ({ push: mocks.push }),
}))

vi.mock('@/api/learning', () => ({
  learningApi: { getLearningCenterOverview: vi.fn() },
}))

vi.mock('@/utils/login-required', () => ({
  promptLoginRequired: mocks.promptLoginRequired,
}))

vi.mock('element-plus', () => ({ ElMessage: { warning: mocks.warning } }))

describe('Home', () => {
  beforeEach(() => {
    localStorage.clear()
    mocks.push.mockReset()
    mocks.promptLoginRequired.mockReset()
    mocks.warning.mockReset()
    Object.keys(routeQuery).forEach((key) => delete routeQuery[key])
    setActivePinia(createPinia())
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('renders the EduAgent brand identity and the approved hero copy without the misspelled brand', () => {
    const text = shallowMount(Home).text()

    expect(text).toContain('EduAgent')
    expect(text).toContain('多智能体协作生成个性化课程')
    expect(text).not.toContain('EduAGent')
    expect(text).not.toContain('智学工坊')
  })

  it('renders one row of three popular course fixtures with metrics', () => {
    vi.stubEnv('VITE_VISUAL_FIXTURES', 'true')
    routeQuery.__visual = 'home'
    const wrapper = shallowMount(Home)

    const cards = wrapper.findAllComponents(PopularCourseCard)
    const fixtures = createPopularCourseFixtures(3)
    expect(cards).toHaveLength(3)
    cards.forEach((card, index) => {
      expect(card.props('title')).toBe(fixtures[index].title)
      expect(card.props('description')).toBe(fixtures[index].description)
      expect(card.props('href')).toBe(fixtures[index].href)
      expect(card.props('source')).toBe(fixtures[index].source)
      expect(card.props('icon')).toBe(fixtures[index].icon)
      expect(card.props('viewCount')).toBe(fixtures[index].viewCount)
      expect(card.props('favoriteCount')).toBe(fixtures[index].favoriteCount)
    })
  })

  it('opens the public hot-courses page from the more action', async () => {
    const wrapper = shallowMount(Home)
    await flushPromises()

    expect(wrapper.findAllComponents(PopularCourseCard)).toHaveLength(3)
    await wrapper.get('[data-testid="view-more-hot-courses"]').trigger('click')
    expect(mocks.push).toHaveBeenCalledWith({ name: 'HotCourses' })
  })

  it('warns the guest to enter content before generating', async () => {
    const wrapper = shallowMount(Home)

    await wrapper.get('form').trigger('submit')

    expect(mocks.warning).toHaveBeenCalledWith('请输入想要学习的内容')
    expect(mocks.promptLoginRequired).not.toHaveBeenCalled()
    expect(mocks.push).not.toHaveBeenCalled()
  })

  it('prompts signed-out generation requests to log in while preserving the requested goal', async () => {
    const wrapper = shallowMount(Home)
    const textarea = wrapper.get('[data-testid="learning-goal"]')
    await textarea.setValue('掌握 RAG 检索评估')
    await wrapper.get('form').trigger('submit')

    expect(mocks.promptLoginRequired).toHaveBeenCalledTimes(1)
    expect(mocks.promptLoginRequired).toHaveBeenCalledWith(
      expect.anything(),
      expect.anything(),
      expect.objectContaining({
        message: '生成学习方案需要登录后才能使用。',
        redirect: '/generation/0?goal=%E6%8E%8C%E6%8F%A1%20RAG%20%E6%A3%80%E7%B4%A2%E8%AF%84%E4%BC%B0',
      }),
    )
    expect(mocks.push).not.toHaveBeenCalled()
  })
})
