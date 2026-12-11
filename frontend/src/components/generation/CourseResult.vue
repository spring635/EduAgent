<template>
  <ContentCard :title="resultTitle">
    <div class="course-result">
      <!-- 课程标题和简介 -->
      <div class="course-result-header">
        <StatusTag
          class="course-result-variant"
          :label="variantLabel"
          :type="isPreview ? 'warning' : 'success'"
          size="sm"
        />
        <h2 class="course-result-title">{{ course.title }}</h2>
        <p class="course-result-desc">{{ course.description }}</p>
      </div>

      <div
        v-if="course.qualityStatus"
        class="course-result-quality"
        :class="`course-result-quality--${course.qualityStatus}`"
      >
        <div>
          <span class="course-result-quality-label">质量审核</span>
          <strong>{{ qualityStatusLabel }}</strong>
        </div>
        <StatusTag
          :label="qualityRiskLabel"
          :type="qualityStatusType"
          size="sm"
        />
      </div>
      <p v-if="course.qualityMessage" class="course-result-quality-message">
        {{ course.qualityMessage }}
      </p>

      <!-- 适合人群 -->
      <div class="course-result-section">
        <h4 class="course-result-section-title">适合人群</h4>
        <p class="course-result-section-text">{{ course.targetAudience }}</p>
      </div>

      <!-- 学习目标 -->
      <div class="course-result-section">
        <h4 class="course-result-section-title">学习目标</h4>
        <ul v-if="course.learningGoals.length > 0" class="course-result-list">
          <li v-for="(goal, index) in course.learningGoals" :key="index" class="course-result-list-item">
            {{ goal }}
          </li>
        </ul>
        <EmptyState v-else compact title="暂无学习目标" description="课程详情页将展示完整生成内容。" />
      </div>

      <!-- 章节大纲 -->
      <div class="course-result-section">
        <h4 class="course-result-section-title">章节大纲</h4>
        <div v-if="course.chapters.length > 0" class="course-chapters">
          <div v-for="(chapter, index) in course.chapters" :key="index" class="course-chapter">
            <h5 class="course-chapter-title">{{ chapter.title }}</h5>
            <ul class="course-chapter-sections">
              <li v-for="(section, sIndex) in chapter.sections" :key="sIndex">
                {{ section }}
              </li>
            </ul>
          </div>
        </div>
        <EmptyState v-else compact title="暂无章节预览" description="课程详情页将展示完整章节与内容。" />
      </div>

      <!-- 推荐资源 -->
      <div class="course-result-section">
        <h4 class="course-result-section-title">推荐资源</h4>
        <div v-if="course.resources.length > 0" class="course-resources">
          <div v-for="(resource, index) in course.resources" :key="index" class="course-resource">
            <span class="course-resource-type">{{ resource.type }}</span>
            <a :href="resource.url" target="_blank" class="course-resource-title">
              {{ resource.title }}
            </a>
          </div>
        </div>
        <EmptyState v-else compact title="暂无推荐资源" description="课程详情页将展示后端生成的资源列表。" />
      </div>

      <!-- 学习任务 -->
      <div class="course-result-section">
        <h4 class="course-result-section-title">学习任务</h4>
        <div v-if="course.tasks.length > 0" class="course-tasks">
          <div v-for="(task, index) in course.tasks" :key="index" class="course-task">
            <div class="course-task-header">
              <span class="course-task-type">
                {{ task.type === 'practice' ? '实操' : task.type === 'reading' ? '阅读' : '练习' }}
              </span>
              <span class="course-task-title">{{ task.title }}</span>
            </div>
            <p class="course-task-desc">{{ task.description }}</p>
          </div>
        </div>
        <EmptyState v-else compact title="暂无学习任务预览" description="可进入课件、实操和测试页面继续学习。" />
      </div>

      <!-- 操作按钮 -->
      <div class="course-result-actions">
        <ActionButton type="primary" :icon="Document" :disabled="!course.courseId" @click="$emit('viewCourse')">
          {{ isPreview ? '查看预览' : '查看课程' }}
        </ActionButton>
        <ActionButton
          v-if="isPreview"
          type="secondary"
          :icon="Check"
          :loading="formalGenerating"
          :disabled="!course.courseId || !course.canGenerateFull || formalGenerating"
          @click="$emit('generateFull')"
        >
          生成正式课程
        </ActionButton>
        <ActionButton
          v-if="isPreview"
          type="ghost"
          :icon="Refresh"
          :disabled="formalGenerating"
          @click="$emit('regeneratePreview')"
        >
          重新生成预览
        </ActionButton>
        <ActionButton v-if="!isPreview" type="secondary" :icon="Film" :disabled="!course.courseId || !canOpenLearningResource" @click="$emit('viewSlides')">
          查看课件
        </ActionButton>
        <ActionButton v-if="!isPreview" type="ghost" :icon="EditPen" :disabled="!course.courseId || !canOpenLearningResource" @click="$emit('viewPractice')">
          查看实操
        </ActionButton>
      </div>
    </div>
  </ContentCard>
