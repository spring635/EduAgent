import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import LearningReport from './LearningReport.vue'

const mocks = vi.hoisted(() => ({ getReport: vi.fn(), getMastery: vi.fn() }))
vi.mock('vue-router', () => ({
  useRoute: () => ({ fullPath: '/learning-report' }), useRouter: () => ({ push: vi.fn() }),
}))
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ ensureValidSession: () => true }) }))
vi.mock('@/api/learning', () => ({
  learningApi: {
    getLearningReport: mocks.getReport,
    getLearningMastery: mocks.getMastery,
  },
}))

const reportFixture = (overrides: Record<string, unknown> = {}) => ({
  contract_version: 'phase4.rag.v1', learner_segment: 'backend_developer',
  resource_source: 'rule_fallback', data_sufficiency: 'partial',
  measurement_status: 'partially_measured',
  weak_points: [{ contract_version: 'phase4.rag.v1', knowledge_tag: 'retrieval',
    evidence_source: 'test_wrong_answer', evidence_count: 2,
    finding: '两道检索题回答错误。', next_action: '复做检索参数练习。' }],
  difficulty_fit: { contract_version: 'phase4.rag.v1', status: 'too_hard',
    evidence: ['用户反馈当前内容偏难。'] },
  course_tag_coverage: { contract_version: 'phase4.rag.v1',
    covered_tags: ['retrieval', 'service_deployment'], unobserved_tags: [] },
  learning_content_coverage: { contract_version: 'phase4.rag.v1',
    covered_tags: ['retrieval'], unobserved_tags: ['service_deployment'] },
  next_actions: ['复做检索参数练习。', '完成部署节点。'],
  supporting_data: { contract_version: 'phase4.rag.v1', studied_courses: 1,
    completed_nodes: 1, answered_items: 4, test_submissions: 1,
    practice_submissions: 0, feedback_count: 1 },
  unmeasured_items: ['实操表现'],
  summary: { profile_level: '中级', target_level: '部署 RAG 服务',
    recommended_difficulty: 'intermediate', studied_courses: 1, average_progress: 50,
    average_score: 50, total_learning_minutes: 60, practice_submissions: 0,
    completed_practices: 0, practice_completion_rate: 0, latest_feedback: '内容偏难',
    strong_points: [] },
  knowledge_gaps: [], difficulty_curve: [],
  path_graph: { nodes: [], edges: [], current_node: '', next_recommendation: '' },
  recommendation_explanation: { recommendation_type: '', title: '',
    reason: '两道检索题回答错误。', suggested_action: '复做检索参数练习。', evidence: [] },
  data_sources: ['learning_record', 'test_submission', 'user_feedback'],
  ...overrides,
})

const masteryFixture = (overrides: Record<string, unknown> = {}) => ({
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
    knowledge_key: 'retrieval',
    label: '检索策略',
    status: 'needs_reassessment',
    evidence_level: 'assessment',
    eligible_observation_count: 2,
    required_observation_count: 2,
    distinct_submission_count: 2,
    weighted_accuracy: 0.75,
    latest_evidence_at: '2026-08-02T08:10:00Z',
    explanation: '最新合格证据出现错误，需要重新确认。',
    remedial_hint: '完成一次复测。',
  }],
  weak_points: ['检索策略'],
  ...overrides,
})

const mountOptions = {
  global: {
    directives: { loading: () => undefined },
    stubs: {
      ContentCard: {
        props: ['title'],
        template: '<section><h2 v-if="title">{{ title }}</h2><slot /></section>',
      },
      StatCard: { props: ['label', 'value'], template: '<div>{{ label }}:{{ value }}</div>' },
      StatusTag: { props: ['label'], template: '<span>{{ label }}</span>' },
      EmptyState: { props: ['title', 'description'], template: '<div>{{ title }} {{ description }}</div>' },
    },
  },
}

