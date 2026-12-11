import { ApiRequestError } from '@/api/request'

const SAFE_ACTION_MESSAGES: Record<string, string> = {
  generation_task_not_cancellable: '该任务已进入终态，不能取消。',
  generation_task_state_conflict: '任务状态已变化，请刷新后重试。',
  cannot_disable_self: '系统管理员不能禁用自身。',
  cannot_demote_self: '系统管理员不能将自身降级为普通用户。',
  last_system_admin_protected: '不能移除最后一名有效系统管理员。',
  user_update_conflict: '该用户记录已被更新，请刷新后重新确认。',
  user_not_found: '该用户已不存在或当前不可访问。',
}

/**
 * Return only an allow-listed message for an administrative mutation failure.
 * Error payloads and future implementation messages are intentionally never
 * forwarded to the console UI.
 */
export function getAdminActionFeedback(error: unknown, fallback: string): string | null {
  if (!(error instanceof ApiRequestError)) return fallback
  if (error.cancelled) return null
  if (error.apiCode === 'request_timeout') return '请求超时，尚未确认写入结果，请刷新后核对。'

  const safeErrorCode = typeof error.details?.error_code === 'string'
    ? error.details.error_code
    : null
  if (safeErrorCode && SAFE_ACTION_MESSAGES[safeErrorCode]) {
    return SAFE_ACTION_MESSAGES[safeErrorCode]
  }
  if (error.status === 409) return '记录状态已变化，请刷新后重新确认。'
  return fallback
}
