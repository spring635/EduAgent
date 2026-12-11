import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useCourseGenerationStore } from './courseGeneration'
import type { GenerationAgentProgress } from '@/api/generation'
import { generationSourceFixture } from '@/test/generation-source-fixture'

function agentProgress(
  overrides: Partial<GenerationAgentProgress>
    & Pick<GenerationAgentProgress, 'stage_code' | 'agent_key' | 'agent_name' | 'status' | 'summary'>,
): GenerationAgentProgress {
  return {
    contract_version: '1.0',
    display_name: overrides.agent_name,
    source: 'unknown',
    fallback_used: false,
    fallback_reason: '',
    started_at: '',
    ended_at: '',
    duration_ms: 0,
    input_summary: '',
    output_summary: '',
    error_message: '',
    model_provider: '',
    model_name: '',
    execution_mode: 'live',
    attempt_count: 0,
    retry_count: 0,
    repair_count: 0,
    partial_output: false,
    partial_recovered: false,
    output_complete: false,
    origin_task_id: null,
    origin_source: null,
    origin_content_sha256: null,
    profile_summary: null,
    profile_weak_points: [],
    profile_evidence_sources: [],
    scores: [],
    disputes: [],
    votes: [],
    arbitration: null,
    collaboration_summary: '',
    decision_status: 'not_applicable',
    evidence_status: 'complete',
    missing_fields: [],
    // 11A: 合同必填的真值标签字段（空值默认）
    decision_execution_mode: '',
    decision_provider_role: '',
    decision_data_scope: '',
    collaboration_mode: '',
    formal_gate_refs: [],
    truth_label: '',
    ...overrides,
  }
}

describe('courseGeneration backend synchronization', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('returns to a blank workbench when the route controller clears its task', () => {
    const store = useCourseGenerationStore()
    store.syncBackendState(
      {
        task_id: 17,
        status: 'running',
        current_stage: 'planning',
        progress: 35,
        updated_at: '2026-07-14T00:00:00Z',
      },
      [
        agentProgress({
          stage_code: 'planning',
          agent_key: 'planning',
          agent_name: 'CoursePlanningAgent',
          display_name: '课程规划',
          status: 'running',
          summary: 'task A planning',
        }),
      ],
    )
    expect(store.currentCourseId).toBe('task-17')
    expect(store.currentCourse?.agentLogs).toHaveLength(1)
    expect(store.currentCourse?.agentLogs[0]?.agentName).toBe('课程规划')

    store.syncBackendState(null)

    expect(store.currentCourseId).toBe('new-task')
    expect(store.currentCourse?.id).toBe('new-task')
    expect(store.currentCourse?.agentLogs).toEqual([])
    expect(store.currentCourse?.outline).toEqual([])
    expect(store.currentCourse?.resources).toEqual([])
  })

  it('uses canonical stage codes when technical agent keys are aliases', () => {
    const store = useCourseGenerationStore()
    store.syncBackendState(
      {
        task_id: 18,
        status: 'running',
        current_stage: 'planning',
        progress: 45,
        updated_at: '2026-07-14T00:00:00Z',
      },
      [
        agentProgress({
          stage_code: 'content_generation',
          agent_key: 'course_generation',
          agent_name: 'CourseGenerationAgent',
          status: 'running',
          summary: 'generating course content',
        }),
        agentProgress({
          stage_code: 'assessment',
          agent_key: 'practice_test',
          agent_name: 'PracticeTestAgent',
          status: 'failed',
          summary: 'assessment failed',
          error_message: 'assessment_failed',
        }),
        agentProgress({
          stage_code: 'correction',
          agent_key: 'quality_correction',
          agent_name: 'QualityCorrectionAgent',
          status: 'success',
          summary: 'correction complete',
        }),
      ],
    )

    const course = store.currentCourse
    expect(course?.steps.find((step) => step.id === 'content_generation')?.status).toBe('active')
    expect(course?.steps.find((step) => step.id === 'assessment')?.status).toBe('failed')
    expect(course?.steps.find((step) => step.id === 'correction')?.status).toBe('completed')
    expect(course?.agentLogs.map((log) => log.id)).toEqual([
      'content_generation-pending',
      'assessment-pending',
      'correction-pending',
    ])
    expect(course?.agentLogs.at(-1)?.avatarType).toBe('quality')
  })

  it('keeps a cancelled Agent stage terminal in the activity log', () => {
    const store = useCourseGenerationStore()
    store.syncBackendState(
      {
        task_id: 181,
        status: 'cancelled',
        current_stage: 'planning',
        progress: 45,
        updated_at: '2026-07-14T00:00:00Z',
      },
      [
        agentProgress({
          stage_code: 'planning',
          agent_key: 'planning',
          agent_name: 'CoursePlanningAgent',
          status: 'cancelled',
          summary: 'generation cancelled',
        }),
      ],
    )

    expect(store.currentCourse?.agentLogs[0]?.status).toBe('cancelled')
  })

  it('shows reused execution and origin without presenting a fresh provider call', () => {
    const store = useCourseGenerationStore()
    store.syncBackendState(
      {
        task_id: 19,
        status: 'running',
        current_stage: 'content_generation',
        progress: 55,
        updated_at: '2026-07-14T00:00:00Z',
      },
      [
        agentProgress({
          stage_code: 'planning',
          agent_key: 'planning',
          agent_name: 'CoursePlanningAgent',
          display_name: '课程规划',
          status: 'success',
          summary: '课程规划完成',
          source: 'llm',
          execution_mode: 'reused',
          output_complete: true,
          origin_task_id: 12,
          origin_source: 'real_llm',
          origin_content_sha256: 'a'.repeat(64),
        }),
      ],
    )

    const logText = store.currentCourse?.agentLogs[0]?.text ?? ''
    expect(logText).toContain('执行方式：复用')
    expect(logText).toContain('来源任务 12')
    expect(logText).not.toContain('来源：未提供 / 未提供')
  })

  it('completes only stages proven by the result source breakdown', () => {
    const store = useCourseGenerationStore()

    store.syncBackendResult({
      task_id: 20,
      status: 'completed',
      course_id: 91,
      course_title: 'RAG 课程',
      generation_source: generationSourceFixture({
        source_breakdown: {
          planning: {
            stage_code: 'planning',
            agent_name: 'CoursePlanningAgent',
            display_name: '课程规划',
            source: 'llm',
            execution_mode: 'live',
            provider: 'approved-provider',
            model: 'approved-model',
            attempt_count: 1,
            final_attempt_count: 1,
            retry_count: 0,
            repair_count: 0,
            fallback_used: false,
            fallback_reason: null,
            partial_output: false,
            partial_recovered: false,
            output_complete: true,
            contributes_to_result: true,
            synthetic_trace: false,
            seed_family: null,
            seed_key: null,
            seed_version: null,
            origin_task_id: null,
            origin_source: null,
            origin_content_sha256: null,
            error_code: null,
          },
        },
      }),
    })

    expect(store.currentCourse?.steps.find((step) => step.id === 'planning')?.status).toBe('completed')
    expect(store.currentCourse?.steps.find((step) => step.id === 'correction')?.status).toBe('pending')
  })
})