</template>

<script setup lang="ts">
import { Check, Document, Film, EditPen, Refresh } from '@element-plus/icons-vue'
import { computed } from 'vue'
import { ContentCard, ActionButton, EmptyState, StatusTag } from '@/components/common'
import type { CourseResult } from '@/types/generation'
import type { StatusType } from '@/types/common'

const props = defineProps<{
  course: CourseResult
  formalGenerating?: boolean
}>()

defineEmits<{
  viewCourse: []
  viewSlides: []
  viewPractice: []
  generateFull: []
  regeneratePreview: []
}>()

const qualityStatusLabelMap: Record<string, string> = {
  passed: '已通过',
  warning: '有风险',
  rejected: '未通过，不建议直接学习',
  preview_ready: '预览可生成正式课程',
  preview_warning: '预览有风险',
  preview_failed: '预览未就绪',
}

const qualityRiskLabelMap: Record<string, string> = {
  low: '低风险',
  medium: '中风险',
  high: '高风险',
}

const qualityStatusLabel = computed(
  () => qualityStatusLabelMap[String(props.course.qualityStatus || '')] ?? '待审核',
)
const qualityRiskLabel = computed(
  () => qualityRiskLabelMap[String(props.course.qualityRiskLevel || '')] ?? '风险待确认',
)
const qualityStatusType = computed<StatusType>(() => {
  const status = String(props.course.qualityStatus || '')
  if (status === 'rejected' || status === 'preview_failed') return 'danger'
  if (status === 'warning' || status === 'preview_warning') return 'warning'
  return 'success'
})
const isPreview = computed(() => props.course.isPreview || props.course.courseVariant === 'preview')
const isPersonal = computed(() => props.course.courseVariant === 'personal')
const resultTitle = computed(() => {
  if (isPreview.value) return '课程预览已生成'
  if (isPersonal.value) return '个人学习课程已生成'
  return '正式课程生成结果'
})
const variantLabel = computed(() => {
  if (isPreview.value) return '预览版'
  if (isPersonal.value) return '个人学习课程'
  return '正式课程'
})
const canOpenLearningResource = computed(() => props.course.canStartLearning !== false)
</script>

<style scoped lang="scss">
.course-result {
  padding: var(--space-sm) 0;
}

.course-result-header {
  margin-bottom: var(--space-md);
  padding-bottom: var(--space-md);
  border-bottom: 1px solid var(--border-light);
}

.course-result-variant {
  margin-bottom: var(--space-xs);
}

.course-result-title {
  font-size: 24px;
  font-weight: 700;
  color: var(--text-primary);
  margin-bottom: var(--space-sm);
}

.course-result-desc {
  font-size: 16px;
  color: var(--text-secondary);
  line-height: 1.6;
}

