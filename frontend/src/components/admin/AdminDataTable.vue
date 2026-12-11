<template>
  <div class="table-shell">
    <el-table
      :data="rows"
      class="admin-table"
      @row-click="$emit('row-click', $event)"
    >
      <el-table-column
        v-for="column in columns"
        :key="column.key"
        :label="column.label"
        :min-width="column.minWidth || 130"
      >
        <template #default="scope">
          <AdminStatusTag
            v-if="column.kind === 'status'"
            :value="readValue(scope.row, column.key) as string"
          />
          <span
            v-else
            class="cell-value"
          >{{ formatValue(scope.row, column) }}</span>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script lang="ts">
import { formatDateTime } from '@/utils/datetime'

export interface AdminTableColumn { key: string; label: string; minWidth?: number; kind?: 'status' | 'text' | 'date' | 'progress' }

/** 按列 kind 格式化单元格文本：date → 定宽短日期时间，progress → 百分数，默认原值。 */
export function formatCellValue(value: unknown, kind?: AdminTableColumn['kind']): string {
  if (value === undefined || value === null || value === '') return '—'
  if (typeof value === 'object') return '不可用'
  if (kind === 'date') return formatDateTime(String(value))
  if (kind === 'progress') {
    const num = Number(value)
    return Number.isFinite(num) ? `${Math.round(num)}%` : '—'
  }
  return String(value)
}
</script>

<script setup lang="ts">
import AdminStatusTag from './AdminStatusTag.vue'

defineProps<{ rows: Array<Record<string, unknown>>; columns: AdminTableColumn[] }>()
defineEmits<{ 'row-click': [row: Record<string, unknown>] }>()

function readValue(row: Record<string, unknown>, key: string) { return row[key] }
function formatValue(row: Record<string, unknown>, column: AdminTableColumn) {
  return formatCellValue(readValue(row, column.key), column.kind)
}
</script>

<style scoped lang="scss">
.table-shell { overflow-x:auto; border:1px solid #dce6f1; border-radius:14px; background:#fff; }.admin-table { min-width:760px; --el-table-header-bg-color:#f4f7fb; --el-table-border-color:#e6edf4; --el-table-row-hover-bg-color:#f7fbff; }.cell-value { color:#34465d; font-size:13px; word-break:break-word; }.admin-table :deep(.el-table__row) { cursor:pointer; }.admin-table :deep(.el-table__header-wrapper th) { color:#63758b; font-size:12px; font-weight:700; letter-spacing:.04em; }
</style>
