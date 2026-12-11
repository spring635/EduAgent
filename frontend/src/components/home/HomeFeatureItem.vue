<template>
  <div class="home-feature-item">
    <span class="home-feature-item__icon" :class="`home-feature-item__icon--${tone}`">
      <el-icon><component :is="icon" /></el-icon>
    </span>
    <span class="home-feature-item__copy">
      <strong>{{ title }}</strong>
      <span>{{ description }}</span>
    </span>
  </div>
</template>

<script setup lang="ts">
import type { Component } from 'vue'

withDefaults(defineProps<{
  icon: Component
  title: string
  description: string
  tone?: 'blue' | 'cyan' | 'violet'
}>(), {
  tone: 'blue',
})
</script>

<style scoped lang="scss">
.home-feature-item {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: 14px;
}

.home-feature-item__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 42px;
  height: 42px;
  flex: 0 0 42px;
  color: #1f72ff;
  font-size: 25px;
  border-radius: 12px;
  background: #edf4ff;
}

.home-feature-item__icon--cyan {
  color: #13b7bd;
  background: #e8fbf7;
}

.home-feature-item__icon--violet {
  color: #5371ff;
  background: #eef1ff;
}

.home-feature-item__copy {
  display: flex;
  flex-direction: column;
  min-width: 0;

  strong {
    color: #071947;
    font-size: 16px;
    font-weight: 800;
    line-height: 1.28;
  }

  span {
    margin-top: 4px;
    color: #8390a7;
    font-size: 13px;
    font-weight: 600;
    line-height: 1.35;
  }
}
</style>
