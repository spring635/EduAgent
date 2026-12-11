import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AdminGenerationTaskDetail } from '@/api/admin/types'
import GenerationTaskDetail from './GenerationTaskDetail.vue'

const routeControl = vi.hoisted(() => ({
  route: null as { params: { taskId: string } } | null,
}))
const mocks = vi.hoisted(() => ({
  getTask: vi.fn(),
  cancelApi: vi.fn(),
  push: vi.fn(),
}))

vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  routeControl.route = reactive({ params: { taskId: '42' } })
  return {
    useRoute: () => routeControl.route,
    useRouter: () => ({ push: mocks.push }),
  }
})

vi.mock('@/api/admin', () => ({
  getAdminGenerationTask: mocks.getTask,
  cancelAdminGenerationTask: mocks.cancelApi,
}))

vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  ElMessageBox: { confirm: vi.fn().mockResolvedValue('confirm') },
}))

const buttonStub = {
  props: ['disabled', 'loading'],
  emits: ['click'],
  template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
}

const commonStubs = {
  AdminPageHeader: { template: '<header><slot name="actions" /></header>' },
  AdminStatePanel: true,
  AdminStatusTag: true,
  AdminEvidenceSections: true,
  ElTimeline: { template: '<div><slot /></div>' },
  ElTimelineItem: { template: '<div><slot /></div>' },
  ElButton: buttonStub,
}

function task(status: string = 'created'): AdminGenerationTaskDetail {
  return {
    task_id: 42,
    status,
    current_stage: 'planning',
    content_source: 'seed',
    task7_receipt: {
      availability: 'unavailable',
      data: null,
      reason_code: 'task7_formal_gate_blocked',
    },
  }
}

function mountDetail() {
  return shallowMount(GenerationTaskDetail, { global: { stubs: commonStubs } })
}

describe('GenerationTaskDetail Stage 12B controlled operations', () => {
  beforeEach(() => {
    routeControl.route!.params.taskId = '42'
    vi.clearAllMocks()
    mocks.getTask.mockResolvedValue(task())
    mocks.cancelApi.mockResolvedValue({ task_id: 42, status: 'cancelled', changed: true })
  })

  it('shows the cancel control for a running/created task', async () => {
    const wrapper = mountDetail()
    await flushPromises()

    expect(mocks.getTask).toHaveBeenCalledWith('42', expect.any(Object))
    expect(wrapper.text()).toContain('任务 ID')
    // Stage 12B 受控操作：created/running 任务展示“取消任务”按钮
    expect(wrapper.text()).toContain('取消任务')
  })

  it('calls the audited cancel API when the cancel button is clicked', async () => {
    const wrapper = mountDetail()
    await flushPromises()

    const cancel = wrapper.findAll('button').find((b) => b.text().includes('取消任务'))
    await cancel!.trigger('click')
    await flushPromises()

    expect(mocks.cancelApi).toHaveBeenCalledWith(42)
  })

  it('navigates back to the generation task list', async () => {
    const wrapper = mountDetail()
    await flushPromises()

    const back = wrapper.findAll('button').find((b) => b.text().includes('返回列表'))
    await back!.trigger('click')
    expect(mocks.push).toHaveBeenCalledWith('/admin/generation-tasks')
  })
})
