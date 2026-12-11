<template>
  <ContentCard title="课程大纲" class="course-outline-card">
    <div class="course-outline-list">
      <button
        v-for="(chapter, index) in chapters"
        :key="chapter.id"
        class="course-outline-item"
        :class="{ 'course-outline-item--active': chapter.id === activeChapterId }"
        type="button"
        @click="$emit('select', chapter.id)"
      >
        <span class="course-outline-index">{{ index + 1 }}</span>
        <span class="course-outline-content">
          <span class="course-outline-title">{{ chapter.title }}</span>
          <span class="course-outline-summary">{{ chapter.summary }}</span>
          <span class="course-outline-meta">
            <StatusTag
              :label="getStatusLabel(chapter.status)"
              :type="getStatusType(chapter.status)"
              size="sm"
              dot
            />
            <span class="course-outline-duration">{{ chapter.duration }}</span>
          </span>
        </span>
      </button>
    </div>
  </ContentCard>
</template>

<script setup lang="ts">
import { ContentCard, StatusTag } from '@/components/common'
import type { ChapterStatusView, CourseChapterView } from '@/api/course'
import type { StatusType } from '@/types/common'

defineProps<{
  chapters: CourseChapterView[]
  activeChapterId: string
}>()

defineEmits<{
  select: [chapterId: string]
}>()

function getStatusLabel(status: ChapterStatusView): string {
  const statusMap: Record<ChapterStatusView, string> = {
    completed: '已完成',
    current: '学习中',
    pending: '未开始',
  }
  return statusMap[status]
}

function getStatusType(status: ChapterStatusView): StatusType {
  const statusMap: Record<ChapterStatusView, StatusType> = {
    completed: 'success',
    current: 'info',
    pending: 'default',
  }
  return statusMap[status]
}
</script>

<style scoped lang="scss">
.course-outline-card {
  height: fit-content;
}

.course-outline-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-base);
}

.course-outline-item {
  width: 100%;
  display: flex;
  align-items: flex-start;
  gap: var(--space-sm);
  padding: var(--space-sm);
  border: 1px solid var(--border-light);
  border-radius: var(--radius-md);
  background: var(--bg-card);
  text-align: left;
  cursor: pointer;
  transition: all 0.2s ease;

  &:hover {
    border-color: var(--primary-color);
    background: var(--bg-light-blue);
  }
}

.course-outline-item--active {
  border-color: var(--primary-color);
  background: linear-gradient(135deg, var(--bg-light-blue), #f6f0ff);
  box-shadow: 0 6px 16px rgba(37, 99, 235, 0.12);
}

.course-outline-index {
  width: 26px;
  height: 26px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  border-radius: 50%;
  background: var(--bg-blue-gray);
  color: var(--primary-color);
  font-size: 13px;
  font-weight: 700;
}

.course-outline-item--active .course-outline-index {
  background: var(--primary-color);
  color: var(--text-inverse);
}

.course-outline-content {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: var(--space-xs);
}

.course-outline-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
  line-height: 1.4;
}

.course-outline-summary {
  font-size: 12px;
  line-height: 1.5;
  color: var(--text-tertiary);
}

.course-outline-meta {
  display: flex;
  align-items: center;
  gap: var(--space-xs);
  flex-wrap: wrap;
}

.course-outline-duration {
  font-size: 12px;
  color: var(--text-tertiary);
}
</style>
