import { describe, expect, it } from 'vitest'
import { ApiRequestError } from '@/api/request'
import { toUserMessage } from './api-error'

describe('toUserMessage', () => {
  it('maps system-level statuses to Chinese messages without leaking raw detail', () => {
    expect(toUserMessage(new ApiRequestError('unauthorized', { status: 401 }), 'fallback'))
      .toBe('登录状态已过期，请重新登录。')
    expect(toUserMessage(new ApiRequestError('forbidden', { status: 403 }), 'fallback'))
      .toBe('当前账户没有权限执行此操作。')
    expect(toUserMessage(new ApiRequestError('not_found', { status: 404 }), 'fallback'))
      .toBe('请求的资源不存在或已被删除。')
    expect(toUserMessage(new ApiRequestError('internal', { status: 500 }), 'fallback'))
      .toBe('服务暂时不可用，请稍后重试。')
    expect(toUserMessage(new ApiRequestError('bad gateway', { status: 502 }), 'fallback'))
      .toBe('服务暂时不可用，请稍后重试。')
  })

  it('keeps server-provided business detail for unmapped statuses', () => {
    const error = new ApiRequestError('feature_disabled: pbl_enabled=false', { status: 400 })
    expect(toUserMessage(error, 'fallback')).toBe('feature_disabled: pbl_enabled=false')
  })

  it('keeps the Chinese network/timeout message carried by status 0', () => {
    const error = new ApiRequestError('网络连接失败，请检查网络后重试。', { status: 0 })
    expect(toUserMessage(error, 'fallback')).toBe('网络连接失败，请检查网络后重试。')
  })

  it('falls back when the error is not an ApiRequestError or was cancelled', () => {
    expect(toUserMessage(new Error('boom'), '加载失败')).toBe('加载失败')
    expect(toUserMessage('forbidden', '加载失败')).toBe('加载失败')
    expect(toUserMessage(new ApiRequestError('x', { cancelled: true }), '加载失败')).toBe('加载失败')
  })

  it('uses the fallback when an unmapped ApiRequestError has no message', () => {
    expect(toUserMessage(new ApiRequestError('', { status: 409 }), '操作失败')).toBe('操作失败')
  })
})
