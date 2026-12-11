import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import KnowledgeOperations from './KnowledgeOperations.vue'

const mocks = vi.hoisted(() => ({
  activateIndex: vi.fn(),
  bindCourseKnowledge: vi.fn(),
  buildIndex: vi.fn(),
  getBindingStatus: vi.fn(),
  getEvalRuns: vi.fn(),
  getReleases: vi.fn(),
  getReleasePointer: vi.fn(),
  ingest: vi.fn(),
  publishRelease: vi.fn(),
  revokeRelease: vi.fn(),
  rollbackIndex: vi.fn(),
  validateIndex: vi.fn(),
  messageError: vi.fn(),
  messageSuccess: vi.fn(),
  messageWarning: vi.fn(),
}))

vi.mock('@/api/admin', () => ({
  activateAdminKnowledgeIndex: mocks.activateIndex,
  bindAdminCourseKnowledge: mocks.bindCourseKnowledge,
  buildAdminKnowledgeIndex: mocks.buildIndex,
  getAdminCourseKnowledgeBindingStatus: mocks.getBindingStatus,
  getAdminGovernanceEvalRuns: mocks.getEvalRuns,
  getAdminGovernanceReleases: mocks.getReleases,
  getAdminKnowledgeReleasePointerStatus: mocks.getReleasePointer,
  ingestAdminKnowledge: mocks.ingest,
  publishAdminKnowledgeRelease: mocks.publishRelease,
  revokeAdminKnowledgeRelease: mocks.revokeRelease,
  rollbackAdminKnowledgeIndex: mocks.rollbackIndex,
  validateAdminKnowledgeIndex: mocks.validateIndex,
}))

vi.mock('element-plus', () => ({
  ElMessage: {
    error: mocks.messageError,
    success: mocks.messageSuccess,
    warning: mocks.messageWarning,
  },
}))

vi.mock('@/composables/useAdminQuery', async () => {
  const { ref } = await import('vue')
  return {
    useAdminQuery: () => ({
      value: ref({ items: [] }),
      state: ref('ready'),
      message: ref(''),
      reload: vi.fn(),
    }),
  }
})

const inputStub = {
  props: ['modelValue'],
  emits: ['update:modelValue'],
  template: '<input v-bind="$attrs" :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" />',
}

const numberInputStub = {
  props: ['modelValue'],
  emits: ['update:modelValue'],
  template: '<input v-bind="$attrs" :value="modelValue" @input="$emit(\'update:modelValue\', Number($event.target.value))" />',
}

const buttonStub = {
  props: ['disabled', 'loading'],
  emits: ['click'],
  template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
}

const commonStubs = {
  AdminPageHeader: { template: '<header><slot /></header>' },
  AdminStatePanel: true,
  AdminStatusTag: true,
  ElAlert: { props: ['title'], template: '<div v-bind="$attrs">{{ title }}</div>' },
  ElButton: buttonStub,
  ElForm: { template: '<form><slot /></form>' },
  ElFormItem: { template: '<div><slot /></div>' },
  ElInput: inputStub,
  ElInputNumber: numberInputStub,
  ElRadio: { template: '<label><slot /></label>' },
  ElRadioGroup: { template: '<div><slot /></div>' },
  ElTabPane: { template: '<section><slot /></section>' },
  ElTabs: { template: '<div><slot /></div>' },
  ElTable: { template: '<table><slot /></table>' },
  ElTableColumn: true,
}

const activeBinding = {
  id: 8,
  course_id: 42,
  data_scope: 'test',
  knowledge_base_id: 'kb-rag',
  knowledge_base_version: '2026-08-08',
  index_version_id: 17,
  binding_version: 3,
  status: 'active',
  bound_by_user_id: 1,
  bound_at: '2026-08-08T12:00:00Z',
  retired_at: null,
}

function mountOperations() {
  return shallowMount(KnowledgeOperations, { global: { stubs: commonStubs } })
}

