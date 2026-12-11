import { enableAutoUnmount, shallowMount } from '@vue/test-utils'
import { reactive } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { GenerationUserAction } from '@/composables/useGenerationTask'
import type {
  GenerationResultSnapshot,
  GenerationTaskSnapshot,
} from '@/components/courseGeneration/generation-panel-types'
import GenerationCollaboration from './GenerationCollaboration.vue'

const route = reactive({
  params: { taskId: '42' },
  query: {} as Record<string, string>,
  fullPath: '/generation/42/collaboration',
})
const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }))
const notify = vi.hoisted(() => vi.fn())
const controller = vi.hoisted(() => ({
  sourceSummary: { value: null },
  task: { value: null as GenerationTaskSnapshot | null },
  progress: { value: null },
  result: { value: null as GenerationResultSnapshot | null },
  isSubmitting: { value: false },
  isPolling: { value: false },
  isCancelling: { value: false },
  userAction: { value: null as GenerationUserAction | null },
  pendingClarification: { value: null },
  submitGoal: vi.fn(),
  continueAfterClarification: vi.fn(),
  cancel: vi.fn(),
  retryPolling: vi.fn(),
  stop: vi.fn(),
  restoreFromRoute: vi.fn().mockResolvedValue(undefined),
}))

vi.mock('@/composables/useGenerationTask', () => ({
  useGenerationTask: () => controller,
}))

vi.mock('element-plus', () => ({
  ElNotification: notify,
}))

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('vue-router')>()
  return {
    ...actual,
    useRoute: () => route,
    useRouter: () => router,
  }
})

enableAutoUnmount(afterEach)

