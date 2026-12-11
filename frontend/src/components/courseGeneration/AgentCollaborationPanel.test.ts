import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import AgentCollaborationPanel from './AgentCollaborationPanel.vue'
import type {
  GenerationAgentSnapshot,
  GenerationTaskSnapshot,
} from './generation-panel-types'

function task(overrides: Partial<GenerationTaskSnapshot> = {}): GenerationTaskSnapshot {
  return {
    task_id: 42,
    status: 'running',
    current_stage: 'retrieval',
    progress: 45,
    ...overrides,
  }
}

function agent(
  stageCode: GenerationAgentSnapshot['stage_code'],
  status: GenerationAgentSnapshot['status'],
  overrides: Partial<GenerationAgentSnapshot> = {},
): GenerationAgentSnapshot {
  return {
    stage_code: stageCode,
    status,
    agent_key: String(stageCode),
    agent_name: String(stageCode),
    display_name: String(stageCode),
    summary: '内部原始摘要不应直接展示',
    ...overrides,
  }
}

const standardAgents: GenerationAgentSnapshot[] = [
  agent('target_recognition', 'success'),
  agent('profile_diagnosis', 'success'),
  agent('retrieval', 'running'),
  agent('planning', 'waiting'),
  agent('content_generation', 'fallback'),
  agent('assessment', 'skipped'),
  agent('review', 'failed'),
  agent('decision', 'cancelled'),
]