describe('KnowledgeOperations Course -> KB/index binding', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getBindingStatus.mockResolvedValue({
      course_id: 42,
      data_scope: 'test',
      binding_revision: 3,
      active_binding: activeBinding,
      authority_valid: true,
    })
    mocks.bindCourseKnowledge.mockResolvedValue({
      ...activeBinding,
      binding_version: 4,
      action: 'replaced',
      authority: {
        index: { id: 17, index_key: 'default', knowledge_base_id: 'kb-rag', data_scope: 'test', status: 'active', signature_complete: true },
        content_release: { id: 4, release_revision: 5, knowledge_base_id: 'kb-rag', knowledge_base_version: '2026-08-08', data_scope: 'test', index_version_id: 17, is_active: true },
      },
    })
  })

  it('does not read or create a binding until an administrator explicitly asks to read its status', () => {
    const wrapper = mountOperations()

    expect(mocks.getBindingStatus).not.toHaveBeenCalled()
    expect(mocks.bindCourseKnowledge).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="course-binding-not-read"]').text())
      .toContain('不会由客户端猜测或创建绑定')
  })

  it('reads and displays the server-owned binding revision without inferring a local one', async () => {
    const wrapper = mountOperations()
    await wrapper.get('[data-testid="course-binding-course-id"]').setValue(42)
    await wrapper.get('[data-testid="course-binding-read"]').trigger('click')
    await flushPromises()

    expect(mocks.getBindingStatus).toHaveBeenCalledWith(42, 'test')
    expect(wrapper.get('[data-testid="course-binding-current"]').text()).toContain('kb-rag')
    expect(wrapper.get('[data-testid="course-binding-revision"]').text()).toContain('3')
  })

  it('reloads the binding revision and sends it as the exact CAS token for a replacement', async () => {
    const replacementBinding = { ...activeBinding, binding_version: 4 }
    mocks.getBindingStatus
      .mockResolvedValueOnce({
        course_id: 42,
        data_scope: 'test',
        binding_revision: 3,
        active_binding: activeBinding,
        authority_valid: true,
      })
      .mockResolvedValueOnce({
        course_id: 42,
        data_scope: 'test',
        binding_revision: 3,
        active_binding: activeBinding,
        authority_valid: true,
      })
      .mockResolvedValueOnce({
        course_id: 42,
        data_scope: 'test',
        binding_revision: 4,
        active_binding: replacementBinding,
        authority_valid: true,
      })
    const wrapper = mountOperations()
    await wrapper.get('[data-testid="course-binding-course-id"]').setValue(42)
    await wrapper.get('[data-testid="course-binding-kb-id"]').setValue('kb-rag')
    await wrapper.get('[data-testid="course-binding-kb-version"]').setValue('2026-08-08')
    await wrapper.get('[data-testid="course-binding-index-version"]').setValue(17)
    await wrapper.get('[data-testid="course-binding-read"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="course-binding-submit"]').trigger('click')
    await flushPromises()

    expect(mocks.getBindingStatus).toHaveBeenCalledTimes(3)
    expect(mocks.getBindingStatus).toHaveBeenNthCalledWith(1, 42, 'test')
    expect(mocks.getBindingStatus).toHaveBeenNthCalledWith(2, 42, 'test')
    expect(mocks.getBindingStatus).toHaveBeenNthCalledWith(3, 42, 'test')
    expect(mocks.bindCourseKnowledge).toHaveBeenCalledWith({
      course_id: 42,
      knowledge_base_id: 'kb-rag',
      knowledge_base_version: '2026-08-08',
      index_version_id: 17,
      data_scope: 'test',
      expected_revision: 3,
    })
    expect(wrapper.get('[data-testid="course-binding-current"]').text()).toContain('kb-rag')
    expect(wrapper.get('[data-testid="course-binding-revision"]').text()).toContain('4')
  })

  it('shows that a historic active binding is not current retrieval authority when server verification fails', async () => {
    mocks.getBindingStatus.mockResolvedValue({
      course_id: 42,
      data_scope: 'test',
      binding_revision: 3,
      active_binding: activeBinding,
      authority_valid: false,
    })
    const wrapper = mountOperations()
    await wrapper.get('[data-testid="course-binding-course-id"]').setValue(42)
    await wrapper.get('[data-testid="course-binding-read"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="course-binding-authority-invalid"]').text())
      .toContain('authority_valid=false')
    await wrapper.get('[data-testid="course-binding-kb-id"]').setValue('kb-rag')
    await wrapper.get('[data-testid="course-binding-kb-version"]').setValue('2026-08-08')
    await wrapper.get('[data-testid="course-binding-index-version"]').setValue(17)
    expect(wrapper.get('[data-testid="course-binding-submit"]').attributes('disabled')).toBeUndefined()
  })

  it('does not write from form fields alone before the administrator has read the current CAS revision', async () => {
    const wrapper = mountOperations()
    await wrapper.get('[data-testid="course-binding-course-id"]').setValue(42)
    await wrapper.get('[data-testid="course-binding-kb-id"]').setValue('kb-rag')
    await wrapper.get('[data-testid="course-binding-kb-version"]').setValue('2026-08-08')
    await wrapper.get('[data-testid="course-binding-index-version"]').setValue(17)

    expect(wrapper.get('[data-testid="course-binding-submit"]').attributes('disabled')).toBeDefined()
    expect(mocks.getBindingStatus).not.toHaveBeenCalled()
    expect(mocks.bindCourseKnowledge).not.toHaveBeenCalled()
  })

  it('shows a safe unavailable state and does not write when the current revision cannot be read', async () => {
    mocks.getBindingStatus.mockRejectedValue(new Error('forbidden'))
    const wrapper = mountOperations()
    await wrapper.get('[data-testid="course-binding-course-id"]').setValue(42)
    await wrapper.get('[data-testid="course-binding-read"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="course-binding-unavailable"]').text())
      .toContain('无法读取当前课程知识绑定')
    expect(mocks.bindCourseKnowledge).not.toHaveBeenCalled()
  })
})