describe('LearningReport measurement transparency', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getMastery.mockResolvedValue(masteryFixture())
  })

  it('does not turn missing test and practice sources into zero-valued metrics', async () => {
    mocks.getReport.mockResolvedValue(reportFixture({
      data_sufficiency: 'insufficient', measurement_status: 'not_measured',
      weak_points: [], difficulty_fit: { contract_version: 'phase4.rag.v1',
        status: 'not_measured', evidence: [] },
      supporting_data: { contract_version: 'phase4.rag.v1', studied_courses: 0,
        completed_nodes: 0, answered_items: 0, test_submissions: 0,
        practice_submissions: 0, feedback_count: 0 },
      summary: { profile_level: '', target_level: '', recommended_difficulty: '', studied_courses: 0,
        average_progress: 0, average_score: 0, total_learning_minutes: 0,
        practice_completion_rate: 0, latest_feedback: '', strong_points: [] },
      data_sources: ['learner_profile'],
    }))
    const wrapper = shallowMount(LearningReport, mountOptions)
    await flushPromises()
    expect(wrapper.text()).toContain('平均得分:尚未测量')
    expect(wrapper.text()).toContain('实操完成率:尚未测量')
  })

  it('renders strict weak points, fit, both coverage sets, next actions, sufficiency, and unmeasured items', async () => {
    mocks.getReport.mockResolvedValue(reportFixture())
    const wrapper = shallowMount(LearningReport, mountOptions)
    await flushPromises()
    expect(wrapper.text()).toContain('数据充分性')
    expect(wrapper.text()).toContain('部分充分')
    expect(wrapper.text()).toContain('两道检索题回答错误')
    expect(wrapper.text()).toContain('复做检索参数练习')
    expect(wrapper.text()).toContain('难度适配')
    expect(wrapper.text()).toContain('偏难')
    expect(wrapper.text()).toContain('用户反馈当前内容偏难')
    expect(wrapper.text()).toContain('课程结构标签')
    expect(wrapper.text()).toContain('学习内容覆盖')
    expect(wrapper.text()).toContain('service_deployment')
    expect(wrapper.text()).toContain('完成部署节点')
    expect(wrapper.text()).toContain('尚未测量项')
    expect(wrapper.text()).toContain('实操表现')
    expect(wrapper.text()).not.toContain('资源难度匹配曲线')
    expect(wrapper.find('.chart').exists()).toBe(false)
  })

  it('shows the rejected-course reason as unmeasured instead of inventing conclusions', async () => {
    mocks.getReport.mockResolvedValue(reportFixture({
      data_sufficiency: 'insufficient', measurement_status: 'not_measured', weak_points: [],
      difficulty_fit: { contract_version: 'phase4.rag.v1', status: 'not_measured', evidence: [] },
      next_actions: ['等待课程通过质量审核后，再开始正式学习与测评。'],
      unmeasured_items: ['课程审核未通过'], data_sources: [],
    }))
    const wrapper = shallowMount(LearningReport, mountOptions)
    await flushPromises()
    expect(wrapper.text()).toContain('课程审核未通过')
    expect(wrapper.text()).toContain('等待课程通过质量审核')
    expect(wrapper.text()).not.toContain('匹配良好')
  })

  it('loads the formal replayable mastery projection without treating it as the legacy report contract', async () => {
    mocks.getReport.mockResolvedValue(reportFixture())
    mocks.getMastery.mockResolvedValue(masteryFixture())

    const wrapper = shallowMount(LearningReport, mountOptions)
    await flushPromises()

    expect(mocks.getMastery).toHaveBeenCalledWith({ data_scope: 'formal' })
    expect(wrapper.text()).toContain('知识点掌握度（可回放）')
    expect(wrapper.text()).toContain('检索策略')
    expect(wrapper.text()).toContain('需要复测')
    expect(wrapper.text()).toContain('合格证据 2/2')
    expect(wrapper.text()).toContain('加权正确率 75%')
    expect(wrapper.text()).toContain('当前重点复习：检索策略')
    expect(wrapper.text()).not.toContain('Demo 演示数据')
  })

  it('renders a read-only formal Stage 8 summary without substituting demo review or memory data', async () => {
    mocks.getReport.mockResolvedValue(reportFixture({
      review_memory_summary: {
        as_of: '2026-08-03T08:00:00Z',
        data_scope: 'formal',
        review: {
          catalog_status: 'not_materialized',
          summary: { overdue: 0, due: 0, upcoming: 0, blocked: 0 },
          candidate_count: 0,
          parameter_status: 'default_unoptimized',
        },
        memory: {
          active_fact_count: 0,
          conflict_count: 0,
          expired_fact_count: 0,
          invalidated_fact_count: 0,
          consents: [
            { purpose: 'scene_learning_memory', decision: 'withdrawn', occurred_at: null, active: false },
            { purpose: 'cross_scene_personalization', decision: 'withdrawn', occurred_at: null, active: false },
          ],
        },
      },
    }))
    const wrapper = shallowMount(LearningReport, mountOptions)
    await flushPromises()

    expect(wrapper.get('[data-testid="review-memory-report-summary"]').text()).toContain('仅显示当前用户的 Formal 正式投影')
    expect(wrapper.text()).toContain('正式复习目录尚未物化')
    expect(wrapper.text()).toContain('FSRS 默认未优化参数')
    expect(wrapper.text()).toContain('场景学习记忆：未同意或已撤回')
    expect(wrapper.text()).not.toContain('Demo 复习')
    expect(wrapper.text()).not.toContain('Demo 记忆')
  })

  it('switches to demo only after an explicit request and renders the data-scope banner', async () => {
    mocks.getReport.mockResolvedValue(reportFixture())
    mocks.getMastery.mockImplementation((params: { data_scope: 'formal' | 'demo' }) => Promise.resolve(masteryFixture({
      data_scope: params.data_scope,
      algorithm_version: 'mastery.rules.v1',
    })))

    const wrapper = shallowMount(LearningReport, mountOptions)
    await flushPromises()
    await wrapper.get('[data-testid="mastery-demo-scope"]').trigger('click')
    await flushPromises()

    expect(mocks.getMastery).toHaveBeenNthCalledWith(1, { data_scope: 'formal' })
    expect(mocks.getMastery).toHaveBeenNthCalledWith(2, { data_scope: 'demo' })
    expect(wrapper.text()).toContain('当前展示的是 Demo 演示数据')
  })

  it('does not replace an unavailable formal projection with demo data', async () => {
    mocks.getReport.mockResolvedValue(reportFixture())
    mocks.getMastery.mockRejectedValue(new Error('formal projection unavailable'))

    const wrapper = shallowMount(LearningReport, mountOptions)
    await flushPromises()

    expect(mocks.getMastery).toHaveBeenCalledWith({ data_scope: 'formal' })
    expect(wrapper.text()).toContain('知识点掌握度暂不可用：formal projection unavailable')
    expect(wrapper.text()).toContain('不会自动切换到 Demo 数据。')
    expect(wrapper.text()).not.toContain('当前展示的是 Demo 演示数据')
  })
})
