<template>
  <div class="page-header">
    <div class="page-header-left">
      <h2 class="page-header-title">{{ title }}</h2>
      <p v-if="subtitle" class="page-header-subtitle">{{ subtitle }}</p>
    </div>
    <div v-if="$slots.actions" class="page-header-actions">
      <slot name="actions" />
    </div>
  </div>
</template>

<script setup lang="ts">
defineProps<{
  /** 主标题 */
  title: string
  /** 副标题（可选） */
  subtitle?: string
}>()
</script>

<style scoped lang="scss">
.page-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  margin-bottom: var(--space-md);
}

.page-header-left {
  min-width: 0;
}

.page-header-title {
  font-size: 24px;
  font-weight: 600;
  color: var(--text-primary);
  line-height: 1.4;
}

.page-header-subtitle {
  font-size: 14px;
  color: var(--text-tertiary);
  margin-top: var(--space-xs);
}

.page-header-actions {
  display: flex;
  gap: var(--space-base);
  flex-shrink: 0;
}

@media (max-width: 640px) {
  .page-header {
    flex-direction: column;
    align-items: stretch;
    gap: var(--space-base);
  }

  .page-header-actions {
    width: 100%;
    flex-wrap: wrap;
  }

  .page-header-actions :deep(.action-button) {
    flex: 1 1 160px;
    min-width: 0;
  }
}
</style>
