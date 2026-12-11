import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { authApi } from '@/api/auth'
import { clearAuthStorage, isAccessTokenExpired, setAuthStorage } from '@/api/request'

/**
 * 用户状态管理 Store
 * 统一管理登录状态和用户信息，替代直接读写 localStorage
 */
export const useUserStore = defineStore('user', () => {
  const storedToken = localStorage.getItem('access_token') || ''
  if (storedToken && isAccessTokenExpired(storedToken)) {
    clearAuthStorage()
  }

  const token = ref(storedToken && !isAccessTokenExpired(storedToken) ? storedToken : '')
  const userInfo = ref<Record<string, unknown> | null>(
    (() => {
      const raw = localStorage.getItem('user_info')
      if (!raw) return null
      try {
        return JSON.parse(raw)
      } catch {
        return null
      }
    })()
  )

  const isLoggedIn = computed(() => !!token.value && !isAccessTokenExpired(token.value))
  const userName = computed(() =>
    (userInfo.value?.name as string) ||
    (userInfo.value?.nickname as string) ||
    (userInfo.value?.username as string) ||
    ''
  )
  const role = computed(() => (userInfo.value?.role as string) || '')
  let restorePromise: Promise<boolean> | null = null
  let restoredFromBackend = false

  function setLoginState(
    newToken: string,
    newUserInfo: Record<string, unknown>,
    tokenType = 'Bearer',
  ) {
    token.value = newToken
    userInfo.value = newUserInfo
    setAuthStorage(newToken, tokenType, newUserInfo)
  }

  function clearLoginState() {
    token.value = ''
    userInfo.value = null
    clearAuthStorage()
  }

  function ensureValidSession() {
    if (token.value && isAccessTokenExpired(token.value)) {
      clearLoginState()
    }
    return !!token.value
  }

  async function restoreSession(force = false) {
    if (!ensureValidSession()) return false
    if (!force && restoredFromBackend && userInfo.value) return true
    if (restorePromise) return restorePromise

    restorePromise = authApi.getCurrentUser()
      .then((currentUser) => {
        const restoredUser = currentUser as unknown as Record<string, unknown>
        token.value = localStorage.getItem('access_token') || token.value
        userInfo.value = restoredUser
        setAuthStorage(token.value, localStorage.getItem('token_type') || 'Bearer', restoredUser)
        restoredFromBackend = true
        return true
      })
      .catch(() => {
        clearLoginState()
        restoredFromBackend = false
        return false
      })
      .finally(() => {
        restorePromise = null
      })
    return restorePromise
  }

  async function logout() {
    try {
      await authApi.logout()
    } catch {
      // Backend logout failures should not keep stale local credentials.
    } finally {
      clearLoginState()
    }
  }

  return {
    token,
    userInfo,
    isLoggedIn,
    userName,
    role,
    setLoginState,
    clearLoginState,
    ensureValidSession,
    restoreSession,
    logout,
  }
})
