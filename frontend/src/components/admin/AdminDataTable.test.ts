import { shallowMount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import AdminDataTable, { formatCellValue, type AdminTableColumn } from './AdminDataTable.vue'

describe('formatCellValue', () => {
  it('formats date columns into fixed-width local time', () => {
    expect(formatCellValue('2026-08-30T14:23:01', 'date')).toBe('2026-08-30 14:23')
  })

  it('returns the raw text when a date value cannot be parsed', () => {
    expect(formatCellValue('not-a-date', 'date')).toBe('not-a-date')
  })

  it('renders progress values as percentages', () => {
    expect(formatCellValue(0, 'progress')).toBe('0%')
    expect(formatCellValue(50.4, 'progress')).toBe('50%')
    expect(formatCellValue(100, 'progress')).toBe('100%')
    expect(formatCellValue('40', 'progress')).toBe('40%')
  })

  it('keeps placeholder fallbacks for empty and object values', () => {
    expect(formatCellValue(null)).toBe('—')
    expect(formatCellValue(undefined, 'date')).toBe('—')
    expect(formatCellValue('', 'progress')).toBe('—')
    expect(formatCellValue(null, 'progress')).toBe('—')
    expect(formatCellValue({ nested: true })).toBe('不可用')
  })

  it('stringifies plain values for untyped columns', () => {
    expect(formatCellValue(42)).toBe('42')
    expect(formatCellValue('RAG')).toBe('RAG')
  })
})

describe('AdminDataTable', () => {
  const columns: AdminTableColumn[] = [
    { key: 'name', label: '名称' },
    { key: 'updated_at', label: '更新时间', kind: 'date' },
  ]

  it('mounts with the provided rows and columns', () => {
    const wrapper = shallowMount(AdminDataTable, {
      props: { rows: [{ name: 'RAG', updated_at: '2026-08-30T14:23:01' }], columns },
      global: {
        // el-table 未注册时默认 stub 会渲染插槽，进而以 undefined 调用 scoped slot
        stubs: { 'el-table': { template: '<div />' } },
      },
    })
    expect(wrapper.find('.table-shell').exists()).toBe(true)
  })
})
