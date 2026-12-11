<template>
  <div class="empty-state" :class="{ 'empty-state--compact': compact }">
    <div class="empty-state-icon">
      <slot name="icon">
        <svg viewBox="0 0 120 120" fill="none" xmlns="http://www.w3.org/2000/svg">
          <circle cx="60" cy="60" r="56" fill="var(--bg-light-blue)" />
          <path d="M40 50h40M40 60h30M40 70h20" stroke="var(--border-normal)" stroke-width="3" stroke-linecap="round" />
        </svg>
      </slot>
    </div>
    <h4 class="empty-state-title">{{ title }}</h4>
    <p v-if="description" class="empty-state-desc">{{ description }}</p>
    <div v-if="$slots.action" class="empty-state-action">
      <slot name="action" />
    </div>
  </div>
</template>

<script setup lang="ts">
defineProps<{
  /** 主标题 */
  title: string
  /** 描述文字 */
  description?: string
  /** 紧凑模式：用于卡片内部小面积空状态 */
  compact?: boolean
}>()
</script>

<style scoped lang="scss">
.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: var(--space-xl) var(--space-md);
  text-align: center;
}

.empty-state-icon {
  margin-bottom: var(--space-md);

  svg {
    width: 120px;
    height: 120px;
  }
}

.empty-state-title {
  font-size: 18px;
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: var(--space-xs);
}

.empty-state-desc {
  font-size: 14px;
  color: var(--text-tertiary);
  margin-bottom: var(--space-md);
}

.empty-state-action {
  margin-top: var(--space-base);
}

.empty-state--compact {
  min-height: 100%;
  padding: var(--space-md) var(--space-base);
}

.empty-state--compact .empty-state-icon {
  margin-bottom: var(--space-sm);

  svg {
    width: 56px;
    height: 56px;
  }
}

.empty-state--compact .empty-state-title {
  font-size: 15px;
}

.empty-state--compact .empty-state-desc {
  margin-bottom: 0;
  font-size: 12px;
}
</style>
