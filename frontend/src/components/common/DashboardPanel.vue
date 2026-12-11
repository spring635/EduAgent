<template>
  <section class="dashboard-panel">
    <header class="dashboard-panel__header">
      <div class="dashboard-panel__title-wrap">
        <h3 class="dashboard-panel__title">{{ title }}</h3>
        <span v-if="badge" class="dashboard-panel__badge">{{ badge }}</span>
      </div>
      <button
        v-if="actionLabel"
        type="button"
        class="dashboard-panel__action"
        @click="$emit('action')"
      >
        <span>{{ actionLabel }}</span>
        <el-icon><Right /></el-icon>
      </button>
    </header>
    <div class="dashboard-panel__body">
      <slot />
    </div>
  </section>
</template>

<script setup lang="ts">
import { Right } from '@element-plus/icons-vue'

defineProps<{
  title: string
  badge?: string
  actionLabel?: string
}>()

defineEmits<{
  action: []
}>()
</script>

<style scoped lang="scss">
.dashboard-panel {
  overflow: hidden;
  padding: 20px 22px;
  border: 1px solid rgba(221, 231, 248, 0.92);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.96);
  box-shadow: var(--shadow-user-card);
}

.dashboard-panel__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 18px;
}

.dashboard-panel__title-wrap {
  display: inline-flex;
  align-items: center;
  min-width: 0;
  gap: 8px;
}

.dashboard-panel__title {
  color: #06163a;
  font-size: 20px;
  font-weight: 900;
  line-height: 1.2;
  letter-spacing: 0;
}

.dashboard-panel__badge {
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 8px;
  color: #1268f3;
  font-size: 13px;
  font-weight: 800;
  line-height: 1;
  white-space: nowrap;
  border: 1px solid #d8e8ff;
  border-radius: 6px;
  background: #eef6ff;
}

.dashboard-panel__action {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  color: #1268f3;
  font-size: 14px;
  font-weight: 800;
  line-height: 1;
  white-space: nowrap;
  transition: color 0.2s ease, transform 0.2s ease;

  &:hover {
    color: #0058f0;
    transform: translateX(1px);
  }
}

.dashboard-panel__action .el-icon {
  font-size: 14px;
}

.dashboard-panel__body {
  min-width: 0;
}

@media (max-width: 560px) {
  .dashboard-panel {
    padding: 18px;
  }

  .dashboard-panel__header {
    align-items: flex-start;
  }

  .dashboard-panel__title {
    font-size: 18px;
  }
}
</style>
