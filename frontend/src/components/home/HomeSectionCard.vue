<template>
  <section class="home-section-card">
    <header class="home-section-card__header">
      <div class="home-section-card__title-wrap">
        <span class="home-section-card__icon" :class="`home-section-card__icon--${tone}`">
          <el-icon><component :is="icon" /></el-icon>
        </span>
        <div>
          <h2 class="home-section-card__title">{{ title }}</h2>
          <p v-if="subtitle" class="home-section-card__subtitle">{{ subtitle }}</p>
        </div>
      </div>
      <slot name="extra">
        <button v-if="actionText" type="button" class="home-section-card__action" @click="$emit('action')">
          {{ actionText }}
          <el-icon><ArrowRight /></el-icon>
        </button>
      </slot>
    </header>
    <div class="home-section-card__body">
      <slot />
    </div>
  </section>
</template>

<script setup lang="ts">
import type { Component } from 'vue'
import { ArrowRight } from '@element-plus/icons-vue'

withDefaults(defineProps<{
  title: string
  subtitle?: string
  icon: Component
  actionText?: string
  tone?: 'blue' | 'cyan' | 'green' | 'violet'
}>(), {
  tone: 'blue',
})

defineEmits<{
  action: []
}>()
</script>

<style scoped lang="scss">
.home-section-card {
  display: flex;
  flex-direction: column;
  min-height: 100%;
  padding: 21px 28px;
  background: rgba(255, 255, 255, 0.94);
  border: 1px solid rgba(218, 228, 247, 0.78);
  border-radius: 18px;
  box-shadow: 0 18px 44px rgba(45, 99, 181, 0.1);
}

.home-section-card__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 17px;
}

.home-section-card__title-wrap {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: 12px;
}

.home-section-card__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  flex: 0 0 22px;
  border-radius: 6px;
  color: #fff;
  font-size: 15px;
  box-shadow: 0 8px 18px rgba(34, 110, 241, 0.22);
}

.home-section-card__icon--blue {
  background: linear-gradient(135deg, #2e7cff 0%, #1667f2 100%);
}

.home-section-card__icon--cyan {
  background: linear-gradient(135deg, #20d3c1 0%, #14a7dd 100%);
}

.home-section-card__icon--green {
  background: linear-gradient(135deg, #21d4a4 0%, #17a672 100%);
}

.home-section-card__icon--violet {
  background: linear-gradient(135deg, #7a7dff 0%, #3769ff 100%);
}

.home-section-card__title {
  margin: 0;
  color: #06194a;
  font-size: 22px;
  font-weight: 800;
  line-height: 1.25;
}

.home-section-card__subtitle {
  margin-top: 3px;
  color: #8a94ad;
  font-size: 13px;
  line-height: 1.4;
}

.home-section-card__action {
  display: inline-flex;
  align-items: center;
  flex: 0 0 auto;
  gap: 5px;
  color: #1769f4;
  font-size: 14px;
  font-weight: 700;
  line-height: 1;
  transition: color 0.2s ease, transform 0.2s ease;

  &:hover {
    color: #0a4ecb;
    transform: translateX(2px);
  }
}

.home-section-card__body {
  flex: 1;
  min-height: 0;
}

@media (max-width: 640px) {
  .home-section-card {
    padding: 20px;
    border-radius: 16px;
  }

  .home-section-card__header {
    align-items: flex-start;
    margin-bottom: 18px;
  }

  .home-section-card__title {
    font-size: 20px;
  }

  .home-section-card__action {
    gap: 0;
    font-size: 0;

    .el-icon {
      font-size: 15px;
    }
  }
}
</style>
