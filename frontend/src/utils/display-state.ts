/**
 * 展示型模块的数据存在判断。
 * 用于页面空状态复用，避免每个模块重复写零散判断。
 */

export function hasListData<T>(value: readonly T[] | null | undefined): value is readonly T[] {
  return Array.isArray(value) && value.length > 0
}

export function hasTextData(value: string | null | undefined): value is string {
  return typeof value === 'string' && value.trim().length > 0
}

export function hasObjectData<T extends object>(value: T | null | undefined): value is T {
  if (!value) return false

  return Object.values(value as Record<string, unknown>).some((item) => {
    if (Array.isArray(item)) return item.length > 0
    if (typeof item === 'string') return item.trim().length > 0
    return item !== null && item !== undefined
  })
}
