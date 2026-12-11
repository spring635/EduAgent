import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import LearningRecords from './LearningRecords.vue'
import type { LearningRecordListItem } from '@/api/learning'

const route = reactive({ query: {}, fullPath: '/learning-records' })
const mocks = vi.hoisted(() => ({ getRecords: vi.fn(), push: vi.fn() }))

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: mocks.push }),
}))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({ isLoggedIn: true, ensureValidSession: () => true }),
}))
vi.mock('@/api/learning', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/learning')>()
  return { ...actual, learningApi: { ...actual.learningApi, getLearningRecords: mocks.getRecords } }
})

function record(
  id: number,
  courseTitle: string,
  timestamp: string,
  overrides: Partial<LearningRecordListItem> = {},
): LearningRecordListItem {
  return {
    id,
    courseId: id + 10,
    courseTitle,
    domain: 'RAG',
    learningTime: 35,
    completionStatus: 'in_progress',
    completionStatusLabel: '学习中',
    testScore: null,
    testCorrectRate: null,
    practiceStatus: 'not_started',
    practiceStatusLabel: '未开始',
    weakPoints: [],
    feedback: null,
    systemSuggestion: '',
    createdAt: timestamp.slice(0, 10),
    updatedAt: timestamp.slice(0, 10),
    createdTimestamp: timestamp,
    updatedTimestamp: timestamp,
    ...overrides,
  }
}

function mountPage() {
  return mount(LearningRecords, {
    global: {
      directives: { loading: () => undefined },
    },
  })
}

describe('LearningRecords timeline', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-08-10T12:00:00+08:00'))
    route.query = {}
    mocks.push.mockReset()
    mocks.getRecords.mockReset().mockResolvedValue({
      items: [
        record(1, '今天课程', '2026-08-10T09:30:00+08:00'),
        record(2, '昨天课程', '2026-08-09T20:40:00+08:00', { testScore: 86 }),
        record(3, '十天前课程', '2026-08-01T10:15:00+08:00'),
        record(4, '更早课程', '2026-05-01T18:20:00+08:00'),
      ],
      page: 1,
      page_size: 100,
      total: 4,
    })
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllEnvs()
  })

  it('groups real records by date and defaults to the latest seven days', async () => {
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.get('h1').text()).toBe('学习记录')
    expect(wrapper.text()).toContain('今天')
    expect(wrapper.text()).toContain('昨天')
    expect(wrapper.text()).toContain('09:30')
    expect(wrapper.text()).toContain('今天课程')
    expect(wrapper.text()).toContain('得分 86')
    expect(wrapper.text()).not.toContain('十天前课程')
    expect(wrapper.text()).not.toContain('更早课程')
    expect(wrapper.text()).not.toContain('累计学习时长')
  })

  it('filters the real timeline by 7 days, 30 days and all records', async () => {
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.get('[data-testid="record-range-30"]').trigger('click')
    expect(wrapper.text()).toContain('十天前课程')
    expect(wrapper.text()).not.toContain('更早课程')

    await wrapper.get('[data-testid="record-range-all"]').trigger('click')
    expect(wrapper.text()).toContain('更早课程')
    expect(wrapper.findAll('.timeline-entry__label').map((item) => item.text())).toEqual([
      '更新《今天课程》学习进度',
      '完成《昨天课程》阶段测评',
      '更新《十天前课程》学习进度',
      '更新《更早课程》学习进度',
    ])

    await wrapper.get('[data-testid="record-range-7"]').trigger('click')
    expect(wrapper.text()).not.toContain('十天前课程')
  })

  it('opens the real course associated with a timeline row', async () => {
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.get('[data-testid="record-link-1"]').trigger('click')
    expect(mocks.push).toHaveBeenCalledWith('/courses/11')
  })

  it('renders an honest empty state when the account has no records', async () => {
    mocks.getRecords.mockResolvedValue({ items: [], page: 1, page_size: 100, total: 0 })
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('暂无学习记录')
    expect(wrapper.text()).not.toContain('RAG后端开发实战')
  })

  it('uses deterministic reference events only for the explicit development fixture', async () => {
    vi.stubEnv('VITE_VISUAL_FIXTURES', 'true')
    route.query = { __visual: 'learning-records' }

    const wrapper = mountPage()
    await flushPromises()

    expect(mocks.getRecords).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('完成《RAG后端开发实战》第3章学习')
    expect(wrapper.text()).toContain('提交“向量检索实战”练习')
    expect(wrapper.text()).toContain('完成第2章阶段测评')
    expect(wrapper.text()).toContain('完成《RAG零基础入门》第1章学习')
    expect(wrapper.text()).toContain('提交“文档分块基础练习”')
  })
})
