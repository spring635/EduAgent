import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import LearningReport from './LearningReport.vue'
import type { LearningReport as LearningReportData } from '@/api/learning'

const route = reactive({ query: {}, fullPath: '/learning-report' })
const mocks = vi.hoisted(() => ({
  getReport: vi.fn(),
  getMastery: vi.fn(),
  chartSetOption: vi.fn(),
  chartResize: vi.fn(),
  chartDispose: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn() }),
}))
vi.mock('@/stores/user', () => ({
  useUserStore: () => ({ ensureValidSession: () => true }),
}))
vi.mock('@/api/learning', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/learning')>()
  return {
    ...actual,
    learningApi: {
      ...actual.learningApi,
      getLearningReport: mocks.getReport,
      getLearningMastery: mocks.getMastery,
    },
  }
})
vi.mock('echarts', () => ({
  init: () => ({
    setOption: mocks.chartSetOption,
    resize: mocks.chartResize,
    dispose: mocks.chartDispose,
  }),
}))

function reportFixture(overrides: Partial<LearningReportData> = {}): LearningReportData {
  return {
    summary: {
      profile_level: '入门',
      target_level: '独立交付 Demo',
      recommended_difficulty: '中级',
      studied_courses: 0,
      average_progress: 0,
      average_score: 0,
      total_learning_minutes: 0,
      practice_completion_rate: 0,
      latest_feedback: '',
      strong_points: [],
    },
    knowledge_gaps: [],
    difficulty_curve: [],
    path_graph: { nodes: [], edges: [], current_node: '', next_recommendation: '' },
    recommendation_explanation: {
      recommendation_type: '', title: '', reason: '', suggested_action: '', evidence: [],
    },
    data_sources: ['learner_profile'],
    ...overrides,
  }
}

function mountPage() {
  return mount(LearningReport)
}

describe('LearningReport reference layout and truth boundary', () => {
  beforeEach(() => {
    route.query = {}
    mocks.getReport.mockReset().mockResolvedValue(reportFixture())
    mocks.getMastery.mockReset().mockResolvedValue({
      contract_version: 'mastery.read.v1',
      data_scope: 'formal',
      algorithm_version: 'mastery.rules.v1',
      catalog_status: 'not_materialized',
      summary: { unmeasured: 0, exposed: 0, learning: 0, needs_reassessment: 0, mastered: 0 },
      items: [],
      weak_points: [],
    })
    mocks.chartSetOption.mockReset()
    mocks.chartResize.mockReset()
    mocks.chartDispose.mockReset()
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('shows the complete report frame without turning missing evidence into zero measurements', async () => {
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.get('h1').text()).toBe('学情报告')
    expect(wrapper.text()).toContain('学习概览')
    expect(wrapper.text()).toContain('知识掌握')
    expect(wrapper.text()).toContain('需要重点加强')
    expect(wrapper.text()).toContain('学习趋势')
    expect(wrapper.text()).toContain('还没有足够的数据生成完整学情报告。')
    expect(wrapper.text()).not.toContain('平均得分 0%')
    expect(wrapper.text()).not.toContain('RAG基础概念')
    expect(wrapper.get('[data-testid="report-range"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="report-range"]').element).toHaveProperty('value', 'all')
  })

  it('renders real report evidence when learning and assessment data are present', async () => {
    mocks.getReport.mockResolvedValue(reportFixture({
      summary: {
        profile_level: '入门', target_level: '独立交付 Demo', recommended_difficulty: '中级',
        studied_courses: 1, average_progress: 70, average_score: 62,
        total_learning_minutes: 90, practice_completion_rate: 50,
        latest_feedback: '向量检索部分还需要更多例子', strong_points: ['学习投入稳定'],
      },
      knowledge_gaps: [{
        name: '向量检索', evidence_count: 2, sources: ['learning_record', 'test_submission'],
        gap_score: 75, severity: 'high', suggestion: '先补做向量检索练习。',
      }],
      difficulty_curve: [{
        stage: 'RAG工程课', course_id: 9, learner_ability: 62,
        resource_difficulty: 65, difficulty_match: 68, review_status: 'warning',
      }],
      data_sources: ['learner_profile', 'learning_record', 'test_submission', 'practice_submission'],
    }))

    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('已学课程')
    expect(wrapper.text()).toContain('1')
    expect(wrapper.text()).toContain('平均得分')
    expect(wrapper.text()).toContain('62%')
    expect(wrapper.text()).toContain('向量检索')
    expect(wrapper.text()).toContain('RAG工程课')
    expect(wrapper.text()).not.toContain('RAG基础概念')
    expect(mocks.chartSetOption).toHaveBeenCalled()
  })

  it('uses the reference empty state only for the explicit development visual fixture', async () => {
    vi.stubEnv('VITE_VISUAL_FIXTURES', 'true')
    route.query = { __visual: 'learning-report-empty' }

    const wrapper = mountPage()
    await flushPromises()

    expect(mocks.getReport).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('RAG基础概念')
    expect(wrapper.text()).toContain('文档处理')
    expect(wrapper.text()).toContain('Embedding')
    expect(wrapper.text()).toContain('向量检索')
    expect(wrapper.text()).toContain('Prompt构建')
    expect(wrapper.text()).toContain('效果评估')
    expect(wrapper.get('[data-testid="report-range"]').element).toHaveProperty('value', '30')
  })

  it('does not expose an internal error message when the report request fails', async () => {
    mocks.getReport.mockRejectedValue(new Error('sqlalchemy stack trace internal'))
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('暂时无法加载学情报告')
    expect(wrapper.text()).not.toContain('sqlalchemy')
    expect(wrapper.find('[data-testid="reload-report"]').exists()).toBe(true)
  })
})
