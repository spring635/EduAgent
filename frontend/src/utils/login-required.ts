import { ElMessageBox } from 'element-plus'
import type { RouteLocationNormalizedLoaded, Router } from 'vue-router'

export interface LoginRequiredPromptOptions {
  /** 提示语，默认「该功能需要登录才能使用。」 */
  message?: string
  /** 登录成功后回跳地址，默认当前页面路径 */
  redirect?: string
}

/**
 * 未登录用户点击需要登录的功能时，先弹出确认框提示「该功能需要登录才能使用」，
 * 用户点击「去登录」后才跳转登录页；点击「暂不登录」则停留在当前页面，不强制跳转。
 *
 * @returns 是否已跳转登录页（true 表示用户确认去登录）
 */
export async function promptLoginRequired(
  router: Router,
  route: RouteLocationNormalizedLoaded,
  options: LoginRequiredPromptOptions = {},
): Promise<boolean> {
  const message = options.message ?? '该功能需要登录才能使用。'
  try {
    await ElMessageBox.confirm(message, '需要登录', {
      type: 'warning',
      confirmButtonText: '去登录',
      cancelButtonText: '暂不登录',
      closeOnClickModal: false,
      closeOnPressEscape: false,
    })
  } catch {
    // 用户选择「暂不登录」或关闭弹窗：留在当前页面。
    return false
  }

  await router.push({
    name: 'Login',
    query: { redirect: options.redirect ?? route.fullPath },
  })
  return true
}
