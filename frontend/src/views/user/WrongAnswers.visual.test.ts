import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import WrongAnswers from './WrongAnswers.vue'
import type { WrongAnswer } from '@/api/learning'

const route = reactive({ query: {}, fullPath: '/wrong-answers' })
const mocks = vi.hoisted(() => ({
  getWrongAnswers: vi.fn(),
  updateWrongAnswer: vi.fn(),
  push: vi.fn(),
  ensureValidSession: vi.fn(() => true),
  redirectToLogin: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: mocks.push }),
}))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({ ensureValidSession: mocks.ensureValidSession }),
}))
vi.mock('@/utils/auth-redirect', () => ({ redirectToLoginWithCurrentRoute: mocks.redirectToLogin }))
vi.mock('@/api/learning', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/learning')>()
  return {
    ...actual,
    getWrongAnswers: mocks.getWrongAnswers,
    updateWrongAnswer: mocks.updateWrongAnswer,
  }
})

function wrongAnswer(overrides: Partial<WrongAnswer> = {}): WrongAnswer {
  return {
    submission_id: 51,
    course_id: 7,
    item_id: '11',
    question: '向量检索主要依据什么查找相关内容？',
    answer: '关键词完全匹配',
    correct_answer: '语义相似度',
    knowledge_tags: ['向量相似度度量'],
    status: 'unreviewed',
    user_note: null,
    last_reviewed_at: null,
    updated_at: '2026-08-09T10:15:00+08:00',
    submitted_at: '2026-08-09T10:15:00+08:00',
    ...overrides,
  }
}

describe('WrongAnswers reference layout on the canonical contract', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    route.query = {}
    mocks.ensureValidSession.mockReturnValue(true)
    mocks.getWrongAnswers.mockResolvedValue({
      items: [
        wrongAnswer(),
        wrongAnswer({ item_id: '12', question: 'Embedding 模型的作用是什么？', status: 'mastered' }),
        wrongAnswer({ course_id: 8, item_id: '21', question: '评估检索效果应关注什么？', status: 'reviewing' }),
      ],
      page: 1,
      page_size: 100,
      total: 3,
    })
  })

  afterEach(() => vi.unstubAllEnvs())

  it('groups real immutable attempt snapshots by course without inventing chapters or reasons', async () => {
    const wrapper = mount(WrongAnswers)
    await flushPromises()

    expect(mocks.getWrongAnswers).toHaveBeenCalledWith({ page: 1, page_size: 100 })
    expect(wrapper.get('h1').text()).toBe('错题本')
    expect(wrapper.text()).toContain('课程 7')
    expect(wrapper.text()).toContain('课程 8')
    expect(wrapper.text()).toContain('关键词完全匹配')
    expect(wrapper.text()).toContain('语义相似度')
    expect(wrapper.text()).not.toContain('第3章')
    expect(wrapper.text()).not.toContain('错误原因说明')
  })

  it('filters canonical review states and routes redo to the real course test', async () => {
    const wrapper = mount(WrongAnswers)
    await flushPromises()

    await wrapper.get('[data-testid="wrong-filter-mastered"]').trigger('click')
    expect(wrapper.text()).toContain('Embedding 模型的作用是什么？')
    expect(wrapper.text()).not.toContain('向量检索主要依据什么查找相关内容？')

    await wrapper.get('[data-testid="wrong-filter-all"]').trigger('click')
    await wrapper.get('[data-testid="retry-wrong-7-11"]').trigger('click')
    expect(mocks.push).toHaveBeenCalledWith('/courses/7/test')
  })

  it('renders safe empty and failure states', async () => {
    mocks.getWrongAnswers.mockResolvedValueOnce({ items: [], page: 1, page_size: 100, total: 0 })
    const empty = mount(WrongAnswers)
    await flushPromises()
    expect(empty.text()).toContain('暂时没有错题')

    mocks.getWrongAnswers.mockRejectedValueOnce(new Error('database internal secret'))
    const failed = mount(WrongAnswers)
    await flushPromises()
    expect(failed.text()).toContain('错题记录暂时无法加载，请稍后重试。')
    expect(failed.text()).not.toContain('database internal secret')
  })

  it('redirects signed-out users before requesting private answer history', async () => {
    mocks.ensureValidSession.mockReturnValue(false)
    mount(WrongAnswers)
    await flushPromises()

    expect(mocks.getWrongAnswers).not.toHaveBeenCalled()
    expect(mocks.redirectToLogin).toHaveBeenCalledOnce()
  })
})
