import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { generationSourceFixture } from '@/test/generation-source-fixture'
import CourseTest from './CourseTest.vue'

const mocks = vi.hoisted(() => ({
  getCourseTestItems: vi.fn(),
  getCoursePackage: vi.fn(),
  submitTest: vi.fn(),
}))

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRoute: () => ({ params: { courseId: '7' }, fullPath: '/courses/7/test' }),
  useRouter: () => ({ push: vi.fn() }),
}))
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ ensureValidSession: () => true }) }))
vi.mock('@/api/course', () => ({ courseApi: {
  getCourseTestItems: mocks.getCourseTestItems,
  getCoursePackage: mocks.getCoursePackage,
} }))
vi.mock('@/api/learning', () => ({ learningApi: { submitTest: mocks.submitTest } }))

const source = generationSourceFixture({
  content_source: 'rule_fallback', fallback_used: true,
  resource_contract_version: 'phase4.rag.v1',
  quality_gate_version: 'phase4.rag.quality.v1',
})

const testResult = {
  course_id: 7, contract_version: 'phase4.rag.v1', learner_segment: 'knowledge_operator',
  resource_source: 'rule_fallback', assessment_title: '知识运营 RAG 测评',
  items: [{ id: 41, contract_version: 'phase4.rag.v1', resource_source: 'rule_fallback',
    item_id: 'evaluate-retrieval', question_type: 'scenario',
    question: '召回结果与业务问题不匹配时，应先检查什么？', options: [],
    difficulty: 'intermediate', score: 25, assessment_dimension: 'effect_evaluation',
    knowledge_tags: ['retrieval', 'effect_evaluation'], learner_segment: 'knowledge_operator',
    expected_capability: '能够基于检索记录判断召回质量并提出调整方案。' }],
}

const packageResult = (qualityStatus: 'approved' | 'warning' | 'rejected') => ({
  quality_status: qualityStatus,
  can_start_learning: qualityStatus !== 'rejected',
  quality_message: qualityStatus === 'rejected' ? '测评资源审核未通过' : '测评含有需要留意的风险',
  generation_source: source,
})

const stubs = {
  ContentCard: {
    props: ['title'],
    template: '<section><h2 v-if="title">{{ title }}</h2><slot /><slot name="footer" /></section>',
  },
  ActionButton: { props: ['disabled'], template: '<button :disabled="disabled"><slot /></button>' },
  StatusTag: { props: ['label'], template: '<span>{{ label }}</span>' },
}

describe('CourseTest Phase 4 resource', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getCourseTestItems.mockResolvedValue(testResult)
    mocks.getCoursePackage.mockResolvedValue(packageResult('approved'))
  })

  it('renders assessment dimension, difficulty, segment, tags, and expected capability', async () => {
    const wrapper = shallowMount(CourseTest, { global: { stubs } })
    await flushPromises()
    expect(wrapper.text()).toContain('知识运营 RAG 测评')
    expect(wrapper.text()).toContain('效果评估')
    expect(wrapper.text()).toContain('中级')
    expect(wrapper.text()).toContain('知识运营人员')
    expect(wrapper.text()).toContain('retrieval')
    expect(wrapper.text()).toContain('effect_evaluation')
    expect(wrapper.text()).toContain('能够基于检索记录判断召回质量')
  })

  it('keeps rejected assessment visible but disables submission with an audit block', async () => {
    mocks.getCoursePackage.mockResolvedValue(packageResult('rejected'))
    const wrapper = shallowMount(CourseTest, { global: { stubs } })
    await flushPromises()
    expect(wrapper.text()).toContain('召回结果与业务问题不匹配')
    expect(wrapper.text()).toContain('审核未通过')
    const submit = wrapper.findAll('button').find((item) => item.text().includes('提交测试'))
    expect(submit?.attributes('disabled')).toBeDefined()
  })

  it('keeps warning assessment usable with a visible warning', async () => {
    mocks.getCoursePackage.mockResolvedValue(packageResult('warning'))
    const wrapper = shallowMount(CourseTest, { global: { stubs } })
    await flushPromises()
    expect(wrapper.text()).toContain('审核提示')
    expect(wrapper.text()).toContain('测评含有需要留意的风险')
    const submit = wrapper.findAll('button').find((item) => item.text().includes('提交测试'))
    expect(submit?.attributes('disabled')).toBeUndefined()
  })
})
