import { describe, expect, it } from 'vitest'
import { formatDateTime, formatRelativeDay } from './datetime'

// 固定"现在"，避免用例跨日翻车；不 mock 定时器
const NOW = new Date(2026, 8, 3, 10, 30)

describe('formatRelativeDay', () => {
  it('labels today, yesterday and the last week by relative day', () => {
    expect(formatRelativeDay('2026-09-03', NOW)).toBe('今天')
    expect(formatRelativeDay('2026-09-02', NOW)).toBe('昨天')
    expect(formatRelativeDay('2026-08-31', NOW)).toBe('3天前')
    expect(formatRelativeDay('2026-08-27', NOW)).toBe('7天前')
  })

  it('falls back to month-day within the same year and full date across years', () => {
    expect(formatRelativeDay('2026-08-26', NOW)).toBe('8月26日')
    expect(formatRelativeDay('2025-12-30', NOW)).toBe('2025-12-30')
  })

  it('accepts datetime ISO strings and Date objects', () => {
    expect(formatRelativeDay('2026-09-03T08:00:00', NOW)).toBe('今天')
    expect(formatRelativeDay(new Date(2026, 8, 1, 9, 0), NOW)).toBe('2天前')
  })

  it('keeps the day boundary stable regardless of time-of-day', () => {
    expect(formatRelativeDay('2026-09-02T23:59:59', NOW)).toBe('昨天')
  })

  it('returns the raw value when parsing fails', () => {
    expect(formatRelativeDay('not-a-date', NOW)).toBe('not-a-date')
    expect(formatRelativeDay('', NOW)).toBe('')
  })
})

describe('formatDateTime', () => {
  it('formats datetime ISO strings into fixed-width local time', () => {
    expect(formatDateTime('2026-08-30T14:23:01')).toBe('2026-08-30 14:23')
  })

  it('treats date-only strings as local midnight', () => {
    expect(formatDateTime('2026-09-01')).toBe('2026-09-01 00:00')
  })

  it('returns an empty string for empty values', () => {
    expect(formatDateTime(null)).toBe('')
    expect(formatDateTime(undefined)).toBe('')
    expect(formatDateTime('')).toBe('')
  })

  it('returns the raw text for unparsable input', () => {
    expect(formatDateTime('not-a-date')).toBe('not-a-date')
  })
})
