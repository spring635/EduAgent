import { flushPromises, shallowMount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { generationSourceFixture } from '@/test/generation-source-fixture'
import MyCourses from './MyCourses.vue'

const mocks = vi.hoisted(() => ({
  getMyCourses: vi.fn(),
  getTask7Recommendations: vi.fn(),
  generateFullCourse: vi.fn(),
}))
const source = generationSourceFixture({ content_source: 'seed', seed_involved: true })

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRoute: () => ({ query: {} }), useRouter: () => ({ push: vi.fn() }),
}))
vi.mock('@/api/mock-switch', () => ({ isMockEnabled: () => false }))
vi.mock('@/stores/user', () => ({ useUserStore: () => ({
  isLoggedIn: true, ensureValidSession: () => true,
}) }))
vi.mock('@/api/learning', () => ({ learningApi: {
  getMyCourses: mocks.getMyCourses,
  getTask7Recommendations: mocks.getTask7Recommendations,
} }))
vi.mock('@/api/generation', () => ({
  generationApi: { generateFullCourse: mocks.generateFullCourse },
}))

describe('MyCourses source transparency', () => {
  it('keeps the card menu limited to favorite and delete even when the DTO carries a source summary', async () => {
    mocks.getTask7Recommendations.mockResolvedValue({ items: [], page: 1, page_size: 3, total: 0 })
    mocks.getMyCourses.mockResolvedValue({ items: [{
      id: 7, title: 'RAG', domain: 'AI', topic: 'RAG', difficulty: 'easy',
      difficultyLabel: '入门', summary: 'RAG 课程', status: 'learning', statusLabel: '学习中',
      progress: 20, createdAt: '2026-07-14', updatedAt: '2026-07-14', isFavorite: false,
      tags: ['RAG'], generationSource: source,
    }], page: 1, page_size: 20, total: 1 })
    const wrapper = shallowMount(MyCourses, {
      global: {
        directives: { loading: () => undefined },
        stubs: {
          ContentCard: { template: '<div><slot /></div>' },
          DashboardPanel: { template: '<section><slot /></section>' },
        },
      },
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="generation-source-notice"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="course-menu-favorite"]')).toHaveLength(1)
    expect(wrapper.findAll('[data-testid="course-menu-delete"]')).toHaveLength(1)
  })

  it('does not show local fake recommendations or retain a favorite stat without persistence', async () => {
    mocks.getTask7Recommendations.mockResolvedValue({ items: [], page: 1, page_size: 3, total: 0 })
    mocks.getMyCourses.mockResolvedValue({ items: [{
      id: 7, title: 'RAG', domain: 'AI', topic: 'RAG', difficulty: 'easy',
      difficultyLabel: '入门', summary: 'RAG 课程', status: 'learning', statusLabel: '学习中',
      progress: 20, createdAt: '2026-07-14', updatedAt: '2026-07-14', isFavorite: false,
      tags: ['RAG'], generationSource: source,
    }], page: 1, page_size: 20, total: 1 })
    const wrapper = shallowMount(MyCourses, {
      global: {
        directives: { loading: () => undefined },
        stubs: {
          ContentCard: { template: '<div><slot /></div>' },
          DashboardPanel: { template: '<section><slot /></section>' },
        },
      },
    })
    await flushPromises()

    expect(wrapper.text()).not.toContain('深度学习入门与实践')
    const statCards = wrapper.findAllComponents({ name: 'StatCard' })
    const favoriteStat = statCards.find((card) => card.props('label') === '收藏')
    expect(favoriteStat).toBeUndefined()
    expect(wrapper.find('.course-card__favorite').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('未接入真实统计')
    expect(wrapper.text()).not.toContain('连续学习天数')
  })
})
