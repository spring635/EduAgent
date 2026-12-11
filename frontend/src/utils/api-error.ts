import { ApiRequestError } from '@/api/request'

/**
 * 把 API 错误转成面向用户的中文提示。
 * 401/403/404/5xx 等系统级错误统一映射为中文；其余保留服务端
 * 有意展示的业务 detail（request.ts 对 safe detail 的约定）。
 */
export function toUserMessage(error: unknown, fallback: string): string {
  if (!(error instanceof ApiRequestError)) return fallback
  if (error.cancelled === true) return fallback
  switch (error.status) {
    case 401:
      return '登录状态已过期，请重新登录。'
    case 403:
      return '当前账户没有权限执行此操作。'
    case 404:
      return '请求的资源不存在或已被删除。'
    default:
      break
  }
  if (typeof error.status === 'number' && error.status >= 500) {
    return '服务暂时不可用，请稍后重试。'
  }
  return error.message || fallback
}
