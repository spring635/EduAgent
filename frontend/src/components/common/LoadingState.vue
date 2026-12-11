<template>
  <div class="loading-state">
    <el-icon class="loading-spinner" :size="size">
      <Loading />
    </el-icon>
    <p v-if="text" class="loading-text">{{ text }}</p>
  </div>
</template>

<script setup lang="ts">
import { Loading } from '@element-plus/icons-vue'

withDefaults(defineProps<{
  /** 提示文字 */
  text?: string
  /** 图标尺寸 */
  size?: number
}>(), {
  text: '加载中...',
  size: 32,
})
</script>

<style scoped lang="scss">
.loading-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: var(--space-xl) var(--space-md);
}

.loading-spinner {
  animation: spin 1s linear infinite;
  color: var(--primary-color);
}

.loading-text {
  font-size: 14px;
  color: var(--text-tertiary);
  margin-top: var(--space-base);
}

@keyframes spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}
</style>
