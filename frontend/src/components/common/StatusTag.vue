<template>
  <span class="status-tag" :class="[`status-tag--${type}`, `status-tag--${size}`]">
    <span v-if="dot" class="status-tag-dot" />
    <slot>{{ label }}</slot>
  </span>
</template>

<script setup lang="ts">
import type { StatusType } from '@/types/common'

withDefaults(defineProps<{
  /** 状态文本 */
  label?: string
  /** 状态类型 */
  type?: StatusType
  /** 是否显示圆点 */
  dot?: boolean
  /** 尺寸 */
  size?: 'sm' | 'md'
}>(), {
  type: 'default',
  size: 'md',
})
</script>

<style scoped lang="scss">
.status-tag {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: var(--radius-pill);
  font-weight: 500;
  white-space: nowrap;
}

.status-tag--sm {
  padding: 2px 8px;
  font-size: 12px;
}

.status-tag--md {
  padding: 4px 12px;
  font-size: 14px;
}

/* 状态颜色 */
.status-tag--success {
  background: #dcfce7;
  color: #166534;
}

.status-tag--warning {
  background: #fef3c7;
  color: #92400e;
}

.status-tag--danger {
  background: #fee2e2;
  color: #991b1b;
}

.status-tag--info {
  background: var(--bg-light-blue);
  color: var(--primary-color);
}

.status-tag--default {
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

/* 圆点 */
.status-tag-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  margin-right: var(--space-xs);
  background: currentColor;
}
</style>
