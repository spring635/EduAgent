import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import GenerationRuntimePanel from './GenerationRuntimePanel.vue'
import type { GenerationRuntimeSummary } from '@/api/generation'

function runtime(
  overrides: Partial<GenerationRuntimeSummary> = {},
): GenerationRuntimeSummary {
  return {
    contract_version: 'generation.runtime.v1',
    lifecycle: 'recovering',
    checkpoint: {
      stage_code: 'planning',
      sequence: 4,
      content_hash: 'a'.repeat(64),
      created_at: '2026-07-30T12:00:00Z',
    },
    attempt_count: 2,
    recovery_count: 1,
    heartbeat_at: '2026-07-30T12:00:15Z',
    deadline_at: '2020-07-30T12:10:00Z',
    budget: {
      provider_requests: { used: 5, limit: 12 },
      model_repairs: { used: 1, limit: 3 },
    },
    can_cancel: true,
    can_resume: true,
    ...overrides,
  }
}

describe('GenerationRuntimePanel', () => {
  it('shows recovery, checkpoint, timeout and budgets without rendering event metadata', async () => {
    const wrapper = mount(GenerationRuntimePanel, {
      props: {
        runtime: runtime(),
        offline: false,
        resuming: false,
        events: [{
          event_id: 7,
          event_type: 'lease_transferred',
          stage_code: 'planning',
          reason_code: null,
          created_at: '2026-07-30T12:00:15Z',
          metadata: {
            owner: 'sensitive-owner-canary',
            lease_token: 'sensitive-token-canary',
          },
        }],
      },
    })

    expect(wrapper.get('[data-testid="runtime-lifecycle"]').text()).toBe('正在恢复执行')
    expect(wrapper.get('[data-testid="runtime-checkpoint"]').text()).toContain('planning · #4')
    expect(wrapper.get('[data-testid="runtime-provider-budget"]').text()).toContain('5 / 12')
    expect(wrapper.get('[data-testid="runtime-repair-budget"]').text()).toContain('1 / 3')
    expect(wrapper.get('[data-testid="runtime-deadline"]').text()).toContain('已到期')
    expect(wrapper.text()).not.toContain('a'.repeat(64))
    expect(wrapper.text()).not.toContain('sensitive-owner-canary')
    expect(wrapper.text()).not.toContain('sensitive-token-canary')

    await wrapper.get('[data-testid="resume-generation-task"]').trigger('click')
    expect(wrapper.emitted('resume')).toHaveLength(1)
  })

  it('distinguishes queued work from an offline client pause', async () => {
    const wrapper = mount(GenerationRuntimePanel, {
      props: {
        runtime: runtime({ lifecycle: 'queued', can_resume: false }),
        offline: false,
        resuming: false,
        events: [],
      },
    })

    expect(wrapper.get('[data-testid="runtime-lifecycle"]').text()).toBe('已排队')
    expect(wrapper.find('[data-testid="resume-generation-task"]').exists()).toBe(false)

    await wrapper.setProps({ offline: true })
    expect(wrapper.get('[data-testid="runtime-lifecycle"]').text()).toBe('离线暂停刷新')
    expect(wrapper.text()).toContain('服务端任务不会因页面断线而丢失')
  })
})
