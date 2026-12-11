import { shallowMount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import CollaborationTracePanel from './CollaborationTracePanel.vue'
import type { MultiAgentTaskSnapshot } from '@/api/multiAgent'

function snapshot(overrides: Partial<MultiAgentTaskSnapshot> = {}): MultiAgentTaskSnapshot {
  return {
    task_id: 1,
    contract_version: 'multi-agent.dispute.v1',
    state: 'FINALIZED',
    current_round: 1,
    max_rounds: 3,
    budget_used: 18,
    budget_limit: 54,
    data_scope: 'demo',
    execution_mode: 'offline_rule',
    provider_role: 'none',
    finalized_at: '2026-08-04T09:00:00Z',
    trace: {
      proposals: [{
        proposal_id: 'prop-r1-planning',
        round: 1,
        role: 'planning',
        claim_summary: '课程结构完整',
        evidence_refs: ['chunk-001'],
        knowledge_insufficient: false,
        execution_mode: 'offline_rule',
        provider_role: 'none',
      }],
      critiques: [{
        critique_id: 'crit-r1-review',
        round: 1,
        target_proposal_id: 'prop-r1-planning',
        critic_role: 'review',
        stance: 'partial',
        execution_mode: 'offline_rule',
      }],
      votes: [{
        vote_id: 'vote-r1-review',
        round: 1,
        voter_role: 'review',
        position: 'warning',
        confidence: 0.8,
      }],
      disputes: [],
      revisions: [],
      arbitration: null,
    },
    ...overrides,
  }
}

function mountPanel(snap: MultiAgentTaskSnapshot | null) {
  return shallowMount(CollaborationTracePanel, { props: { snapshot: snap } })
}

describe('CollaborationTracePanel', () => {
  it('renders empty state without a snapshot', () => {
    const wrapper = mountPanel(null)
    expect(wrapper.get('[data-testid="ma-empty"]').text()).toContain('尚无协作 trace')
  })

  it('labels execution mode as rule simulation, not real provider', () => {
    const wrapper = mountPanel(snapshot())
    expect(wrapper.get('[data-testid="ma-execution-mode"]').text()).toContain('规则模拟')
    expect(wrapper.text()).not.toContain('真实多智能体独立辩论')
  })

  it('shows demo-scope notice without claiming formal results', () => {
    const wrapper = mountPanel(snapshot())
    expect(wrapper.get('[data-testid="ma-scope-notice"]').text()).toContain('demo 作用域演示')
  })

  it('renders proposals, critiques and votes', () => {
    const wrapper = mountPanel(snapshot())
    expect(wrapper.get('[data-testid="ma-proposals"]').text()).toContain('课程规划')
    expect(wrapper.get('[data-testid="ma-critiques"]').text()).toContain('部分异议')
    expect(wrapper.get('[data-testid="ma-votes"]').text()).toContain('带风险通过')
  })

  it('renders unresolved terminal state with fail-closed notice', () => {
    const wrapper = mountPanel(snapshot({ state: 'UNRESOLVED' }))
    expect(wrapper.get('[data-testid="ma-unresolved"]').text()).toContain('未形成正式结论')
  })

  it('renders user intervention revision lineage', () => {
    const wrapper = mountPanel(snapshot({
      trace: {
        proposals: [],
        critiques: [],
        votes: [],
        disputes: [],
        arbitration: null,
        revisions: [{
          revision_id: 'rev-001',
          round: 1,
          kind: 'regenerate',
          changed_target: 'course-001',
          user_intervention: true,
        }],
      },
    }))
    expect(wrapper.get('[data-testid="ma-revisions"]').text()).toContain('用户干预')
    expect(wrapper.get('[data-testid="ma-revisions"]').text()).toContain('重生成')
  })
})
