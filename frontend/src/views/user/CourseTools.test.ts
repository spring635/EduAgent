import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiRequestError } from '@/api/request'

const mocks = vi.hoisted(() => ({
  getPblTemplates: vi.fn(),
  seedPblTemplate: vi.fn(),
  startPblSession: vi.fn(),
  getPblSession: vi.fn(),
  submitPblSubmission: vi.fn(),
  requestCourseExport: vi.fn(),
  downloadStage14Artifact: vi.fn(),
  createStormNote: vi.fn(),
}))

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRoute: () => ({ params: { courseId: '7' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

vi.mock('@/api/stage14', () => mocks)

import CourseTools from './CourseTools.vue'

const template = {
  template_id: 12,
  template_uuid: 'pbl-rag-service',
  title: 'RAG 问答服务开发实战',
  ruleset_version: 'pbl.rule.v1',
  data_scope: 'demo' as const,
  tool_whitelist: ['artifact', 'review'],
  milestone_schema: [
    {
      milestone: 'm1',
      title: '最小可运行 RAG 服务',
      microtasks: [
        {
          key: 'm1-t1',
          title: '设计检索流程',
          expected_keys: ['flow', 'components'],
          max_score: 5,
          criteria: [
            { name: 'flow_present', weight: 3 },
            { name: 'components_listed', weight: 2 },
          ],
        },
      ],
    },
  ],
}

const actionButtonStub = {
  props: ['disabled'],
  emits: ['click'],
  template: '<button type="button" :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
}

function mountPage() {
  return shallowMount(CourseTools, {
    global: {
      stubs: {
        ActionButton: actionButtonStub,
        ContentCard: { template: '<section><slot name="header" /><slot /><slot name="footer" /></section>' },
        PageHeader: { template: '<header><slot name="actions" /></header>' },
        StatusTag: { props: ['label'], template: '<span>{{ label }}</span>' },
        EmptyState: { template: '<div><slot name="action" /><slot /></div>' },
      },
    },
  })
}

describe('CourseTools Stage 14 user entry', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getPblTemplates.mockResolvedValue({ course_id: 7, items: [template] })
    mocks.getPblSession.mockResolvedValue({
      session_uuid: 'session-1', status: 'in_progress', milestone_index: 0, submissions: [],
    })
  })

  it('loads a server-provided template but does not request export until an explicit click', async () => {
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('RAG 问答服务开发实战')
    expect(mocks.requestCourseExport).not.toHaveBeenCalled()

    await wrapper.get('[data-testid="export-pptx"]').trigger('click')
    await flushPromises()
    expect(mocks.requestCourseExport).toHaveBeenCalledWith(7, 'pptx', 'demo')
  })

  it('does not default to demo or dispatch export/STORM when the server has no active template scope', async () => {
    mocks.getPblTemplates.mockResolvedValue({ course_id: 7, items: [] })
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.get('[data-testid="course-tools-scope-unavailable"]').text())
      .toContain('没有可供导出或研究笔记使用的服务端数据范围')
    await wrapper.get('[data-testid="storm-topic"]').setValue('RAG 流程')
    expect(wrapper.get('[data-testid="export-pptx"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="storm-submit"]').attributes('disabled')).toBeDefined()
    expect(mocks.requestCourseExport).not.toHaveBeenCalled()
    expect(mocks.createStormNote).not.toHaveBeenCalled()
  })

  it('renders the server knowledge-insufficient status instead of inventing citations', async () => {
    mocks.createStormNote.mockResolvedValue({
      artifact_uuid: 'a'.repeat(32),
      execution_mode: 'offline_rule',
      note: {
        contract_version: 'storm.research-note.v1', topic: 'RAG 流程', data_scope: 'demo',
        execution_mode: 'offline_rule', knowledge_base_id: null, knowledge_base_version: null,
        knowledge_binding_status: 'missing', knowledge_insufficient: true,
        provider_role: 'none', provider_calls: 0, estimated_cost_micros: 0, attempts: 1,
        fallback_used: false, fallback_reason: 'knowledge_binding_missing',
        sections: [{ heading: '问题边界', viewpoint: 'definition', key_points: ['知识不足'], chunk_refs: [], knowledge_insufficient: true }],
      },
    })
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.get('[data-testid="storm-topic"]').setValue('RAG 流程')
    await wrapper.get('[data-testid="storm-submit"]').trigger('click')
    await flushPromises()

    expect(mocks.createStormNote).toHaveBeenCalledWith({
      course_id: 7, topic: 'RAG 流程', data_scope: 'demo',
    })
    expect(wrapper.text()).toContain('知识不足')
    expect(wrapper.text()).toContain('未检索到可验证的课程证据')
  })

  it('refuses an out-of-schema PBL payload before dispatch while the server remains authoritative', async () => {
    mocks.startPblSession.mockResolvedValue({
      session_uuid: 'session-1', status: 'in_progress', milestone_index: 0,
    })
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.get('[data-testid="pbl-start"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="pbl-payload"]').setValue('{"untrusted_truth": true}')
    await wrapper.get('[data-testid="pbl-submit"]').trigger('click')
    await flushPromises()

    expect(mocks.submitPblSubmission).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('仅允许当前微任务声明的键')
  })

  it('renders no export result placeholder until an artifact or an error exists', async () => {
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.find('[data-testid="export-result"]').exists()).toBe(false)
  })

  it('reports export gate failures once without duplicating the feature code', async () => {
    mocks.requestCourseExport.mockRejectedValueOnce(
      new ApiRequestError('feature_disabled: pbl_enabled=false', { status: 400 }),
    )
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.get('[data-testid="export-pptx"]').trigger('click')
    await flushPromises()

    const result = wrapper.get('[data-testid="export-result"]')
    expect(result.text()).toBe('功能当前不可用：feature_disabled: pbl_enabled=false')
    expect(result.text().split('feature_disabled').length - 1).toBe(1)
  })
})
