import axios, {
  AxiosError,
  type AxiosInstance,
  type AxiosRequestConfig,
  type Method,
} from 'axios'
import type { ApiCode, ApiErrorDetail, ApiResponse } from './types'

const DEFAULT_API_BASE_URL = '/api/v1'
const DEFAULT_TIMEOUT = 15000
const QUERY_TIMEOUT = 10000
const MUTATION_TIMEOUT = 30000
const ACCESS_TOKEN_KEY = 'access_token'
const TOKEN_TYPE_KEY = 'token_type'
const USER_INFO_KEY = 'user_info'
const NETWORK_ERROR_MESSAGE = '后端服务未启动或网络不可达，请确认后端服务已启动。'
const TIMEOUT_ERROR_MESSAGE = '接口请求超时，请稍后重试。'

export interface ApiRequestOptions
  extends Omit<AxiosRequestConfig, 'url' | 'method' | 'data' | 'params'> {
  params?: object
}

export type StoredAuthUser = object

interface ApiRequestErrorOptions {
  status?: number
  apiCode?: ApiCode
  details?: ApiErrorDetail | null
  traceId?: string
  cancelled?: boolean
}

export class ApiRequestError extends Error {
  status?: number
  apiCode?: ApiCode
  details?: ApiErrorDetail | null
  traceId?: string
  cancelled: boolean

  constructor(message: string, options: ApiRequestErrorOptions = {}) {
    super(message)
    this.name = 'ApiRequestError'
    this.status = options.status
    this.apiCode = options.apiCode
    this.details = options.details
    this.traceId = options.traceId
    this.cancelled = options.cancelled ?? false
  }

  toJSON() {
    return {
      name: this.name,
      message: this.message,
      status: this.status,
      apiCode: this.apiCode,
      details: this.details,
      traceId: this.traceId,
      cancelled: this.cancelled,
    }
  }
}

function isBrowser() {
  return typeof window !== 'undefined'
}

function getEnvValue(key: keyof ImportMetaEnv) {
  return import.meta.env[key]
}

function getApiBaseUrl() {
  return getEnvValue('VITE_API_BASE_URL') || DEFAULT_API_BASE_URL
}

function getApiTimeout() {
  const raw = getEnvValue('VITE_API_TIMEOUT')
  const parsed = raw ? Number(raw) : DEFAULT_TIMEOUT
  return Number.isFinite(parsed) && parsed > 0 ? parsed : DEFAULT_TIMEOUT
}

export function getStoredAccessToken() {
  if (!isBrowser()) return ''
  return localStorage.getItem(ACCESS_TOKEN_KEY) || ''
}

function decodeJwtPayload(token: string) {
  if (!isBrowser()) return null
  const payload = token.split('.')[1]
  if (!payload) return null

  try {
    const normalized = payload.replace(/-/g, '+').replace(/_/g, '/')
    const padded = normalized.padEnd(normalized.length + ((4 - (normalized.length % 4)) % 4), '=')
    return JSON.parse(window.atob(padded)) as Record<string, unknown>
  } catch {
    return null
  }
}

export function isAccessTokenExpired(token = getStoredAccessToken()) {
  if (!token) return true
  if (token.split('.').length < 3) return false

  const payload = decodeJwtPayload(token)
  const exp = payload?.exp
  if (typeof exp !== 'number') return false

  return exp * 1000 <= Date.now()
}

export function getValidStoredAccessToken() {
  const token = getStoredAccessToken()
  if (!token) return ''
  if (isAccessTokenExpired(token)) {
    clearAuthStorage()
    return ''
  }
  return token
}

export function getStoredTokenType() {
  if (!isBrowser()) return 'Bearer'
  return localStorage.getItem(TOKEN_TYPE_KEY) || 'Bearer'
}

export function setAuthStorage(
  accessToken: string,
  tokenType = 'Bearer',
  user?: StoredAuthUser,
) {
  if (!isBrowser()) return
  localStorage.setItem(ACCESS_TOKEN_KEY, accessToken)
  localStorage.setItem(TOKEN_TYPE_KEY, tokenType)
  if (user) {
    localStorage.setItem(USER_INFO_KEY, JSON.stringify(user))
  }
}

export function clearAuthStorage() {
  if (!isBrowser()) return
  localStorage.removeItem(ACCESS_TOKEN_KEY)
  localStorage.removeItem(TOKEN_TYPE_KEY)
  localStorage.removeItem(USER_INFO_KEY)
}

function dispatchApiAuthEvent(eventName: 'api:unauthorized' | 'api:forbidden', error: ApiRequestError) {
  if (!isBrowser()) return
  window.dispatchEvent(new CustomEvent(eventName, { detail: error.toJSON() }))
}

let redirectingForAuth = false

