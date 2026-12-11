/**
 * 共享日期格式化工具。
 * 项目未引入 dayjs，统一在此维护日期展示格式。
 */

const DATE_ONLY_RE = /^\d{4}-\d{2}-\d{2}$/

/** 解析日期值；date-only 串按本地零点解析，避免 UTC 偏移导致差一天。失败返回 null。 */
function parseLocalDate(value: string | number | Date): Date | null {
  if (typeof value === 'string' && DATE_ONLY_RE.test(value)) {
    const [y, m, d] = value.split('-').map(Number)
    const date = new Date(y, m - 1, d)
    return Number.isNaN(date.getTime()) ? null : date
  }
  const date = value instanceof Date ? value : new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

function startOfLocalDay(date: Date): Date {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate())
}

function pad2(value: number): string {
  return String(value).padStart(2, '0')
}

/**
 * 相对天文案：今天 / 昨天 / N天前 / 同年 M月D日 / 跨年 YYYY-MM-DD。
 * 解析失败时原样返回输入值。
 */
export function formatRelativeDay(value: string | number | Date, now: Date = new Date()): string {
  const date = parseLocalDate(value)
  if (!date) return String(value)
  const dayDiff = Math.round(
    (startOfLocalDay(now).getTime() - startOfLocalDay(date).getTime()) / 86_400_000,
  )
  if (dayDiff === 0) return '今天'
  if (dayDiff === 1) return '昨天'
  if (dayDiff >= 2 && dayDiff <= 7) return `${dayDiff}天前`
  if (date.getFullYear() === now.getFullYear()) return `${date.getMonth() + 1}月${date.getDate()}日`
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`
}

/** 定宽短日期时间 `YYYY-MM-DD HH:mm`；空值返回空串，解析失败时原样返回输入值。 */
export function formatDateTime(value: unknown): string {
  if (value === null || value === undefined || value === '') return ''
  const date = parseLocalDate(value as string | number | Date)
  if (!date) return String(value)
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} `
    + `${pad2(date.getHours())}:${pad2(date.getMinutes())}`
}
