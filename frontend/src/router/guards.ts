import type { Router } from 'vue-router'
import type { RouteLocationNormalized } from 'vue-router'
import type { Pinia } from 'pinia'
import { useUserStore } from '@/stores/user'
import { getValidStoredAccessToken } from '@/api/request'

let pinia: Pinia | null = null

/** 注入 Pinia 实例，供路由守卫访问 userStore */
export function setPiniaInstance(instance: Pinia) {
  pinia = instance
}

/**
 * 路由守卫配置
 */
export function setupGuards(router: Router) {
  router.beforeEach(async (to) => {
    const store = pinia ? useUserStore(pinia) : null
    let isLoggedIn = store ? store.ensureValidSession() : !!getValidStoredAccessToken()
    if (store && isLoggedIn && shouldRestoreBeforeEnter(to)) {
      isLoggedIn = await store.restoreSession()
    }
    const role = store ? store.role : (() => {
      const raw = localStorage.getItem('user_info')
      if (!raw) return ''
      try { return JSON.parse(raw).role || '' } catch { return '' }
    })()

    // 登录/注册页 — 已登录用户直接跳过
    if ((to.name === 'Login' || to.name === 'Register') && isLoggedIn) {
      const redirect = to.query.redirect as string | undefined
      if (redirect && redirect !== '/login' && redirect !== '/register') {
        return { path: redirect }
      }
      return { path: '/' }
    }
    if (to.name === 'AdminLogin' && isLoggedIn) {
      if (role !== 'admin') {
        return { name: 'AdminForbidden', replace: true }
      }
      const redirect = safeAdminRedirect(to.query.redirect)
      if (redirect) {
        return { path: redirect }
      }
      return { path: '/admin/dashboard' }
    }

    // 普通用户访问管理端页面（需要 admin 角色）
    if (to.meta.requiresAuth === true && to.meta.role === 'admin' && role !== 'admin') {
      if (!isLoggedIn) {
        return {
          name: 'AdminLogin',
          query: { redirect: to.fullPath },
          replace: true,
        }
      }
      return {
        name: 'AdminForbidden',
        replace: true,
      }
    }

    // 受保护路由 — 未登录则跳转登录页
    if (to.meta.requiresAuth === true) {
      if (!isLoggedIn) {
        return {
          name: 'Login',
          query: { redirect: to.fullPath },
          replace: true,
        }
      }
    }
  })
}

function safeAdminRedirect(value: unknown) {
  if (typeof value !== 'string') return ''
  if (!value.startsWith('/admin/') || value.startsWith('//')) return ''
  if (value === '/admin/login' || value === '/admin/forbidden') return ''
  return value
}

function shouldRestoreBeforeEnter(to: RouteLocationNormalized) {
  return to.meta.requiresAuth === true
    || to.name === 'Login'
    || to.name === 'Register'
    || to.name === 'AdminLogin'
}
