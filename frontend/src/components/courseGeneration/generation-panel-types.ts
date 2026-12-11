import type {
  GenerationAgentProgress,
  GenerationTask,
  GenerationTaskResult,
} from '@/api/generation'

export type GenerationTaskSnapshot = Partial<GenerationTask>
  & Pick<GenerationTask, 'task_id' | 'status' | 'current_stage' | 'progress'>

export type GenerationResultSnapshot = Partial<GenerationTaskResult>
  & Pick<GenerationTaskResult, 'task_id' | 'status' | 'course_id' | 'course_title'>

export type GenerationAgentSnapshot = Pick<GenerationAgentProgress, 'stage_code' | 'status'>
  & Partial<GenerationAgentProgress>