describe('GenerationCollaboration view', () => {
  beforeEach(() => {
    route.params.taskId = '42'
    route.query = {}
    controller.stop.mockClear()
    controller.restoreFromRoute.mockClear()
    controller.task.value = null
    controller.userAction.value = null
    controller.result.value = null
    router.push.mockClear()
    notify.mockClear()
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('restores the route task and stops the old session when the task changes', async () => {
    const wrapper = shallowMount(GenerationCollaboration, {
      global: { stubs: { AgentCollaborationPanel: true } },
    })
    await wrapper.vm.$nextTick()
    expect(controller.restoreFromRoute).toHaveBeenCalledTimes(1)
    controller.stop.mockClear()
    controller.restoreFromRoute.mockClear()

    route.params.taskId = '43'
    await wrapper.vm.$nextTick()

    expect(controller.stop).toHaveBeenCalledWith('route-change')
    expect(controller.restoreFromRoute).toHaveBeenCalledTimes(1)
    expect(wrapper.get('[data-testid="collaboration-route-controller"]').attributes('data-task-id')).toBe('43')
  })

  it('does not poll for the explicit development-only collaboration fixture', async () => {
    vi.stubEnv('VITE_VISUAL_FIXTURES', 'true')
    route.query = { __visual: 'agent-collaboration' }
    controller.restoreFromRoute.mockClear()

    shallowMount(GenerationCollaboration, {
      global: { stubs: { AgentCollaborationPanel: true } },
    })
    await Promise.resolve()

    expect(controller.restoreFromRoute).not.toHaveBeenCalled()
  })

  it('returns to the same task overview and opens the generated course', async () => {
    const wrapper = shallowMount(GenerationCollaboration)
    const panel = wrapper.getComponent({ name: 'AgentCollaborationPanel' })

    panel.vm.$emit('back')
    panel.vm.$emit('open-result', 91)
    await wrapper.vm.$nextTick()

    expect(router.push.mock.calls).toEqual([
      ['/generation/42'],
      ['/courses/91'],
    ])
  })

  it('stops the active polling session when the detail route unmounts', () => {
    const wrapper = shallowMount(GenerationCollaboration, {
      global: { stubs: { AgentCollaborationPanel: true } },
    })
    controller.stop.mockClear()

    wrapper.unmount()

    expect(controller.stop).toHaveBeenCalledWith('unmount')
  })

  it('shows a task error as an exclusive empty state instead of fake zero-percent progress', async () => {
    controller.userAction.value = {
      code: 'task_not_found',
      message: '任务不存在或当前账号无法访问。',
    }

    const wrapper = shallowMount(GenerationCollaboration)
    await wrapper.vm.$nextTick()

    expect(wrapper.findComponent({ name: 'AgentCollaborationPanel' }).exists()).toBe(false)
    expect(wrapper.get('[data-testid="collaboration-empty-state"]').text()).toContain('任务不存在或当前账号无法访问。')
    expect(wrapper.text()).not.toContain('0%')
    expect(wrapper.text()).not.toContain('课程生成中')
  })

  it('lights the immersive entry only while running with an early publish course', async () => {
    controller.task.value = {
      task_id: 42,
      status: 'running',
      current_stage: 'assessment',
      progress: 70,
      early_publish_course_id: 26,
    }

    const wrapper = shallowMount(GenerationCollaboration, {
      global: { stubs: { AgentCollaborationPanel: true } },
    })
    await wrapper.vm.$nextTick()

    // 入口点亮，但协作面板仍然并存，不再被互斥分支整体替换。
    expect(wrapper.findComponent({ name: 'AgentCollaborationPanel' }).exists()).toBe(true)
    const bar = wrapper.get('[data-testid="collaboration-immersive-bar"]')
    expect(bar.get('[data-testid="enter-immersive-learning"]').text()).toContain('进入沉浸式学习')
    await bar.get('[data-testid="enter-immersive-learning"]').trigger('click')

    // 学习入口与"我的课程→继续学习"同目标：完整课程课件页。
    expect(router.push).toHaveBeenCalledWith('/courses/26/slides')
    expect(router.push).not.toHaveBeenCalledWith('/generation/42/immersive')
  })

  it('keeps the immersive entry dark while no early publish course exists', async () => {
    controller.task.value = {
      task_id: 42,
      status: 'running',
      current_stage: 'planning',
      progress: 30,
      early_publish_course_id: null,
    }

    const wrapper = shallowMount(GenerationCollaboration, {
      global: { stubs: { AgentCollaborationPanel: true } },
    })
    await wrapper.vm.$nextTick()

    expect(wrapper.find('[data-testid="collaboration-immersive-bar"]').exists()).toBe(false)
    expect(wrapper.findComponent({ name: 'AgentCollaborationPanel' }).exists()).toBe(true)
  })

  it('notifies once per course when early publish flips on and the notification enters learning', async () => {
    // controller.task 是普通容器：用 reactive 任务对象模拟轮询带来的字段更新。
    const runningTask = reactive<GenerationTaskSnapshot>({
      task_id: 42,
      status: 'running',
      current_stage: 'assessment',
      progress: 70,
      early_publish_course_id: null as number | null,
    })
    controller.task.value = runningTask

    const wrapper = shallowMount(GenerationCollaboration, {
      global: { stubs: { AgentCollaborationPanel: true } },
    })
    await wrapper.vm.$nextTick()
    expect(notify).not.toHaveBeenCalled()

    // Early Publish 就绪 → 弹一次通知。
    runningTask.early_publish_course_id = 26
    await wrapper.vm.$nextTick()
    expect(notify).toHaveBeenCalledTimes(1)

    // 模拟下一轮轮询：进度推进但仍是同一课程 → 不重复提醒。
    runningTask.progress = 85
    runningTask.current_stage = 'review'
    await wrapper.vm.$nextTick()
    expect(notify).toHaveBeenCalledTimes(1)

    // 点击通知 → 与入口按钮一致，进入完整课程课件页。
    const options = notify.mock.calls[0]?.[0] as { onClick?: () => void }
    options.onClick?.()
    expect(router.push).toHaveBeenCalledWith('/courses/26/slides')
  })

  it('does not notify for completed tasks without an early publish course', async () => {
    controller.task.value = {
      task_id: 42,
      status: 'completed',
      current_stage: 'completed',
      progress: 100,
    }
    controller.result.value = { task_id: 42, status: 'completed', course_id: 28, course_title: 't' }

    const wrapper = shallowMount(GenerationCollaboration, {
      global: { stubs: { AgentCollaborationPanel: true } },
    })
    await wrapper.vm.$nextTick()

    expect(notify).not.toHaveBeenCalled()
  })

  it('offers the full course slides handoff once the task completes', async () => {
    controller.task.value = {
      task_id: 42,
      status: 'completed',
      current_stage: 'completed',
      progress: 100,
    }
    controller.result.value = { task_id: 42, status: 'completed', course_id: 28, course_title: 't' }

    const wrapper = shallowMount(GenerationCollaboration, {
      global: { stubs: { AgentCollaborationPanel: true } },
    })
    await wrapper.vm.$nextTick()

    // 完成态：入口条与协作面板并存。
    expect(wrapper.findComponent({ name: 'AgentCollaborationPanel' }).exists()).toBe(true)
    await wrapper
      .get('[data-testid="collaboration-open-course-slides"]')
      .trigger('click')
    expect(router.push).toHaveBeenCalledWith('/courses/28/slides')
  })
})
