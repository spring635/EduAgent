import { shallowMount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import GenerationRunningPanel from './GenerationRunningPanel.vue'

const routeQuery: Record<string, string> = {}

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: routeQuery }),
}))

function baseProps() {
  return {
    task: {
      task_id: 42,
      status: 'running' as const,
      current_stage: 'profile_diagnosis' as const,
      progress: 35,
    },
    agentProgress: [
      {
        stage_code: 'target_recognition' as const,
        status: 'success' as const,
        summary: '已完成学习目标解析。',
        input_summary: '掌握可评估的 RAG 开发流程',
      },
      {
        stage_code: 'profile_diagnosis' as const,
        status: 'running' as const,
        summary: '正在根据学习基础规划课程。',
        input_summary: '',
      },
    ],
    result: null,
    cancelling: false,
    userAction: null,
    goal: '掌握可评估的 RAG 开发流程',
  }
}

describe('GenerationRunningPanel', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
    Object.keys(routeQuery).forEach((key) => delete routeQuery[key])
  })

  it('maps the real backend stage to completed, current and pending timeline states', () => {
    const wrapper = shallowMount(GenerationRunningPanel, { props: baseProps() })

    expect(wrapper.findAll('[data-testid="generation-stage"]')[0].attributes('data-state')).toBe('completed')
    expect(wrapper.findAll('[data-testid="generation-stage"]')[1].attributes('data-state')).toBe('current')
    expect(wrapper.findAll('[data-testid="generation-stage"]')[2].attributes('data-state')).toBe('pending')
    expect(wrapper.findAll('[data-testid="generation-stage"]')[3].attributes('data-state')).toBe('pending')
  })

  it('shows the polled task progress as the source of truth', () => {
    const wrapper = shallowMount(GenerationRunningPanel, { props: baseProps() })

    // 组件以轮询返回的 task.progress / current_stage 为唯一真值来源。
    expect(wrapper.get('[data-testid="generation-progress-value"]').text()).toBe('35%')
    expect(wrapper.get('[data-testid="generation-progress-bar"]').attributes('aria-valuenow')).toBe('35')
  })

  it('uses skeleton rows when no real outline has been returned', () => {
    const wrapper = shallowMount(GenerationRunningPanel, { props: baseProps() })

    expect(wrapper.findAll('[data-testid="outline-row"]')).toHaveLength(0)
    expect(wrapper.findAll('[data-testid="outline-skeleton"]')).toHaveLength(7)
    expect(wrapper.text()).not.toContain('第1章 RAG是什么')
  })

  it('uses deterministic outline rows only inside the explicit visual fixture', () => {
    vi.stubEnv('VITE_VISUAL_FIXTURES', 'true')
    routeQuery.__visual = 'generation-running'
    const wrapper = shallowMount(GenerationRunningPanel, { props: baseProps() })

    expect(wrapper.findAll('[data-testid="outline-row"]')).toHaveLength(3)
    expect(wrapper.findAll('[data-testid="outline-skeleton"]')).toHaveLength(4)
    expect(wrapper.text()).toContain('第1章 RAG是什么')
  })

  it('opens the independent collaboration page and keeps cancellation available', async () => {
    const wrapper = shallowMount(GenerationRunningPanel, { props: baseProps() })

    await wrapper.get('[data-testid="open-collaboration"]').trigger('click')
    expect(wrapper.emitted('open-collaboration')).toHaveLength(1)

    await wrapper.get('[data-testid="cancel-generation"]').trigger('click')
    expect(wrapper.emitted('cancel')).toHaveLength(1)
  })

  it('opens the real generated course after task completion', async () => {
    const wrapper = shallowMount(GenerationRunningPanel, {
      props: {
        ...baseProps(),
        task: {
          task_id: 42,
          status: 'completed',
          current_stage: 'completed',
          progress: 100,
        },
        result: {
          task_id: 42,
          status: 'completed',
          course_id: 91,
          course_title: 'RAG 课程',
        },
      },
    })

    await wrapper.get('[data-testid="open-generated-course"]').trigger('click')
    expect(wrapper.emitted('open-result')).toEqual([[91]])
  })
})
