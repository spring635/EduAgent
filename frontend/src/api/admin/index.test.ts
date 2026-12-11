import { beforeEach, describe, expect, it, vi } from 'vitest'

const { get, post, patch } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), patch: vi.fn() }))

vi.mock('@/api/request', () => ({
  api: { get, post, patch },
}))

import {
  activateAdminKnowledgeIndex,
  bindAdminCourseKnowledge,
  getAdminGenerationTask,
  getAdminGovernanceOverview,
  getAdminGovernanceDocuments,
  getAdminCourseKnowledgeBindingStatus,
  getAdminKnowledgeReleasePointerStatus,
  publishAdminKnowledgeRelease,
  revokeAdminKnowledgeRelease,
} from './index'

describe('admin API adapters (Stage 12A read-only)', () => {
  beforeEach(() => {
    get.mockReset()
    post.mockReset()
    patch.mockReset()
  })

  it('preserves a blocked Task7 receipt instead of turning it into available data', async () => {
    get.mockResolvedValue({
      id: 9,
      status: 'failed',
      task7_grounding_receipt: {
        availability: 'unavailable',
        data: null,
        reason_code: 'task7_formal_gate_blocked',
      },
    })

    const result = await getAdminGenerationTask(9)

    expect(result.task_id).toBe(9)
    expect(result.task7_receipt).toEqual({
      availability: 'unavailable',
      data: null,
      reason_code: 'task7_formal_gate_blocked',
    })
  })

  it('loads the read-only governance overview', async () => {
    get.mockResolvedValue({
      knowledge: { documents_total: 3 },
      tasks: { multi_agent_tasks_total: 1 },
      learning: { review_logs_total: 5 },
      provenance: { data_scope: 'admin_read_only_projection', data_sources: ['knowledge_document'] },
    })

    const result = await getAdminGovernanceOverview()

    expect(result.knowledge.documents_total).toBe(3)
    expect(get).toHaveBeenCalledWith('/admin/governance/overview', undefined, undefined)
  })

  it('normalizes governance document pages with an id alias', async () => {
    get.mockResolvedValue({
      items: [{ id: 11, document_key: 'rag.md' }],
      page: 1,
      page_size: 20,
      total: 1,
      total_pages: 1,
    })

    const result = await getAdminGovernanceDocuments({ page: 1, page_size: 20 })

    expect(result.items[0].document_key).toBe('rag.md')
    expect(get).toHaveBeenCalledWith('/admin/governance/documents', { page: 1, page_size: 20 }, undefined)
  })

  it('always serializes an explicit CAS revision for controlled writes', async () => {
    post.mockResolvedValue({})

    await activateAdminKnowledgeIndex(7, 'kb-rag', {
      data_scope: 'test',
      index_key: 'default',
      expected_revision: 4,
    })
    let form = post.mock.calls[0][1] as FormData
    expect(form.get('expected_revision')).toBe('4')

    await publishAdminKnowledgeRelease('kb-rag', {
      data_scope: 'test',
      knowledge_base_version: 'v1',
      index_version_id: 7,
      expected_revision: 5,
    })
    form = post.mock.calls[1][1] as FormData
    expect(form.get('knowledge_base_version')).toBe('v1')
    expect(form.get('index_version_id')).toBe('7')
    expect(form.get('expected_revision')).toBe('5')

    await revokeAdminKnowledgeRelease(3, 6, 'admin_revoke')
    form = post.mock.calls[2][1] as FormData
    expect(form.get('expected_revision')).toBe('6')
  })

  it('loads the release pointer before publishing instead of inferring it client-side', async () => {
    get.mockResolvedValue({
      knowledge_base_id: 'kb-rag',
      data_scope: 'test',
      active_release_id: 3,
      pointer_revision: 6,
    })

    const result = await getAdminKnowledgeReleasePointerStatus('kb-rag', 'test')

    expect(result.pointer_revision).toBe(6)
    expect(get).toHaveBeenCalledWith(
      '/admin/knowledge/release/status',
      { knowledge_base_id: 'kb-rag', data_scope: 'test' },
      undefined,
    )
  })

  it('reads the server-owned course binding revision before an admin CAS write', async () => {
    get.mockResolvedValue({
      course_id: 42,
      data_scope: 'demo',
      binding_revision: 3,
      active_binding: null,
      authority_valid: false,
    })

    const result = await getAdminCourseKnowledgeBindingStatus(42, 'demo')

    expect(result.binding_revision).toBe(3)
    expect(get).toHaveBeenCalledWith(
      '/admin/knowledge/course-bindings/42/status',
      { data_scope: 'demo' },
      undefined,
    )
  })

  it('sends an exact JSON course-to-KB binding payload with an explicit CAS revision', async () => {
    post.mockResolvedValue({ id: 8, binding_version: 4, status: 'active', action: 'replaced' })
    const payload = {
      course_id: 42,
      knowledge_base_id: 'kb-rag',
      knowledge_base_version: '2026-08-08',
      index_version_id: 17,
      data_scope: 'test' as const,
      expected_revision: 3,
    }

    await bindAdminCourseKnowledge(payload)

    expect(post).toHaveBeenCalledWith('/admin/knowledge/course-bindings', payload, undefined)
  })
})
