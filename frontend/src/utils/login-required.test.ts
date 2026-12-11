import { describe, expect, it, vi } from 'vitest'
import type { RouteLocationNormalizedLoaded, Router } from 'vue-router'
import { promptLoginRequired } from './login-required'

const mocks = vi.hoisted(() => ({
  confirm: vi.fn(),
  push: vi.fn(),
}))

vi.mock('element-plus', () => ({ ElMessageBox: { confirm: mocks.confirm } }))

function fakeRouter() {
  return { push: mocks.push } as unknown as Router
}

function fakeRoute(fullPath: string) {
  return { fullPath } as unknown as RouteLocationNormalizedLoaded
}

describe('promptLoginRequired', () => {
  it('shows the login hint and navigates to login with the current route as redirect when confirmed', async () => {
    mocks.confirm.mockReset().mockResolvedValue('confirm')
    mocks.push.mockReset()

    const result = await promptLoginRequired(fakeRouter(), fakeRoute('/generation/0'))

    expect(mocks.confirm).toHaveBeenCalledWith(
      '该功能需要登录才能使用。',
      '需要登录',
      expect.objectContaining({
        type: 'warning',
        confirmButtonText: '去登录',
        cancelButtonText: '暂不登录',
      }),
    )
    expect(mocks.push).toHaveBeenCalledWith({
      name: 'Login',
      query: { redirect: '/generation/0' },
    })
    expect(result).toBe(true)
  })

  it('supports a feature-specific message and explicit redirect target', async () => {
    mocks.confirm.mockReset().mockResolvedValue('confirm')
    mocks.push.mockReset()

    const result = await promptLoginRequired(
      fakeRouter(),
      fakeRoute('/my-courses'),
      { message: '生成课程需要登录后才能使用。', redirect: '/register' },
    )

    expect(mocks.confirm).toHaveBeenCalledWith('生成课程需要登录后才能使用。', '需要登录', expect.any(Object))
    expect(mocks.push).toHaveBeenCalledWith({
      name: 'Login',
      query: { redirect: '/register' },
    })
    expect(result).toBe(true)
  })

  it('stays on the current page without redirect when the user cancels', async () => {
    mocks.confirm.mockReset().mockRejectedValue(new Error('cancel'))
    mocks.push.mockReset()

    const result = await promptLoginRequired(fakeRouter(), fakeRoute('/my-courses'))

    expect(mocks.confirm).toHaveBeenCalledTimes(1)
    expect(mocks.push).not.toHaveBeenCalled()
    expect(result).toBe(false)
  })
})
