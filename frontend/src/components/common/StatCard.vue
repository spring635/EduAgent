<template>
  <div class="stat-card">
    <div class="stat-card-icon" :style="{ background: iconBg }">
      <slot name="icon" />
    </div>
    <div class="stat-card-body">
      <div class="stat-card-label">{{ label }}</div>
      <div class="stat-card-value">{{ value }}</div>
      <div v-if="trend" class="stat-card-trend" :class="`stat-card-trend--${trendType}`">
        {{ trend }}
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import type { StatusType } from '@/types/common'

withDefaults(defineProps<{
  /** 指标名称 */
  label: string
  /** 指标值 */
  value: string | number
  /** 趋势文字（如 +12%） */
  trend?: string
  /** 趋势类型 */
  trendType?: StatusType
  /** 图标背景色 */
  iconBg?: string
}>(), {
  trendType: 'info',
  iconBg: 'var(--bg-light-blue)',
})
</script>

<style scoped lang="scss">
.stat-card {
  display: flex;
  align-items: flex-start;
  gap: var(--space-md);
  padding: var(--space-md);
  background: var(--bg-card);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-card);
}

.stat-card-icon {
  width: 48px;
  height: 48px;
  border-radius: var(--radius-base);
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  font-size: 20px;
}

.stat-card-body {
  flex: 1;
  min-width: 0;
}

.stat-card-label {
  font-size: 14px;
  color: var(--text-secondary);
  margin-bottom: var(--space-xs);
}

.stat-card-value {
  font-size: 28px;
  font-weight: 700;
  color: var(--text-primary);
  line-height: 1.15;
  white-space: pre-line;
  overflow-wrap: anywhere;
}

.stat-card-trend {
  font-size: 12px;
  font-weight: 500;
  margin-top: var(--space-xs);
}

.stat-card-trend--success { color: var(--success-color); }
.stat-card-trend--warning { color: var(--warning-color); }
.stat-card-trend--danger { color: var(--danger-color); }
.stat-card-trend--info { color: var(--info-color); }
</style>
