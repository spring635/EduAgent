<template>
  <section class="course-shell-header">
    <div class="course-shell-header__hero">
      <div class="course-shell-header__summary">
        <h1>{{ title }}</h1>
        <p>{{ summary || '课程简介暂未提供' }}</p>

        <div class="course-shell-header__meta" aria-label="课程信息">
          <span>{{ difficultyLabel || '难度未提供' }}</span>
          <span v-if="chapterCount > 0">{{ chapterCount }}章</span>
          <span v-if="isPreview">预览版</span>
        </div>

        <div class="course-shell-header__progress">
          <div class="course-shell-header__progress-copy">
            <span>学习进度：</span>
            <strong v-if="chapterCount > 0">{{ currentChapter }}/{{ chapterCount }}</strong>
            <strong v-else>{{ normalizedProgress }}%</strong>
            <span v-if="chapterCount > 0">章</span>
          </div>
          <div
            class="course-shell-header__track"
            role="progressbar"
            :aria-valuenow="normalizedProgress"
            aria-valuemin="0"
            aria-valuemax="100"
          >
            <span :style="{ width: `${normalizedProgress}%` }" />
          </div>
        </div>
      </div>

      <div class="course-shell-header__actions">
        <slot name="actions" />
      </div>
    </div>

    <nav class="course-shell-header__tabs" aria-label="课程详情导航">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        type="button"
        :class="{ 'course-shell-header__tab--active': activeTab === tab.key }"
        :data-testid="`course-tab-${tab.key}`"
        @click="$emit('tab-change', tab.key)"
      >
        {{ tab.label }}
      </button>
    </nav>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'

export type CourseShellTab = 'overview' | 'path' | 'resources' | 'quality'

defineEmits<{
  'tab-change': [tab: CourseShellTab]
}>()

const props = defineProps<{
  title: string
  summary: string
  difficultyLabel: string
  chapterCount: number
  currentChapter: number
  progress: number
  activeTab: CourseShellTab
  isPreview?: boolean
}>()

const tabs: Array<{ key: CourseShellTab; label: string }> = [
  { key: 'overview', label: '课程概览' },
  { key: 'path', label: '学习路径' },
  { key: 'resources', label: '课程资源' },
  { key: 'quality', label: '质量与来源' },
]

const normalizedProgress = computed(() => Math.min(100, Math.max(0, Math.round(props.progress))))
</script>

<style scoped lang="scss">
.course-shell-header {
  width: 100%;
}

.course-shell-header__hero {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 40px;
  min-height: 186px;
  padding: 29px 0 26px;
}

.course-shell-header__summary {
  min-width: 0;
  flex: 1;
}

.course-shell-header h1 {
  margin: 0;
  color: var(--ea-text-primary);
  font-size: 34px;
  font-weight: 700;
  line-height: 1.25;
  letter-spacing: -0.5px;
}

.course-shell-header__summary > p {
  margin: 10px 0 0;
  color: var(--ea-text-secondary);
  font-size: 15px;
  line-height: 1.6;
}

.course-shell-header__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
}

.course-shell-header__meta span {
  display: inline-flex;
  align-items: center;
  min-height: 24px;
  padding: 2px 10px;
  color: #64748b;
  font-size: 12px;
  border-radius: 6px;
  background: #f3f5f7;
}

.course-shell-header__progress {
  width: min(600px, 100%);
  margin-top: 14px;
}

.course-shell-header__progress-copy {
  display: flex;
  align-items: baseline;
  gap: 5px;
  margin-bottom: 10px;
  color: var(--ea-text-primary);
  font-size: 14px;
}

.course-shell-header__progress-copy strong {
  color: var(--ea-primary);
  font-weight: 700;
}

.course-shell-header__track {
  height: 8px;
  overflow: hidden;
  border-radius: 999px;
  background: var(--ea-progress-track);
}

.course-shell-header__track span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--ea-primary);
  transition: width 0.2s ease;
}

.course-shell-header__actions {
  display: flex;
  position: relative;
  top: 32px;
  min-width: 155px;
  flex-direction: column;
  align-items: stretch;
  gap: 10px;
}

.course-shell-header__tabs {
  display: flex;
  align-items: stretch;
  gap: 10px;
  min-height: 64px;
  padding: 0 20px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
  background: #fff;
}

.course-shell-header__tabs button {
  position: relative;
  min-width: 108px;
  padding: 0 18px;
  color: var(--ea-text-secondary);
  font-size: 15px;
  font-weight: 500;
}

.course-shell-header__tabs button::after {
  position: absolute;
  right: 14px;
  bottom: -1px;
  left: 14px;
  height: 2px;
  background: var(--ea-primary);
  content: '';
  opacity: 0;
}

.course-shell-header__tabs button:hover,
.course-shell-header__tab--active {
  color: var(--ea-primary) !important;
}

.course-shell-header__tab--active::after {
  opacity: 1 !important;
}

@media (max-width: 760px) {
  .course-shell-header__hero {
    align-items: stretch;
    flex-direction: column;
    gap: 22px;
  }

  .course-shell-header__actions {
    top: 0;
    min-width: 0;
  }

  .course-shell-header__tabs {
    overflow-x: auto;
    padding: 0 8px;
  }

  .course-shell-header__tabs button {
    min-width: 100px;
    padding: 0 12px;
  }
}
</style>