function redirectToLogin() {
  if (!isBrowser() || redirectingForAuth) return

  const { pathname, search } = window.location
  if (pathname === '/login' || pathname === '/admin/login') return

  redirectingForAuth = true
  const loginPath = pathname.startsWith('/admin') ? '/admin/login' : '/login'
  const redirect = encodeURIComponent(`${pathname}${search}`)
  window.location.assign(`${loginPath}?redirect=${redirect}`)
}

function redirectForbiddenAdminRoute() {
  if (!isBrowser()) return
  if (window.location.pathname.startsWith('/admin')) {
    window.location.assign('/')
  }
}

function shouldTreatAsUnauthorized(error: ApiRequestError) {
  return error.status === 401 || error.apiCode === 401 || error.apiCode === 'unauthorized'
}

function shouldTreatAsForbidden(error: ApiRequestError) {
  return error.status === 403 || error.apiCode === 403 || error.apiCode === 'forbidden'
}

function handleAuthFailure(error: ApiRequestError) {
  if (shouldTreatAsUnauthorized(error)) {
    clearAuthStorage()
    dispatchApiAuthEvent('api:unauthorized', error)
    redirectToLogin()
    return
  }

  if (shouldTreatAsForbidden(error)) {
    dispatchApiAuthEvent('api:forbidden', error)
    redirectForbiddenAdminRoute()
  }
}

/** Preserve FastAPI's safe string detail rather than reducing feature gates to a bare HTTP status. */
export function toApiRequestError(error: AxiosError<ApiResponse<unknown>>) {
  if (!error.response) {
    const cancelled = error.code === 'ERR_CANCELED'
    const message = cancelled
      ? 'request_cancelled'
      : error.code === 'ECONNABORTED'
        ? TIMEOUT_ERROR_MESSAGE
        : NETWORK_ERROR_MESSAGE
    return new ApiRequestError(message, {
      status: 0,
      apiCode: cancelled
        ? 'ERR_CANCELED'
        : error.code === 'ECONNABORTED'
          ? 'request_timeout'
          : 'network_error',
      details: cancelled ? null : { reason: error.message },
      cancelled,
    })
  }

  const responseBody = error.response?.data as (ApiResponse<unknown> & { detail?: unknown }) | undefined
  const status = error.response?.status
  const detailMessage = typeof responseBody?.detail === 'string' ? responseBody.detail : ''
  const message = responseBody?.message || detailMessage || error.message || '请求失败'

  return new ApiRequestError(message, {
    status,
    apiCode: responseBody?.code ?? status,
    details: responseBody?.error,
    traceId: responseBody?.trace_id,
  })
}

function assertSuccessResponse<T>(body: ApiResponse<T>, status?: number) {
  if (body.code === 200) {
    return body.data
  }

  const error = new ApiRequestError(body.message || '请求失败', {
    status,
    apiCode: body.code,
    details: body.error,
    traceId: body.trace_id,
  })
  handleAuthFailure(error)
  throw error
}

export const apiClient: AxiosInstance = axios.create({
  baseURL: getApiBaseUrl(),
  timeout: getApiTimeout(),
  headers: {
    Accept: 'application/json',
  },
})

apiClient.interceptors.request.use((config) => {
  const token = getValidStoredAccessToken()
  if (token) {
    config.headers.Authorization = `${getStoredTokenType()} ${token}`
  }
  return config
})

apiClient.interceptors.response.use(
  (response) => response,
  (error: AxiosError<ApiResponse<unknown>>) => {
    const apiError = toApiRequestError(error)
    handleAuthFailure(apiError)
    return Promise.reject(apiError)
  },
)

async function request<T>(
  method: Method,
  url: string,
  data?: unknown,
  options: ApiRequestOptions = {},
) {
  const response = await apiClient.request<ApiResponse<T>>({
    ...options,
    method,
    url,
    data,
    params: options.params,
  })

  return assertSuccessResponse(response.data, response.status)
}

export const api = {
  request,
  get<T>(url: string, params?: object, options?: ApiRequestOptions) {
    return request<T>('GET', url, undefined, { timeout: QUERY_TIMEOUT, ...options, params })
  },
  post<T>(url: string, data?: unknown, options?: ApiRequestOptions) {
    return request<T>('POST', url, data, { timeout: MUTATION_TIMEOUT, ...options })
  },
  put<T>(url: string, data?: unknown, options?: ApiRequestOptions) {
    return request<T>('PUT', url, data, { timeout: MUTATION_TIMEOUT, ...options })
  },
  patch<T>(url: string, data?: unknown, options?: ApiRequestOptions) {
    return request<T>('PATCH', url, data, { timeout: MUTATION_TIMEOUT, ...options })
  },
  delete<T>(url: string, options?: ApiRequestOptions) {
    return request<T>('DELETE', url, undefined, { timeout: QUERY_TIMEOUT, ...options })
  },
}
