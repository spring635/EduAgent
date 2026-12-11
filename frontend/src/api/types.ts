export type ApiCode = number | string

export interface ApiErrorDetail {
  field?: string
  reason?: string
  [key: string]: unknown
}

export interface ApiResponse<T = unknown> {
  code: ApiCode
  message: string
  data: T
  trace_id?: string
  error?: ApiErrorDetail | null
}

export interface PaginatedData<T> {
  items: T[]
  page: number
  page_size: number
  total: number
}

export interface PaginationParams {
  page?: number
  page_size?: number
}

export type EntityId = number | string
export type UserRole = 'user' | 'admin'
export type UserStatus = 'active' | 'disabled'

export interface TimeRangeParams {
  start_date?: string
  end_date?: string
}

export interface IdResponse {
  id: EntityId
}

export interface StatusResponse {
  status: string
}
