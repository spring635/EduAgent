import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { generationSourceFixture } from '@/test/generation-source-fixture'
import CoursePractice from './CoursePractice.vue'

const mocks = vi.hoisted(() => ({
  getPracticeGuide: vi.fn(),
  getCoursePackage: vi.fn(),
  submitPractice: vi.fn(),
}))

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRoute: () => ({ params: { courseId: '7' }, fullPath: '/courses/7/practice' }),
  useRouter: () => ({ push: vi.fn() }),
}))
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ ensureValidSession: () => true }) }))
vi.mock('@/api/course', () => ({ courseApi: {
  getPracticeGuide: mocks.getPracticeGuide,
  getCoursePackage: mocks.getCoursePackage,
} }))
vi.mock('@/api/learning', () => ({ learningApi: { submitPractice: mocks.submitPractice } }))

const source = generationSourceFixture({
  content_source: 'rule_fallback', fallback_used: true,
  resource_contract_version: 'phase4.rag.v1',
  quality_gate_version: 'phase4.rag.quality.v1',
})

const guide = {
  contract_version: 'phase4.rag.v1', learner_segment: 'backend_developer',
  resource_source: 'rule_fallback', practice_guide_id: 31, title: 'RAG 服务实操',
  objective: '完成可部署、可验证的 RAG 问答接口。', prerequisites: ['已安装 Python', '准备测试文档'],
  steps: [
    { contract_version: 'phase4.rag.v1', step_id: 'load-docs', title: '加载文档',
      instruction: '加载测试文档并记录文档数量。', expected_observation: '日志显示文档加载完成。' },
    { contract_version: 'phase4.rag.v1', step_id: 'build-index', title: '构建索引',
      instruction: '切分文本并写入向量索引。', expected_observation: '索引条目数量大于零。' },
    { contract_version: 'phase4.rag.v1', step_id: 'serve-query', title: '提供查询接口',
      instruction: '启动 FastAPI 并发送一个查询请求。', expected_observation: '接口返回答案和检索片段。' },
  ],
  expected_deliverables: ['接口代码', '一次成功请求记录'],
  validation_criteria: ['接口返回 200', '结果包含检索内容'],
  acceptance_criteria: ['接口返回 200', '结果包含检索内容'],
  common_errors: [{ contract_version: 'phase4.rag.v1', symptom: '召回结果为空', likely_cause: '索引未持久化' }],
  troubleshooting: [{ contract_version: 'phase4.rag.v1', check: '检查索引条目数',
    action: '重新执行文档写入', expected_result: '索引条目数恢复' }],
  knowledge_tags: ['document_loading', 'retrieval', 'service_deployment'],
}

const packageResult = (qualityStatus: 'approved' | 'warning' | 'rejected') => ({
  quality_status: qualityStatus,
  can_start_learning: qualityStatus !== 'rejected',
  quality_message: qualityStatus === 'rejected' ? '结构化资源审核未通过' : '部分内容需要留意',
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

describe('CoursePractice Phase 4 resource', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getPracticeGuide.mockResolvedValue(guide)
    mocks.getCoursePackage.mockResolvedValue(packageResult('approved'))
  })

  it('renders the complete executable practice contract with at least three numbered steps', async () => {
    const wrapper = shallowMount(CoursePractice, { global: { stubs } })
    await flushPromises()
    expect(wrapper.text()).toContain('完成可部署、可验证的 RAG 问答接口')
    expect(wrapper.text()).toContain('已安装 Python')
    expect(wrapper.findAll('.practice-steps > li')).toHaveLength(3)
    expect(wrapper.text()).toContain('加载测试文档并记录文档数量')
    expect(wrapper.text()).toContain('日志显示文档加载完成')
    expect(wrapper.text()).toContain('预期交付物')
    expect(wrapper.text()).toContain('一次成功请求记录')
    expect(wrapper.text()).toContain('验证标准')
    expect(wrapper.text()).toContain('召回结果为空')
    expect(wrapper.text()).toContain('索引未持久化')
    expect(wrapper.text()).toContain('故障排查')
    expect(wrapper.text()).toContain('重新执行文档写入')
  })

  it('keeps rejected practice visible but disables submission with an audit block', async () => {
    mocks.getCoursePackage.mockResolvedValue(packageResult('rejected'))
    const wrapper = shallowMount(CoursePractice, { global: { stubs } })
    await flushPromises()
    expect(wrapper.text()).toContain('RAG 服务实操')
    expect(wrapper.text()).toContain('审核未通过')
    const submit = wrapper.findAll('button').find((item) => item.text().includes('提交实操'))
    expect(submit?.attributes('disabled')).toBeDefined()
  })

  it('keeps warning practice usable with a visible warning', async () => {
    mocks.getCoursePackage.mockResolvedValue(packageResult('warning'))
    const wrapper = shallowMount(CoursePractice, { global: { stubs } })
    await flushPromises()
    expect(wrapper.text()).toContain('审核提示')
    expect(wrapper.text()).toContain('部分内容需要留意')
    const submit = wrapper.findAll('button').find((item) => item.text().includes('提交实操'))
    expect(submit?.attributes('disabled')).toBeUndefined()
  })
})
