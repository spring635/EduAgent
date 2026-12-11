import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import LearningCenter from './LearningCenter.vue'

const mocks = vi.hoisted(() => ({ getOverview: vi.fn(), getMastery: vi.fn(), push: vi.fn() }))
vi.mock('vue-router', () => ({
  useRoute: () => ({ fullPath: '/learning-center' }),
  useRouter: () => ({ push: mocks.push }),
}))
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ isLoggedIn: true, ensureValidSession: () => true }) }))
vi.mock('@/api/learning', () => ({
  learningApi: {
    getLearningCenterOverview: mocks.getOverview,
    getLearningMastery: mocks.getMastery,
  },
}))

function overviewFixture(overrides: Record<string, unknown> = {}) {
  return {
    courses: [],
    stats: { totalCourses: 0, totalLearningTime: null, avgCorrectRate: null, weakPoints: [] },
    metricsStatus: 'not_measured',
    metricStatuses: {
      totalCourses: 'measured',
      totalLearningTime: 'not_measured',
      avgCorrectRate: 'not_measured',
      weakPoints: 'not_measured',
    },
    sectionStatuses: {
      metrics: 'available', courses: 'empty', resources: 'empty', path: 'empty', todos: 'empty', recommendations: 'empty',
    },
    pathStages: [], resourceEntries: [], todos: [], recommendations: [],
    ...overrides,
  }
}

function masteryFixture(overrides: Record<string, unknown> = {}) {
  return {
    contract_version: 'mastery.read.v1',
    data_scope: 'formal',
    algorithm_version: 'mastery.rules.v1',
    catalog_status: 'materialized',
    summary: {
      unmeasured: 1,
      exposed: 1,
      learning: 1,
      needs_reassessment: 1,
      mastered: 1,
    },
    items: [{
      knowledge_key: 'retrieval', label: '检索策略', status: 'learning', evidence_level: 'assessment',
      eligible_observation_count: 1, required_observation_count: 2, distinct_submission_count: 1,
      weighted_accuracy: 0.5, latest_evidence_at: '2026-08-02T08:05:00Z',
      explanation: '尚未满足掌握条件。', remedial_hint: '复做检索练习。',
    }],
    weak_points: ['检索策略'],
    ...overrides,
  }
}

function mountCenter() {
  return shallowMount(LearningCenter, {
    global: {
      directives: { loading: () => undefined },
      stubs: {
        ContentCard: { props: ['title'], template: '<section><h2 v-if="title">{{ title }}</h2><slot /><slot name="action" /></section>' },
        EmptyState: { props: ['title', 'description'], template: '<div>{{ title }}{{ description }}</div>' },
        StatCard: { props: ['label', 'value'], template: '<div>{{ label }}:{{ value }}</div>' },
        StatusTag: { props: ['label'], template: '<span>{{ label }}</span>' },
      },
    },
  })
}

describe('LearningCenter verified data states', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getMastery.mockResolvedValue(masteryFixture())
  })

  it('shows not measured instead of invented assessment values', async () => {
    mocks.getOverview.mockResolvedValue(overviewFixture())
    const wrapper = mountCenter()
    await flushPromises()
    expect(wrapper.text()).toContain('平均正确率:尚未测量')
    expect(wrapper.text()).toContain('累计学习时长:尚未测量')
    expect(wrapper.text()).not.toContain('78%')
  })

  it('keeps a measured zero-percent assessment visible as 0%', async () => {
    mocks.getOverview.mockResolvedValue(overviewFixture({
      stats: { totalCourses: 1, totalLearningTime: '0h', avgCorrectRate: 0, weakPoints: [] },
      metricsStatus: 'measured',
      metricStatuses: {
        totalCourses: 'measured', totalLearningTime: 'measured', avgCorrectRate: 'measured', weakPoints: 'measured',
      },
    }))
    const wrapper = mountCenter()
    await flushPromises()
    expect(wrapper.text()).toContain('平均正确率:0%')
    expect(wrapper.text()).not.toContain('平均正确率:尚未测量')
  })

  it('keeps the page usable when one overview region is unavailable', async () => {
    mocks.getOverview.mockResolvedValue(overviewFixture({
      sectionStatuses: {
        metrics: 'available', courses: 'empty', resources: 'unavailable', path: 'empty', todos: 'empty', recommendations: 'empty',
      },
      sectionMessages: { resources: '课件资源暂不可用，请稍后刷新。' },
    }))
    const wrapper = mountCenter()
    await flushPromises()
    expect(wrapper.text()).toContain('课件资源暂不可用，请稍后刷新。')
    expect(wrapper.text()).toContain('暂无待办')
  })

  it('renders the truthful web-classroom courseware label returned by overview', async () => {
    mocks.getOverview.mockResolvedValue(overviewFixture({
      sectionStatuses: {
        metrics: 'available', courses: 'empty', resources: 'available', path: 'empty', todos: 'empty', recommendations: 'empty',
      },
      resourceEntries: [{
        id: 'slides', title: '网页课堂课件', description: '浏览器内呈现的结构化学习课件', status: '学习中', metric: '进度 0%', route: '/courses/1/slides',
      }],
    }))
    const wrapper = mountCenter()
    await flushPromises()
    expect(wrapper.text()).toContain('网页课堂课件')
    expect(wrapper.text()).not.toContain('HTML/PPT')
  })

  it('loads a formal replayable mastery summary separately from the overview', async () => {
    mocks.getOverview.mockResolvedValue(overviewFixture())
    mocks.getMastery.mockResolvedValue(masteryFixture())

    const wrapper = mountCenter()
    await flushPromises()

    expect(mocks.getMastery).toHaveBeenCalledWith({ data_scope: 'formal' })
    expect(wrapper.text()).toContain('知识点掌握度')
    expect(wrapper.text()).toContain('尚未测量')
    expect(wrapper.text()).toContain('需要复测')
    expect(wrapper.text()).toContain('当前需优先复习：检索策略')
    expect(wrapper.text()).not.toContain('Demo 数据')
  })

  it('keeps the overview usable when the formal mastery request is unavailable', async () => {
    mocks.getOverview.mockResolvedValue(overviewFixture())
    mocks.getMastery.mockRejectedValue(new Error('mastery service unavailable'))

    const wrapper = mountCenter()
    await flushPromises()

    expect(wrapper.text()).toContain('正式知识点掌握度暂不可用：mastery service unavailable')
    expect(wrapper.text()).toContain('暂无待办')
    expect(wrapper.text()).not.toContain('学习中心加载失败')
  })
})
