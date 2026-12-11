import { flushPromises, shallowMount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import GenerationSourceNotice from '@/components/common/GenerationSourceNotice.vue'
import { generationSourceFixture } from '@/test/generation-source-fixture'
import type { CourseReviewReport } from '@/api/course'
import CoursePath from './CoursePath.vue'

const mocks = vi.hoisted(() => ({
  getCourseLearningPath: vi.fn(),
  getCourseReviewReport: vi.fn(),
}))
const source = generationSourceFixture({ content_source: 'rule_fallback', fallback_used: true })

const pathResult = {
  contract_version: 'phase4.rag.v1', learner_segment: 'beginner',
  resource_source: 'rule_fallback', current_node_id: 'understand-rag',
  path_nodes: [
    { order: 1, contract_version: 'phase4.rag.v1', node_id: 'understand-rag',
      title: '理解 RAG 流程', goal: '说明检索增强生成的输入输出。',
      knowledge_tags: ['rag_overview', 'retrieval'], required_deliverable: '一张 RAG 流程图',
      completion_criteria: '能够口头说明四个主要环节。', recommended_minutes: 35,
      next_node_id: 'run-demo', status: 'current' },
    { order: 2, contract_version: 'phase4.rag.v1', node_id: 'run-demo',
      title: '运行最小 Demo', goal: '完成一次本地问答。',
      knowledge_tags: ['document_loading', 'answer_generation'], required_deliverable: '一次问答记录',
      completion_criteria: '输入问题后能够得到回答。', recommended_minutes: 45,
      next_node_id: null, status: 'pending' },
  ],
  next_recommendation: '完成当前节点后进入最小 Demo。', generation_source: source,
}

const contentCardStub = {
  props: ['title'],
  template: '<section><h2 v-if="title">{{ title }}</h2><slot /></section>',
}

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRoute: () => ({ params: { courseId: '7' } }),
  useRouter: () => ({ push: vi.fn(), back: vi.fn() }),
}))
vi.mock('@/api/course', () => ({ courseApi: {
  getCourseLearningPath: mocks.getCourseLearningPath,
  getCourseReviewReport: mocks.getCourseReviewReport,
} }))

describe('CoursePath source transparency', () => {
  it('passes the server learning-path DTO unchanged to the shared renderer', async () => {
    mocks.getCourseLearningPath.mockResolvedValue(pathResult)
    mocks.getCourseReviewReport.mockResolvedValue(null)
    const wrapper = shallowMount(CoursePath)
    await flushPromises()
    expect(wrapper.getComponent(GenerationSourceNotice).props('summary')).toStrictEqual(source)
  })

  it('renders each node goal, deliverable, completion criteria, minutes, and next node', async () => {
    mocks.getCourseLearningPath.mockResolvedValue(pathResult)
    mocks.getCourseReviewReport.mockResolvedValue(null)
    const wrapper = shallowMount(CoursePath, {
      global: { stubs: { ContentCard: contentCardStub, StatusTag: {
        props: ['label'], template: '<span>{{ label }}</span>',
      } } },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('说明检索增强生成的输入输出')
    expect(wrapper.text()).toContain('一张 RAG 流程图')
    expect(wrapper.text()).toContain('能够口头说明四个主要环节')
    expect(wrapper.text()).toContain('35 分钟')
    expect(wrapper.text()).toContain('下一节点：运行最小 Demo')
    expect(wrapper.text()).toContain('课程结构标签')
    expect(wrapper.text()).toContain('rag_overview')
  })

  it('keeps a rejected path inspectable and shows the blocked audit state', async () => {
    mocks.getCourseLearningPath.mockResolvedValue(pathResult)
    mocks.getCourseReviewReport.mockResolvedValue({
      review_status: 'rejected', risk_level: 'high', hallucination_risk: null,
      knowledge_coverage: null, difficulty_match: null, metrics_status: 'not_measured',
      summary: '', quality_status: 'rejected', quality_message: '学习路径审核未通过',
      can_start_learning: false,
    })
    const wrapper = shallowMount(CoursePath, { global: { stubs: { ContentCard: contentCardStub } } })
    await flushPromises()
    expect(wrapper.text()).toContain('理解 RAG 流程')
    expect(wrapper.text()).toContain('审核未通过')
    expect(wrapper.text()).toContain('当前仅可查看')
  })

  it('keeps warning paths available with a visible warning', async () => {
    mocks.getCourseLearningPath.mockResolvedValue(pathResult)
    mocks.getCourseReviewReport.mockResolvedValue({
      review_status: 'warning', risk_level: 'medium', hallucination_risk: null,
      knowledge_coverage: null, difficulty_match: null, metrics_status: 'not_measured',
      summary: '', quality_status: 'warning', quality_message: '路径节点存在复核提示',
      can_start_learning: true,
    })
    const wrapper = shallowMount(CoursePath, { global: { stubs: { ContentCard: contentCardStub } } })
    await flushPromises()
    expect(wrapper.text()).toContain('审核提示')
    expect(wrapper.text()).toContain('路径节点存在复核提示')
    expect(wrapper.text()).toContain('完成当前节点后进入最小 Demo')
  })

  it('labels null audit metrics as not measured instead of showing a fixed conclusion', async () => {
    const reviewReport: CourseReviewReport = {
      review_status: 'passed',
      risk_level: 'not_measured',
      hallucination_risk: null,
      knowledge_coverage: null,
      difficulty_match: null,
      metrics_status: 'not_measured',
      summary: '课程内容基本符合知识依据，难度适合当前学习者。',
    }
    mocks.getCourseLearningPath.mockResolvedValue({
      path_nodes: [{ order: 1, title: 'RAG 基础', status: 'current' }],
      next_recommendation: '继续完成检索练习', generation_source: source,
    })
    mocks.getCourseReviewReport.mockResolvedValue(reviewReport)

    const wrapper = shallowMount(CoursePath, {
      global: {
        stubs: {
          ContentCard: { template: '<section><slot /></section>' },
        },
      },
    })
    await flushPromises()

    const summary = wrapper.get('[data-testid="review-metrics-summary"]').text()
    const riskLabels = wrapper
      .findAllComponents({ name: 'StatusTag' })
      .map((component) => component.props('label'))
    expect(summary).toContain('尚未测量')
    expect(summary).not.toContain('基本符合知识依据')
    expect(riskLabels).toContain('风险：尚未测量')
  })
})
