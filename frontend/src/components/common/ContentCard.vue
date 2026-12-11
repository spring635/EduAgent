<template>
  <div class="content-card" :class="[`content-card--${size}`, { 'content-card--hover': hover }]">
    <div v-if="title || $slots.header" class="content-card-header">
      <slot name="header">
        <h3 class="content-card-title">{{ title }}</h3>
      </slot>
    </div>
    <div class="content-card-body">
      <slot />
    </div>
    <div v-if="$slots.footer" class="content-card-footer">
      <slot name="footer" />
    </div>
  </div>
</template>

<script setup lang="ts">
import type { CardSize } from '@/types/common'

withDefaults(defineProps<{
  /** 卡片标题 */
  title?: string
  /** 卡片尺寸 */
  size?: CardSize
  /** 是否开启 hover 效果 */
  hover?: boolean
}>(), {
  size: 'md',
})
</script>

<style scoped lang="scss">
.content-card {
  background: rgba(255, 255, 255, 0.96);
  border: 1px solid rgba(221, 231, 248, 0.92);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-user-card);
  overflow: hidden;
}

.content-card--sm { padding: 16px; }
.content-card--md { padding: var(--space-md); }
.content-card--lg { padding: var(--space-lg); }

.content-card--hover {
  transition: box-shadow 0.2s ease, transform 0.2s ease;

  &:hover {
    box-shadow: var(--shadow-dialog);
    transform: translateY(-2px);
  }
}

.content-card-header {
  margin-bottom: var(--space-md);
  padding-bottom: var(--space-sm);
  border-bottom: 1px solid var(--border-light);
}

.content-card-title {
  font-size: 18px;
  font-weight: 600;
  color: var(--text-primary);
}

.content-card-body {
  /* 内容区由 slot 填充 */
}

.content-card-footer {
  margin-top: var(--space-md);
  padding-top: var(--space-sm);
  border-top: 1px solid var(--border-light);
}
</style>
