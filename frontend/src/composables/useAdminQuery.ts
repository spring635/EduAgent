import { computed, onScopeDispose, ref } from 'vue'
import { ApiRequestError } from '@/api/request'
import type { AdminAvailability, AdminQueryState } from '@/api/admin/types'

type AdminLoader<T> = (signal: AbortSignal) => Promise<T>

function resolveErrorState(error: unknown): Pick<AdminQueryState<never>, 'state' | 'message'> {
  if (error instanceof ApiRequestError) {
    if (error.cancelled) return { state: 'cancelled', message: null }
    if (error.status === 403) return { state: 'forbidden', message: '当前账户没有访问该管理资源的权限。' }
    if (error.apiCode === 'request_timeout') return { state: 'timeout', message: '请求超时，请稍后重试。' }
    return { state: 'error', message: error.message || '数据暂时不可用。' }
  }
  return { state: 'error', message: '数据暂时不可用。' }
}

export function isAdminAvailability<T>(value: unknown): value is AdminAvailability<T> {
  return Boolean(value)
    && typeof value === 'object'
    && value !== null
    && 'availability' in value
    && ['available', 'partial', 'unavailable'].includes(
      String((value as AdminAvailability<T>).availability),
    )
}

export function useAdminQuery<T>(loader: AdminLoader<T>) {
  const value = ref<T | null>(null)
  const state = ref<AdminQueryState<T>['state']>('loading')
  const message = ref<string | null>(null)
  let controller: AbortController | null = null
  let sequence = 0

  const snapshot = computed<AdminQueryState<T>>(() => ({
    state: state.value,
    value: value.value,
    message: message.value,
  }))

  async function reload() {
    controller?.abort()
    controller = new AbortController()
    const current = ++sequence
    state.value = 'loading'
    message.value = null

    try {
      const next = await loader(controller.signal)
      if (current !== sequence) return
      value.value = next
      const availability = isAdminAvailability(next) ? next.availability : 'available'
      if (availability === 'unavailable') {
        state.value = 'empty'
        message.value = isAdminAvailability(next) ? next.reason_code || '该数据源当前不可用。' : null
      } else {
        state.value = 'ready'
      }
    } catch (error) {
      if (current !== sequence) return
      const resolved = resolveErrorState(error)
      state.value = resolved.state as AdminQueryState<T>['state']
      message.value = resolved.message
    }
  }

  function cancel() {
    controller?.abort()
  }

  onScopeDispose(cancel)

  return { value, state, message, snapshot, reload, cancel }
}
