import { api } from './request'
import { isMockEnabled } from './mock-switch'
import { generationMockAdapter } from './mock-adapter/generation.mock-adapter'
import type { ApiRequestOptions } from './request'

export interface RecognizeGoalPayload {
  raw_input: string
}

export interface GoalAgentTrace {
  agent: string
  status: string
  summary: string
  input_summary: string
  output_summary: string
  output?: Record<string, unknown>
  llm_provider?: string
  model_name?: string
  fallback?: boolean
  fallback_reason?: string | null
  latency_ms?: number
}

export interface RecognizeGoalResult {
  learning_goal_id: number
  domain: string
  topic: string
  target_depth: string
  intent_type: string
  clarification_needed: boolean
  clarification_questions: string[]
  confidence: number
  agent_trace?: GoalAgentTrace[]
  llm_provider?: string
  model_name?: string
  fallback?: boolean
  fallback_reason?: string | null
}

export interface SubmitClarificationPayload {
  answers: Record<string, string>
}

export interface SubmitClarificationResult {
  goal_id: number
  clarification_needed: boolean
  clarification_answers: Record<string, string>
}

export interface ConfirmGoalResult {
  goal_id: number
  confirmed: boolean
}

export function recognizeGoal(payload: RecognizeGoalPayload, options?: ApiRequestOptions) {
  if (isMockEnabled('goals')) {
    return generationMockAdapter.recognizeMockGoal(payload)
  }

  return api.post<RecognizeGoalResult>('/goals/recognize', payload, options)
}

export function submitGoalClarification(
  goalId: number,
  payload: SubmitClarificationPayload,
  options?: ApiRequestOptions,
) {
  if (isMockEnabled('goals')) {
    return generationMockAdapter.submitMockGoalClarification(goalId, payload)
  }

  return api.post<SubmitClarificationResult>(`/goals/${goalId}/clarification`, payload, options)
}

export function confirmGoal(goalId: number, options?: ApiRequestOptions) {
  if (isMockEnabled('goals')) {
    return generationMockAdapter.confirmMockGoal(goalId)
  }

  return api.post<ConfirmGoalResult>(`/goals/${goalId}/confirm`, undefined, options)
}

export const goalsApi = {
  recognizeGoal,
  submitGoalClarification,
  confirmGoal,
}
