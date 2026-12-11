<template>
  <el-button
    class="action-button"
    :class="[
      `action-button--${type}`,
      `action-button--${size}`,
      { 'action-button--block': block },
    ]"
    :loading="loading"
    :disabled="disabled"
    :plain="type === 'ghost'"
    @click="$emit('click', $event)"
  >
    <el-icon v-if="icon" class="action-button-icon"><component :is="icon" /></el-icon>
    <slot />
  </el-button>
</template>

<script setup lang="ts">
import type { Component } from 'vue'
import type { ButtonType, ButtonSize } from '@/types/common'

withDefaults(defineProps<{
  /** 按钮类型 */
  type?: ButtonType
  /** 按钮尺寸 */
  size?: ButtonSize
  /** 是否加载中 */
  loading?: boolean
  /** 是否禁用 */
  disabled?: boolean
  /** 是否块级按钮 */
  block?: boolean
  /** 图标 */
  icon?: Component
}>(), {
  type: 'primary',
  size: 'md',
})

defineEmits<{
  click: [event: MouseEvent]
}>()
</script>

<style scoped lang="scss">
.action-button {
  border-radius: var(--radius-base);
  font-weight: 600;
  transition: all 0.2s ease;
}

.action-button--sm {
  height: 32px;
  padding: 0 12px;
  font-size: 13px;
}

.action-button--md {
  height: 40px;
  padding: 0 20px;
  font-size: 14px;
}

.action-button--lg {
  height: 48px;
  padding: 0 28px;
  font-size: 16px;
}

.action-button--block {
  width: 100%;
}

/* 类型颜色 */
.action-button--primary {
  background: linear-gradient(135deg, #1e78ff 0%, #1268f3 100%);
  border-color: #1268f3;
  color: var(--text-inverse);
  box-shadow: 0 12px 22px rgba(18, 104, 243, 0.18);

  &:hover:not(:disabled) {
    background: linear-gradient(135deg, #2b82ff 0%, #075de6 100%);
    border-color: #075de6;
  }
}

.action-button--secondary {
  background: var(--secondary-color);
  border-color: var(--secondary-color);
  color: var(--text-inverse);

  &:hover:not(:disabled) {
    background: var(--secondary-container);
    border-color: var(--secondary-container);
  }
}

.action-button--danger {
  background: var(--danger-color);
  border-color: var(--danger-color);
  color: var(--text-inverse);

  &:hover:not(:disabled) {
    opacity: 0.85;
  }
}

.action-button--ghost {
  background: transparent;
  border-color: var(--border-normal);
  color: var(--text-secondary);

  &:hover:not(:disabled) {
    border-color: var(--primary-color);
    color: var(--primary-color);
  }
}

.action-button-icon {
  margin-right: var(--space-xs);
}
</style>
