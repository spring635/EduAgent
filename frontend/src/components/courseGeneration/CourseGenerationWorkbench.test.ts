import { shallowMount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import CourseGenerationWorkbench from './CourseGenerationWorkbench.vue'

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
}))

describe('CourseGenerationWorkbench', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('offers the generated course as a real completion action', async () => {
    const wrapper = shallowMount(CourseGenerationWorkbench, {
      props: {
        task: {
          task_id: 42,
          status: 'completed',
          current_stage: 'completed',
          progress: 100,
        },
        agentProgress: [],
        result: {
          task_id: 42,
          status: 'completed',
          course_id: 91,
          course_title: 'RAG 课程',
        },
        submitting: false,
        polling: false,
        cancelling: false,
        resuming: false,
        offline: false,
        runtimeEvents: [],
        userAction: null,
        clarificationQuestions: [],
      },
    })

    wrapper.getComponent({ name: 'GenerationRunningPanel' }).vm.$emit('open-result', 91)
    await wrapper.vm.$nextTick()

    expect(wrapper.emitted('open-result')).toEqual([[91]])
  })

  it('uses the focused initial page and does not expose recent tasks before submission', () => {
    const wrapper = shallowMount(CourseGenerationWorkbench, {
      props: {
        task: null,
        agentProgress: [],
        result: null,
        submitting: false,
        polling: false,
        cancelling: false,
        resuming: false,
        offline: false,
        runtimeEvents: [],
        userAction: null,
        clarificationQuestions: [],
      },
    })
    expect(wrapper.findComponent({ name: 'GenerationInitialPanel' }).exists()).toBe(true)
    expect(wrapper.findComponent({ name: 'RecentRecordsPanel' }).exists()).toBe(false)
  })

  it('switches the initial route to the dedicated clarification state', async () => {
    const wrapper = shallowMount(CourseGenerationWorkbench, {
      props: {
        task: null,
        agentProgress: [],
        result: null,
        submitting: false,
        polling: false,
        cancelling: false,
        userAction: { code: 'provide_clarification', message: '请补充信息。' },
        clarificationQuestions: ['你希望课程重点偏向哪个方向？'],
      },
    })

    expect(wrapper.findComponent({ name: 'GenerationClarificationPanel' }).exists()).toBe(true)
    expect(wrapper.findComponent({ name: 'GenerationInitialPanel' }).exists()).toBe(false)

    wrapper.getComponent({ name: 'GenerationClarificationPanel' }).vm.$emit('back')
    await wrapper.vm.$nextTick()
    expect(wrapper.emitted('dismiss-clarification')).toEqual([[]])
  })

  it('shows the dedicated knowledge-insufficient outcome whenever the typed flag blocks learning', async () => {
    const wrapper = shallowMount(CourseGenerationWorkbench, {
      props: {
        task: {
          task_id: 42,
          status: 'running',
          current_stage: 'retrieval',
          progress: 35,
          learning_goal: '掌握 RAG 工程开发',
          knowledge_gap: {
            blocks_learning: true,
            searched_topics: ['RAG'],
            supported_topics: [],
            missing_topics: ['工程实践'],
            retrieved_evidence_count: 0,
          },
        },
        agentProgress: [],
        result: null,
        submitting: false,
        polling: false,
        cancelling: false,
        userAction: { code: 'knowledge_insufficient', message: '知识依据不足。' },
        clarificationQuestions: [],
      },
    })

    expect(wrapper.findComponent({ name: 'GenerationKnowledgeInsufficientPanel' }).exists()).toBe(true)
    expect(wrapper.findComponent({ name: 'GenerationRunningPanel' }).exists()).toBe(false)

    wrapper.getComponent({ name: 'GenerationKnowledgeInsufficientPanel' }).vm.$emit('adjust-goal', '掌握 RAG 工程开发')
    await wrapper.vm.$nextTick()
    expect(wrapper.emitted('adjust-goal')).toEqual([['掌握 RAG 工程开发']])
  })

  it('shows the dedicated failure outcome and forwards only explicit recovery actions', async () => {
    const wrapper = shallowMount(CourseGenerationWorkbench, {
      props: {
        task: {
          task_id: 42,
          status: 'failed',
          current_stage: 'failed',
          progress: 62,
          learning_goal: '掌握 RAG 工程开发',
        },
        agentProgress: [],
        result: null,
        submitting: false,
        polling: false,
        cancelling: false,
        userAction: {
          code: 'generation_failed',
          message: '生成过程出现异常，请重新尝试。',
          retryable: true,
        },
        clarificationQuestions: [],
      },
    })

    expect(wrapper.findComponent({ name: 'GenerationFailurePanel' }).exists()).toBe(true)
    expect(wrapper.findComponent({ name: 'GenerationRunningPanel' }).exists()).toBe(false)

    const panel = wrapper.getComponent({ name: 'GenerationFailurePanel' })
    panel.vm.$emit('regenerate', '掌握 RAG 工程开发')
    panel.vm.$emit('adjust-goal', '掌握 RAG 工程开发')
    panel.vm.$emit('back-to-generation')
    await wrapper.vm.$nextTick()

    expect(wrapper.emitted('regenerate')).toEqual([['掌握 RAG 工程开发']])
    expect(wrapper.emitted('adjust-goal')).toEqual([['掌握 RAG 工程开发']])
    expect(wrapper.emitted('back-to-generation')).toEqual([[]])
  })

  it('allows retry clarification to replace the failed outcome without losing the failed task', () => {
    const wrapper = shallowMount(CourseGenerationWorkbench, {
      props: {
        task: {
          task_id: 42,
          status: 'failed',
          current_stage: 'failed',
          progress: 62,
          learning_goal: '掌握 RAG 工程开发',
        },
        agentProgress: [],
        result: null,
        submitting: false,
        polling: false,
        cancelling: false,
        userAction: { code: 'provide_clarification', message: '请补充信息。' },
        clarificationQuestions: ['你更关注哪类项目？'],
      },
    })

    expect(wrapper.findComponent({ name: 'GenerationClarificationPanel' }).exists()).toBe(true)
    expect(wrapper.findComponent({ name: 'GenerationFailurePanel' }).exists()).toBe(false)
  })

  it('shows the completed-with-gaps outcome for a completed task that delivered but kept a gap', async () => {
    const wrapper = shallowMount(CourseGenerationWorkbench, {
      props: {
        task: {
          task_id: 42,
          status: 'completed',
          current_stage: 'completed',
          progress: 100,
          learning_goal: '掌握 RAG 工程开发',
          knowledge_gap: {
            blocks_learning: false,
            searched_topics: ['RAG', 'Embedding'],
            supported_topics: ['RAG'],
            missing_topics: ['工程实践', '评测'],
            retrieved_evidence_count: 12,
          },
        },
        agentProgress: [],
        result: {
          task_id: 42,
          status: 'completed',
          course_id: 91,
          course_title: 'RAG 课程',
          course: {
            title: 'RAG 课程',
            description: '',
            targetAudience: '',
            learningGoals: [],
            chapters: Array.from({ length: 6 }, (_, index) => ({
              title: `第 ${index + 1} 章`,
              sections: [],
            })),
            resources: [],
            tasks: [],
          },
        },
        submitting: false,
        polling: false,
        cancelling: false,
        userAction: null,
        clarificationQuestions: [],
      },
    })

    expect(wrapper.find('[data-testid="completed-with-gaps-panel"]').exists()).toBe(true)
    expect(wrapper.findComponent({ name: 'GenerationRunningPanel' }).exists()).toBe(false)
    expect(wrapper.find('[data-testid="completed-with-gaps-panel"]').text()).toContain('待补充主题')
    expect(wrapper.find('[data-testid="completed-with-gaps-panel"]').text()).toContain('工程实践')
    expect(wrapper.find('[data-testid="completed-with-gaps-panel"]').text()).toContain('12')
    expect(wrapper.find('[data-testid="completed-with-gaps-panel"]').text()).toContain('6 页内容已通过审核并交付')

    wrapper.find('[data-testid="open-gaps-course"]').trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.emitted('open-result')).toEqual([[91]])
  })

  it('does not treat an unresolved (non-completed) task as completed-with-gaps', () => {
    const wrapper = shallowMount(CourseGenerationWorkbench, {
      props: {
        task: {
          task_id: 42,
          status: 'running',
          current_stage: 'content_generation',
          progress: 55,
          learning_goal: '掌握 RAG 工程开发',
          knowledge_gap: {
            blocks_learning: false,
            searched_topics: ['RAG'],
            supported_topics: ['RAG'],
            missing_topics: ['工程实践'],
            retrieved_evidence_count: 4,
          },
        },
        agentProgress: [],
        result: null,
        submitting: false,
        polling: false,
        cancelling: false,
        userAction: null,
        clarificationQuestions: [],
      },
    })

    expect(wrapper.find('[data-testid="completed-with-gaps-panel"]').exists()).toBe(false)
    expect(wrapper.findComponent({ name: 'GenerationRunningPanel' }).exists()).toBe(true)
  })

  it('uses runtime capabilities for cancellation and forwards manual resume', async () => {
    const runtimeEvents = [{
      event_id: 5,
      event_type: 'lease_transferred',
      stage_code: 'planning',
      reason_code: null,
      created_at: '2026-07-30T12:00:00Z',
      metadata: {},
    }]
    const wrapper = shallowMount(CourseGenerationWorkbench, {
      props: {
        task: {
          task_id: 42,
          status: 'running',
          current_stage: 'planning',
          progress: 35,
          runtime: {
            contract_version: 'generation.runtime.v1',
            lifecycle: 'recovering',
            checkpoint: null,
            attempt_count: 2,
            recovery_count: 1,
            heartbeat_at: null,
            deadline_at: null,
            budget: {
              provider_requests: { used: 2, limit: 12 },
              model_repairs: { used: 0, limit: 3 },
            },
            can_cancel: false,
            can_resume: true,
          },
        },
        agentProgress: [],
        result: null,
        submitting: false,
        polling: false,
        cancelling: false,
        resuming: false,
        offline: false,
        runtimeEvents,
        userAction: null,
        clarificationQuestions: [],
      },
    })

    expect(wrapper.find('.generation-actions').exists()).toBe(false)
    const runtimePanel = wrapper.getComponent({ name: 'GenerationRuntimePanel' })
    expect(runtimePanel.props('events')).toEqual(runtimeEvents)
    runtimePanel.vm.$emit('resume')
    await wrapper.vm.$nextTick()
    expect(wrapper.emitted('resume')).toHaveLength(1)
  })
})
