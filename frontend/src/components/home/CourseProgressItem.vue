<template>
  <button
    type="button"
    class="course-progress-item"
    :class="{ 'course-progress-item--active': active }"
    @click="$emit('select')"
  >
    <span class="course-progress-item__thumb" :class="`course-progress-item__thumb--${variant}`">
      <span class="course-progress-item__thumb-mark">{{ mark }}</span>
    </span>

    <span class="course-progress-item__content">
      <span class="course-progress-item__title">{{ title }}</span>
      <span class="course-progress-item__meta">{{ meta }}</span>
      <span class="course-progress-item__bar" aria-hidden="true">
        <span class="course-progress-item__bar-fill" :style="{ width: `${Math.min(100, Math.max(0, progress))}%` }" />
      </span>
    </span>

    <el-icon v-if="showChevron" class="course-progress-item__chevron"><ArrowRight /></el-icon>
  </button>
</template>

<script setup lang="ts">
import { ArrowRight } from '@element-plus/icons-vue'

withDefaults(defineProps<{
  title: string
  progress: number
  mark: string
  meta?: string
  variant?: 'python' | 'math' | 'frontend' | 'ai'
  active?: boolean
  showChevron?: boolean
}>(), {
  meta: '',
  variant: 'ai',
  showChevron: true,
})

defineEmits<{
  select: []
}>()
</script>

<style scoped lang="scss">
.course-progress-item {
  display: grid;
  grid-template-columns: 116px minmax(0, 1fr) 18px;
  align-items: center;
  width: 100%;
  min-height: 68px;
  gap: 18px;
  color: inherit;
  text-align: left;
  border-radius: 14px;
  transition: background 0.2s ease, transform 0.2s ease;

  &:hover,
  &--active {
    background: rgba(236, 244, 255, 0.78);
  }

  &:hover {
    transform: translateX(2px);
  }
}

.course-progress-item__thumb {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 116px;
  height: 64px;
  overflow: hidden;
  border-radius: 8px;
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.18), 0 8px 18px rgba(37, 73, 144, 0.14);

  &::before,
  &::after {
    position: absolute;
    content: '';
    pointer-events: none;
  }

  &::before {
    inset: 14px 15px auto auto;
    width: 44px;
    height: 28px;
    border: 1px solid rgba(255, 255, 255, 0.36);
    border-radius: 50%;
    opacity: 0.5;
  }

  &::after {
    inset: auto 12px 13px 12px;
    height: 1px;
    background: rgba(255, 255, 255, 0.36);
  }
}

.course-progress-item__thumb--python {
  background:
    radial-gradient(circle at 34% 38%, rgba(61, 148, 255, 0.9) 0 16%, transparent 17%),
    linear-gradient(135deg, #03194d 0%, #0c3d8f 55%, #143d8e 100%);
}

.course-progress-item__thumb--math {
  background:
    radial-gradient(circle at 74% 24%, rgba(255, 255, 255, 0.2) 0 8%, transparent 9%),
    linear-gradient(135deg, #04a886 0%, #1ec7aa 48%, #0a8378 100%);
}

.course-progress-item__thumb--frontend {
  background:
    radial-gradient(circle at 78% 25%, rgba(255, 255, 255, 0.18) 0 11%, transparent 12%),
    linear-gradient(135deg, #3024a8 0%, #7b4fe8 52%, #9e64ea 100%);
}

.course-progress-item__thumb--ai {
  background: linear-gradient(135deg, #0e67dd 0%, #55a5ff 100%);
}

.course-progress-item__thumb-mark {
  position: relative;
  z-index: 1;
  color: #fff;
  font-size: 26px;
  font-weight: 900;
  line-height: 1;
  text-shadow: 0 8px 18px rgba(0, 20, 80, 0.24);
}

.course-progress-item__content {
  display: flex;
  flex-direction: column;
  min-width: 0;
  gap: 5px;
}

.course-progress-item__title {
  overflow: hidden;
  color: #071947;
  font-size: 15px;
  font-weight: 800;
  line-height: 1.35;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.course-progress-item__meta {
  color: #8b94ab;
  font-size: 13px;
  font-weight: 500;
  line-height: 1.2;
}

.course-progress-item__bar {
  display: block;
  width: 100%;
  height: 5px;
  overflow: hidden;
  border-radius: 999px;
  background: #e8eef9;
}

.course-progress-item__bar-fill {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, #1f72ff 0%, #317fff 100%);
}

.course-progress-item__chevron {
  color: #99a5ba;
  font-size: 16px;
}

@media (max-width: 520px) {
  .course-progress-item {
    grid-template-columns: 92px minmax(0, 1fr);
    gap: 12px;
  }

  .course-progress-item__thumb {
    width: 92px;
    height: 54px;
  }

  .course-progress-item__chevron {
    display: none;
  }
}
</style>