.course-result-section {
  margin-bottom: var(--space-lg);
}

.course-result-quality {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-base);
  margin-bottom: var(--space-md);
  padding: var(--space-base) var(--space-md);
  border-radius: var(--radius-base);
  border: 1px solid var(--border-light);
  background: var(--bg-subtle);
}

.course-result-quality--rejected {
  background: #fef2f2;
  border-color: #fecaca;
}

.course-result-quality--warning {
  background: #fff7ed;
  border-color: #fed7aa;
}

.course-result-quality--passed {
  background: #f0fdf4;
  border-color: #bbf7d0;
}

.course-result-quality-label {
  display: block;
  margin-bottom: 4px;
  font-size: 12px;
  color: var(--text-tertiary);
}

.course-result-quality strong {
  font-size: 14px;
  color: var(--text-primary);
}

.course-result-quality-message {
  margin: calc(var(--space-sm) * -1) 0 var(--space-md);
  font-size: 13px;
  line-height: 1.6;
  color: var(--text-secondary);
}

.course-result-section-title {
  font-size: 18px;
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: var(--space-base);
}

.course-result-section-text {
  font-size: 14px;
  color: var(--text-secondary);
  line-height: 1.6;
}

.course-result-list {
  list-style: none;
  padding: 0;
}

.course-result-list-item {
  position: relative;
  padding-left: 20px;
  font-size: 14px;
  color: var(--text-secondary);
  line-height: 1.8;

  &::before {
    content: '';
    position: absolute;
    left: 0;
    top: 8px;
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--primary-color);
  }
}

.course-chapters {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: var(--space-base);
}

.course-chapter {
  padding: var(--space-base);
  background: var(--bg-subtle);
  border-radius: var(--radius-base);
}

.course-chapter-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: var(--space-xs);
}

.course-chapter-sections {
  list-style: none;
  padding: 0;
  margin: 0;
}

.course-chapter-sections li {
  font-size: 13px;
  color: var(--text-secondary);
  padding: 2px 0;
  padding-left: 12px;
  position: relative;

  &::before {
    content: '·';
    position: absolute;
    left: 0;
    color: var(--text-tertiary);
  }
}

.course-resources {
  display: flex;
  flex-direction: column;
  gap: var(--space-base);
}

.course-resource {
  display: flex;
  align-items: center;
  gap: var(--space-base);
  padding: var(--space-base) var(--space-md);
  background: var(--bg-subtle);
  border-radius: var(--radius-base);
}

.course-resource-type {
  padding: 2px 8px;
  background: var(--bg-light-blue);
  color: var(--primary-color);
  border-radius: var(--radius-pill);
  font-size: 12px;
  font-weight: 500;
  flex-shrink: 0;
}

.course-resource-title {
  font-size: 14px;
  color: var(--primary-color);
  text-decoration: none;

  &:hover {
    text-decoration: underline;
  }
}

.course-tasks {
  display: flex;
  flex-direction: column;
  gap: var(--space-base);
}

.course-task {
  padding: var(--space-base) var(--space-md);
  background: var(--bg-subtle);
  border-radius: var(--radius-base);
  border-left: 3px solid var(--secondary-color);
}

.course-task-header {
  display: flex;
  align-items: center;
  gap: var(--space-base);
  margin-bottom: var(--space-xs);
}

.course-task-type {
  padding: 2px 8px;
  background: #f0e6ff;
  color: var(--secondary-color);
  border-radius: var(--radius-pill);
  font-size: 12px;
  font-weight: 500;
  flex-shrink: 0;
}

.course-task-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
}

.course-task-desc {
  font-size: 13px;
  color: var(--text-secondary);
  line-height: 1.5;
  margin: 0;
}

.course-result-actions {
  display: flex;
  gap: var(--space-base);
  padding-top: var(--space-md);
  border-top: 1px solid var(--border-light);
}
</style>