describe('AgentCollaborationPanel', () => {
  it('renders real task progress, eight standard stages and every user-facing status', () => {
    const wrapper = mount(AgentCollaborationPanel, {
      props: {
        task: task(),
        agentProgress: standardAgents,
        result: null,
        userAction: null,
        goal: '帮助你掌握 RAG 基础知识，并能在业务场景中应用',
      },
    })

    expect(wrapper.get('[data-testid="collaboration-progress"]').text()).toContain('45%')
    expect(wrapper.find('[data-testid="collaboration-layout"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="collaboration-rail-progress"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="collaboration-activity-stream"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="collaboration-insight-rail"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid="collaboration-stage"]')).toHaveLength(8)
    expect(wrapper.get('[data-testid="collaboration-agent-count"]').text()).toContain('8')
    expect(wrapper.text()).toContain('已完成')
    expect(wrapper.text()).toContain('进行中')
    expect(wrapper.text()).toContain('待开始')
    expect(wrapper.text()).toContain('稳定完成')
    expect(wrapper.text()).toContain('无需执行')
    expect(wrapper.text()).toContain('需处理')
    expect(wrapper.text()).toContain('已取消')
    expect(wrapper.find('[data-testid="decision-toggle"]').exists()).toBe(false)
  })

  it('adds correction only when returned and appends unknown stages without dropping them', () => {
    const withoutCorrection = mount(AgentCollaborationPanel, {
      props: {
        task: task(),
        agentProgress: standardAgents,
        result: null,
        userAction: null,
        goal: '',
      },
    })
    expect(withoutCorrection.text()).not.toContain('必要修正')

    const withExtraStages = mount(AgentCollaborationPanel, {
      props: {
        task: task({
          current_stage: 'custom_review' as GenerationTaskSnapshot['current_stage'],
        }),
        agentProgress: [
          ...standardAgents,
          agent('correction', 'waiting'),
          agent(
            'custom_review' as GenerationAgentSnapshot['stage_code'],
            'running',
            { display_name: '专家复核' },
          ),
        ],
        result: null,
        userAction: null,
        goal: '',
      },
    })
    expect(withExtraStages.text()).toContain('必要修正')
    expect(withExtraStages.text()).toContain('专家复核')
    expect(withExtraStages.findAll('[data-testid="collaboration-stage"]')).toHaveLength(10)
  })

  it('keeps agent details open while decision conclusions remain folded until requested', async () => {
    const decision = agent('decision', 'success', {
      display_name: '学习决策',
      scores: [{
        agent_key: 'review',
        agent_name: '质量审核',
        dimensions: { coverage: 92 },
        overall_score: 91,
        rationale: '覆盖充分',
      }],
      disputes: [{
        topic: '课程难度',
        severity: 'low',
        participants: ['课程规划', '质量审核'],
        opinions: { 课程规划: '保持进阶', 质量审核: '增加引导' },
        decision: '增加前置引导后保留进阶内容',
        evidence: ['private-log-entry'],
      }],
      votes: [{
        agent_key: 'review',
        agent_name: '质量审核',
        vote: 'approve',
        vote_label: '同意',
        reason: '可进入学习',
        confidence: 0.92,
      }],
      arbitration: {
        final_action: 'approve',
        action_label: '建议发布',
        reason: '质量已达到学习要求',
        rule_basis: ['internal-rule'],
        evidence: ['internal-evidence'],
        quality_status: 'passed',
        can_start_learning: true,
      },
    })
    const wrapper = mount(AgentCollaborationPanel, {
      props: {
        task: task({ current_stage: 'decision', progress: 92 }),
        agentProgress: [...standardAgents.slice(0, 7), decision],
        result: null,
        userAction: null,
        goal: '',
      },
    })

    expect(wrapper.get('[data-testid="agent-details"]').isVisible()).toBe(true)
    expect(wrapper.find('[data-testid="decision-details"]').exists()).toBe(false)
    await wrapper.get('[data-testid="decision-toggle"]').trigger('click')

    const details = wrapper.get('[data-testid="decision-details"]')
    expect(details.text()).toContain('质量审核')
    expect(details.text()).toContain('91')
    expect(details.text()).toContain('增加前置引导后保留进阶内容')
    expect(details.text()).toContain('同意')
    expect(details.text()).toContain('建议发布')
    expect(details.text()).not.toContain('private-log-entry')
    expect(details.text()).not.toContain('internal-rule')
    expect(details.text()).not.toContain('internal-evidence')
  })

  it('never exposes engineering fields or raw fallback reasons', () => {
    const wrapper = mount(AgentCollaborationPanel, {
      props: {
        task: task(),
        agentProgress: [agent('retrieval', 'fallback', {
          model_provider: 'secret-provider',
          model_name: 'secret-model',
          fallback_reason: 'raw fallback reason',
          error_message: 'private stack trace',
          output_summary: 'schema prompt reasoning retry repair',
          retry_count: 3,
          repair_count: 2,
        })],
        result: null,
        userAction: null,
        goal: '',
      },
    })

    const text = wrapper.text().toLowerCase()
    for (const forbidden of [
      'secret-provider',
      'secret-model',
      'raw fallback reason',
      'private stack trace',
      'schema',
      'prompt',
      'reasoning',
      'retry',
      'repair',
    ]) {
      expect(text).not.toContain(forbidden)
    }
  })

  it('uses a truthful generic goal, handles no agents and opens a completed course', async () => {
    const wrapper = mount(AgentCollaborationPanel, {
      props: {
        task: task({ status: 'completed', current_stage: 'completed', progress: 100 }),
        agentProgress: [],
        result: {
          task_id: 42,
          status: 'completed',
          course_id: 91,
          course_title: '真实课程',
        },
        userAction: null,
        goal: '',
      },
    })

    expect(wrapper.text()).toContain('正在根据你的学习目标生成个性化课程')
    expect(wrapper.get('[data-testid="collaboration-agent-count"]').text()).toContain('0')
    await wrapper.get('[data-testid="open-generated-course"]').trigger('click')
    expect(wrapper.emitted('open-result')).toEqual([[91]])
  })

  it.each([
    ['failed', 'failed', '课程生成需要处理'],
    ['cancelled', 'cancelled', '课程生成已取消'],
  ] as const)('renders the %s terminal state with the existing user guidance', async (
    status,
    currentStage,
    heading,
  ) => {
    const wrapper = mount(AgentCollaborationPanel, {
      props: {
        task: task({ status, current_stage: currentStage, progress: 62 }),
        agentProgress: [],
        result: null,
        userAction: {
          code: status === 'failed' ? 'retry_polling' : 'generation_cancelled',
          message: status === 'failed' ? '读取进度失败，请重新读取。' : '任务已取消。',
          retryable: status === 'failed',
        },
        goal: '',
      },
    })

    expect(wrapper.get('h1').text()).toBe(heading)
    expect(wrapper.text()).toContain(status === 'failed' ? '读取进度失败，请重新读取。' : '任务已取消。')
    if (status === 'failed') {
      await wrapper.get('.agent-collaboration-notice button').trigger('click')
      expect(wrapper.emitted('retry')).toHaveLength(1)
    }
  })
})
