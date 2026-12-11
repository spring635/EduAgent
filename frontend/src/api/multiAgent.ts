/**
 * Stage 11B multi-agent dispute protocol 前端消费合同
 * （与 backend/app/api/v1/multi_agent.py + services/multi_agent_service.py 同源）。
 *
 * API：
 * - POST /multi-agent/tasks（创建协作任务，Idempotency-Key 幂等）
 * - POST /multi-agent/tasks/{task_id}/start（开始协作）
 * - POST /multi-agent/tasks/{task_id}/simulate（mock 替身模拟，仅 demo/test）
 * - GET /multi-agent/tasks/{task_id}/collaboration（协作过程只读快照 / trace）
 *
 * 约束：
 * - simulate 仅 demo/test 作用域（formal 拒绝 403）；
 * - 所有产物携带 execution_mode 形态标识（offline_rule = 规则模拟，不冒充真实 Provider）；
 * - 真实多 Agent（multi_agent_independent）本阶段不存在，前端不得渲染"独立辩论"表述。
 */

import { api } from './request'

export const MULTI_AGENT_CONTRACT_VERSION = 'multi-agent.dispute.v1'

export type CollaborationState =
  | 'NOT_STARTED' | 'PROPOSING' | 'CRITIQUING' | 'VOTING' | 'ARBITRATING'
  | 'REVISION' | 'FINALIZED' | 'UNRESOLVED' | 'CANCELED' | 'FAILED'

export type ParticipantRole =
  | 'diagnosis' | 'retrieval' | 'planning' | 'generation' | 'assessment' | 'review'
  | 'arbitrator' | 'user'

export type ExecutionMode =
  | 'real_provider' | 'offline_rule' | 'seed' | 'mock' | 'fallback' | 'human_authored' | 'unknown'

// ---------------------------------------------------------------------------
// trace 快照类型（与 collaboration_snapshot 对应）
// ---------------------------------------------------------------------------

export interface TraceProposal {
  proposal_id: string
  round: number
  role: string
  claim_summary: string
  evidence_refs: string[]
  knowledge_insufficient: boolean
  execution_mode: string
  provider_role: string
}

export interface TraceCritique {
  critique_id: string
  round: number
  target_proposal_id: string
  critic_role: string
  stance: 'support' | 'oppose' | 'partial'
  execution_mode: string
}

export interface TraceVote {
  vote_id: string
  round: number
  voter_role: string
  position: string
  confidence: number
}

export interface TraceDispute {
  dispute_id: string
  round: number
  topic: string
  severity: 'low' | 'medium' | 'high'
  status: 'open' | 'resolved' | 'unresolved' | 'escalated'
}

export interface TraceRevision {
  revision_id: string
  round: number
  kind: 'accept' | 'modify' | 'regenerate' | 'publish' | 'reject'
  changed_target: string
  user_intervention: boolean
}

export interface CollaborationTrace {
  proposals: TraceProposal[]
  critiques: TraceCritique[]
  votes: TraceVote[]
  disputes: TraceDispute[]
  revisions: TraceRevision[]
  arbitration: unknown
}

export interface MultiAgentTaskSnapshot {
  task_id: number
  contract_version: string
  state: CollaborationState
  current_round: number
  max_rounds: number
  budget_used: number
  budget_limit: number
  data_scope: 'formal' | 'demo' | 'test'
  execution_mode: string
  provider_role: string
  finalized_at: string | null
  trace: CollaborationTrace
}

export interface CreateMultiAgentTaskRequest {
  generation_task_id: number
  data_scope?: 'formal' | 'demo' | 'test'
  execution_mode?: ExecutionMode
}

// ---------------------------------------------------------------------------
// 状态/形态标签（11A 口径：规则模拟不得表述为真实多 Agent 独立辩论）
// ---------------------------------------------------------------------------

export const STATE_LABELS: Record<CollaborationState, string> = {
  NOT_STARTED: '未开始',
  PROPOSING: '提案阶段',
  CRITIQUING: '反驳阶段',
  VOTING: '投票阶段',
  ARBITRATING: '仲裁阶段',
  REVISION: '修订中',
  FINALIZED: '已完成',
  UNRESOLVED: '未决（缺证据）',
  CANCELED: '已取消',
  FAILED: '失败',
}

export function executionModeLabel(mode: string): string {
  const map: Record<string, string> = {
    real_provider: '真实 Provider',
    offline_rule: '规则模拟',
    seed: 'Seed 数据',
    mock: 'Mock 数据',
    fallback: 'Fallback',
    human_authored: '人工编写',
    unknown: '形态未知',
  }
  return map[mode] ?? mode
}

// ---------------------------------------------------------------------------
// API 函数
// ---------------------------------------------------------------------------

export function createMultiAgentTask(payload: CreateMultiAgentTaskRequest): Promise<{ task_id: number }> {
  return api.post('/multi-agent/tasks', payload)
}

export function startMultiAgentTask(taskId: number): Promise<{ task_id: number; state: CollaborationState }> {
  return api.post(`/multi-agent/tasks/${taskId}/start`)
}

export function simulateMultiAgentTask(
  taskId: number,
  userInterventionRound?: number,
): Promise<{ task_id: number; state: CollaborationState; trace: CollaborationTrace }> {
  return api.post(`/multi-agent/tasks/${taskId}/simulate`, {
    user_intervention_round: userInterventionRound ?? null,
  })
}

export function getCollaborationTrace(taskId: number): Promise<MultiAgentTaskSnapshot> {
  return api.get(`/multi-agent/tasks/${taskId}/collaboration`)
}
