<template>
  <div class="course-practice-page">
    <header class="practice-topbar">
      <button type="button" class="practice-topbar__back" @click="handleBackToCourse">
        <el-icon><Back /></el-icon>
        <span>返回课程</span>
      </button>

      <div class="practice-topbar__course">
        <strong>{{ courseTitle }}</strong>
        <span>{{ guide?.title || '课程配套实操' }}</span>
      </div>

      <div class="practice-progress-control">
        <button
          type="button"
          data-testid="toggle-practice-progress"
          :aria-expanded="progressOpen"
          @click="progressOpen = !progressOpen"
        >
          <el-icon><PieChart /></el-icon>
          <span>学习进度</span>
        </button>
        <div v-if="progressOpen" class="practice-progress-popover" role="status">
          <strong>{{ submissionStatusLabel }}</strong>
          <span>仅反映当前实操提交状态</span>
        </div>
      </div>
    </header>

    <div v-if="loading" class="practice-state">
      <el-skeleton :rows="12" animated />
    </div>

    <div v-else-if="errorMessage" class="practice-state practice-state--message">
      <EmptyState title="实操指南加载失败" :description="errorMessage">
        <template #action>
          <button type="button" class="practice-primary-button" @click="loadPracticeGuide(routeCourseId)">
            重新加载
          </button>
        </template>
      </EmptyState>
    </div>

    <div v-else-if="hasGuide" class="practice-workspace">
      <div
        v-if="showsAuditNotice"
        class="practice-audit-notice"
        :class="{ 'practice-audit-notice--blocked': isResourceBlocked }"
        :role="isResourceBlocked ? 'alert' : 'status'"
      >
        <strong>{{ auditTitle }}</strong>
        <span>{{ auditMessage }}</span>
      </div>
      <GenerationSourceNotice
        v-if="coursePackage?.generation_source?.content_source"
        :summary="coursePackage.generation_source"
        visibility="user-safe"
      />
      <div class="practice-shell">
        <main class="practice-content">
          <div class="practice-heading">
            <h1>实操练习</h1>
            <h2>{{ guide?.title }}</h2>
          </div>

          <section
            v-for="(section, index) in practiceSections"
            :key="section.key"
            class="practice-section"
          >
            <header>
              <el-icon><component :is="section.icon" /></el-icon>
              <h3>{{ index + 1 }}. {{ section.title }}</h3>
            </header>

            <p v-if="section.description">{{ section.description }}</p>

            <div v-if="section.tags?.length" class="practice-tags">
              <span v-for="item in section.tags" :key="item">{{ item }}</span>
            </div>

            <ol v-if="section.orderedItems?.length" class="practice-ordered-list practice-steps">
              <li v-for="item in section.orderedItems" :key="item">{{ item }}</li>
            </ol>

            <ul v-if="section.items?.length" class="practice-list">
              <li v-for="item in section.items" :key="item">{{ item }}</li>
            </ul>

            <div v-if="section.tasks?.length" class="practice-task-list">
              <article v-for="task in section.tasks" :key="task.id">
                <strong>{{ task.title }}</strong>
                <p>{{ task.description }}</p>
                <ul v-if="task.deliverables?.length">
                  <li v-for="item in task.deliverables" :key="item">{{ item }}</li>
                </ul>
              </article>
            </div>
          </section>

          <section class="practice-submission">
            <header>
              <el-icon><EditPen /></el-icon>
              <div>
                <h3>提交说明</h3>
                <p>记录实现结果、关键步骤或遇到的问题；该内容将随保存或提交同步。</p>
              </div>
            </header>
            <textarea
              v-model="submissionText"
              data-testid="practice-submission"
              maxlength="5000"
              placeholder="输入你的实操结果与说明…"
            />
            <span>{{ submissionText.length }} / 5000</span>
          </section>
        </main>

        <aside class="practice-summary" aria-label="当前任务摘要">
          <header>
            <el-icon><Tickets /></el-icon>
            <strong>当前任务</strong>
          </header>

          <div class="practice-summary__item">
            <el-icon><Clock /></el-icon>
            <div>
              <strong>预计时间</strong>
              <span>未提供</span>
            </div>
          </div>

          <div class="practice-summary__item">
            <el-icon><CircleCheck /></el-icon>
            <div>
              <strong>完成要求</strong>
              <span>{{ completionRequirement }}</span>
            </div>
          </div>

          <div class="practice-summary__item">
            <el-icon><Reading /></el-icon>
            <div>
              <strong>所属内容</strong>
              <span>课程配套实操</span>
            </div>
          </div>
        </aside>
      </div>
    </div>

    <div v-else class="practice-state practice-state--message">
      <EmptyState
        title="暂无实操指南"
        description="当前课程还没有可展示的实操任务。"
      >
        <template #action>
          <button type="button" class="practice-secondary-button" @click="handleBackToCourse">
            返回课程
          </button>
        </template>
      </EmptyState>
    </div>

    <footer v-if="hasGuide && !loading && !errorMessage" class="practice-actionbar">
      <div>
        <p v-if="actionErrorMessage" role="alert">{{ actionErrorMessage }}</p>
        <button
          type="button"
          class="practice-secondary-button"
          data-testid="save-practice"
          :disabled="actionInFlight !== null || !canSubmitGuide || isResourceBlocked"
          @click="handlePracticeAction('in_progress')"
        >
          {{ actionInFlight === 'in_progress' ? '保存中…' : '保存进度' }}
        </button>
        <button
          type="button"
          class="practice-primary-button"
          data-testid="submit-practice"
          :disabled="actionInFlight !== null || !canSubmitGuide || isResourceBlocked"
          @click="handlePracticeAction('completed')"
        >
          {{ actionInFlight === 'completed' ? '提交中…' : '提交实操' }}
        </button>
      </div>
    </footer>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  Aim,
  Back,
  CircleCheck,
  Clock,
  DocumentChecked,
  EditPen,
  List,
  PieChart,
  Reading,
  Tickets,
  Warning,
} from '@element-plus/icons-vue'
import EmptyState from '@/components/common/EmptyState.vue'
import GenerationSourceNotice from '@/components/common/GenerationSourceNotice.vue'
import { courseApi } from '@/api/course'
import { learningApi } from '@/api/learning'
import { coursePracticeVisualFixture } from '@/data/course-page-fixtures'
import { useUserStore } from '@/stores/user'
import { promptLoginRequired } from '@/utils/login-required'
import { resolveVisualFixture } from '@/utils/visual-fixture'
import type { Component } from 'vue'
import type {
  CoursePackage,
  PracticeGuide,
  PracticeTaskView,
  RagCommonError,
  RagPracticeStep,
} from '@/api/course'
import type { PracticeCompletionStatus } from '@/api/learning'

interface PracticeSection {
  key: string
  title: string
  icon: Component
  description?: string
  tags?: string[]
  orderedItems?: string[]
  items?: string[]
  tasks?: PracticeTaskView[]
}

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const routeCourseId = computed(() => Number(route.params.courseId))
const visualFixture = computed(() => resolveVisualFixture(route.query?.__visual))

const coursePackage = ref<CoursePackage | null>(null)
const guide = ref<PracticeGuide | null>(null)
const loading = ref(false)
const errorMessage = ref('')
const actionErrorMessage = ref('')
const actionInFlight = ref<PracticeCompletionStatus | null>(null)
const completionStatus = ref<PracticeCompletionStatus>('not_started')
const submissionText = ref('')
const progressOpen = ref(false)
let requestSeq = 0

const courseTitle = computed(() => (
  coursePackage.value?.view?.basicInfo?.title
  || coursePackage.value?.title
  || '课程实操'
))
const hasGuide = computed(() => {
  if (!guide.value) return false
  return Boolean(
    guide.value.title
      || guide.value.objective
      || guide.value.steps.length > 0
      || guide.value.prerequisites.length > 0
      || guide.value.acceptance_criteria.length > 0
      || guide.value.common_errors.length > 0
      || guide.value.tasks?.length,
  )
})
const canSubmitGuide = computed(() => typeof guide.value?.practice_guide_id === 'number')
const qualityStatus = computed(() => coursePackage.value?.quality_status ?? coursePackage.value?.review_status)
const isResourceBlocked = computed(() => (
  qualityStatus.value === 'rejected' || coursePackage.value?.can_start_learning === false
))
const showsAuditNotice = computed(() => (
  isResourceBlocked.value || qualityStatus.value === 'warning' || String(qualityStatus.value).startsWith('preview_')
))
const auditTitle = computed(() => {
  if (qualityStatus.value === 'rejected') return '审核未通过'
  if (String(qualityStatus.value).startsWith('preview_')) return '课程预览版'
  if (isResourceBlocked.value) return '当前暂不可提交'
  return '审核提示'
})
const auditMessage = computed(() => (
  coursePackage.value?.quality_message
  || (isResourceBlocked.value ? '该实操资源未通过质量审核，当前仅可查看。' : '该实操资源包含需要留意的审核风险。')
))
const submissionStatusLabel = computed(() => {
  if (completionStatus.value === 'completed') return '已完成'
  if (completionStatus.value === 'in_progress') return '已保存'
  return '尚未提交'
})
const completionRequirement = computed(() => {
  const items = guide.value?.acceptance_criteria ?? []
  if (!items.length) return '以课程实操指南为准'
  return items
    .slice(0, 2)
    .map((item) => item.replace(/[。；;]+$/u, ''))
    .join('；')
})
const practiceSections = computed<PracticeSection[]>(() => {
  if (!guide.value) return []
  const sections: PracticeSection[] = []

  if (guide.value.objective) {
    sections.push({
      key: 'objective',
      title: '练习目标',
      icon: Aim,
      description: guide.value.objective,
    })
  }
  if (guide.value.tasks?.length) {
    sections.push({
      key: 'tasks',
      title: '任务内容',
      icon: DocumentChecked,
      tasks: guide.value.tasks,
    })
  }
  if (guide.value.prerequisites.length) {
    sections.push({
      key: 'prerequisites',
      title: '前置准备',
      icon: DocumentChecked,
      tags: guide.value.prerequisites,
    })
  }
  if (guide.value.steps.length) {
    sections.push({
      key: 'steps',
      title: '步骤要求',
      icon: List,
      orderedItems: guide.value.steps.map(formatPracticeStep),
    })
  }
  if (guide.value.acceptance_criteria.length) {
    sections.push({
      key: 'acceptance',
      title: '验收标准',
      icon: CircleCheck,
      items: guide.value.acceptance_criteria,
    })
  }
  if (guide.value.expected_deliverables?.length) {
    sections.push({
      key: 'deliverables',
      title: '预期交付物',
      icon: DocumentChecked,
      items: guide.value.expected_deliverables,
    })
  }
  if (guide.value.validation_criteria?.length) {
    sections.push({
      key: 'validation',
      title: '验证标准',
      icon: CircleCheck,
      items: guide.value.validation_criteria,
    })
  }
  if (guide.value.common_errors.length) {
    sections.push({
      key: 'errors',
      title: '常见问题',
      icon: Warning,
      items: guide.value.common_errors.map(formatCommonError),
    })
  }
  if (guide.value.troubleshooting?.length) {
    sections.push({
      key: 'troubleshooting',
      title: '故障排查',
      icon: Warning,
      items: guide.value.troubleshooting.map(formatTroubleshooting),
    })
  }
  if (guide.value.knowledge_tags?.length) {
    sections.push({
      key: 'knowledge-tags',
      title: '知识点',
      icon: Reading,
      tags: guide.value.knowledge_tags,
    })
  }

  return sections
})

function formatPracticeStep(step: string | RagPracticeStep) {
  if (typeof step === 'string') return step
  const observation = step.expected_observation
    ? `（预期：${step.expected_observation}）`
    : ''
  return `${step.title}：${step.instruction}${observation}`
}

function formatCommonError(error: string | RagCommonError) {
  if (typeof error === 'string') return error
  return `${error.symptom}：${error.likely_cause}`
}

function formatTroubleshooting(item: NonNullable<PracticeGuide['troubleshooting']>[number]) {
  return `${item.check}：${item.action}（预期：${item.expected_result}）`
}

watch(
  routeCourseId,
  (courseId) => {
    void loadPracticeGuide(courseId)
  },
  { immediate: true },
)

async function loadPracticeGuide(courseId: number) {
  const requestId = ++requestSeq
  guide.value = null
  coursePackage.value = null
  errorMessage.value = ''
  actionErrorMessage.value = ''
  completionStatus.value = 'not_started'
  submissionText.value = ''

  if (!Number.isFinite(courseId) || courseId <= 0) {
    errorMessage.value = '课程参数无效，请返回我的课程重新选择。'
    loading.value = false
    return
  }

  loading.value = true
  try {
    if (visualFixture.value === 'course-practice') {
      guide.value = coursePracticeVisualFixture.guide
      coursePackage.value = coursePracticeVisualFixture.coursePackage
      return
    }

    const [guideResult, courseResult] = await Promise.all([
      courseApi.getPracticeGuide(courseId),
      courseApi.getCoursePackage(courseId).catch(() => null),
    ])
    if (requestId !== requestSeq) return
    guide.value = guideResult
    coursePackage.value = courseResult
  } catch {
    if (requestId !== requestSeq) return
    errorMessage.value = '实操指南加载失败，请稍后重试。'
  } finally {
    if (requestId === requestSeq) loading.value = false
  }
}

async function handlePracticeAction(nextStatus: Extract<PracticeCompletionStatus, 'in_progress' | 'completed'>) {
  if (actionInFlight.value) return
  if (isResourceBlocked.value) {
    ElMessage.warning('该实操资源未通过质量审核，当前仅可查看。')
    return
  }
  if (visualFixture.value !== 'course-practice' && !userStore.ensureValidSession()) {
    await promptLoginRequired(router, route, { message: '保存实操进度需要登录后才能使用。' })
    return
  }

  const courseId = routeCourseId.value
  const practiceGuideId = guide.value?.practice_guide_id
  if (!Number.isFinite(courseId) || courseId <= 0 || typeof practiceGuideId !== 'number') {
    ElMessage.error('当前实操任务暂不可提交，请重新加载课程。')
    return
  }

  actionInFlight.value = nextStatus
  actionErrorMessage.value = ''
  try {
    if (visualFixture.value !== 'course-practice') {
      await learningApi.submitPractice({
        course_id: courseId,
        practice_guide_id: practiceGuideId,
        completion_status: nextStatus,
        submission_text: submissionText.value.trim() || undefined,
      })
    }
    completionStatus.value = nextStatus
    ElMessage.success(nextStatus === 'completed' ? '实操练习已提交' : '实操进度已保存')
  } catch {
    actionErrorMessage.value = '实操进度暂未保存，请稍后重试。'
    ElMessage.error(actionErrorMessage.value)
  } finally {
    actionInFlight.value = null
  }
}

function handleBackToCourse() {
  router.push(`/courses/${routeCourseId.value}`)
}
</script>

<style scoped lang="scss">
.course-practice-page {
  display: flex;
  height: 100%;
  min-height: 0;
  flex-direction: column;
  color: var(--ea-text-primary);
  background: #fff;
}

.practice-topbar {
  position: relative;
  z-index: 5;
  display: grid;
  min-height: 82px;
  flex: 0 0 82px;
  grid-template-columns: 1fr auto 1fr;
  align-items: center;
  padding: 0 46px;
  border-bottom: 1px solid var(--ea-border-color);
  background: rgba(255, 255, 255, 0.98);
}

.practice-topbar button {
  border: 0;
  background: transparent;
  color: var(--ea-text-primary);
  font: inherit;
  cursor: pointer;
}

.practice-topbar__back,
.practice-progress-control > button {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  min-height: 42px;
  padding: 0;
  font-size: 15px;
}

.practice-topbar__back {
  justify-self: start;
}

.practice-topbar__back .el-icon {
  font-size: 20px;
}

.practice-topbar__course {
  display: flex;
  min-width: 280px;
  flex-direction: column;
  align-items: center;
  gap: 7px;
  text-align: center;
}

.practice-topbar__course strong {
  max-width: 480px;
  overflow: hidden;
  font-size: 18px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.practice-topbar__course span {
  max-width: 480px;
  overflow: hidden;
  color: var(--ea-text-secondary);
  font-size: 14px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.practice-progress-control {
  position: relative;
  justify-self: end;
}

.practice-progress-control > button .el-icon {
  color: var(--ea-primary);
  font-size: 19px;
}

.practice-progress-popover {
  position: absolute;
  top: calc(100% + 10px);
  right: 0;
  z-index: 10;
  display: flex;
  width: 230px;
  flex-direction: column;
  gap: 6px;
  padding: 16px 18px;
  border: 1px solid var(--ea-border-color);
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 10px 28px rgba(31, 50, 89, 0.12);
}

.practice-progress-popover strong {
  color: var(--ea-primary);
  font-size: 17px;
}

.practice-progress-popover span {
  color: var(--ea-text-secondary);
  font-size: 12px;
}

.practice-state {
  width: min(1180px, calc(100% - 64px));
  flex: 1;
  margin: 44px auto;
}

.practice-state--message {
  display: grid;
  place-items: center;
}

.practice-workspace {
  min-height: 0;
  flex: 1;
  overflow: auto;
}

.practice-audit-notice,
.practice-workspace > :deep(.generation-source-notice) {
  width: min(1348px, calc(100% - 96px));
  margin: 18px auto 0;
}

.practice-audit-notice {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  padding: 14px 18px;
  color: var(--ea-text-secondary);
  border: 1px solid #f3c969;
  border-radius: 8px;
  background: #fffaf0;
}

.practice-audit-notice strong { color: #b46b05; }
.practice-audit-notice--blocked { border-color: #f2a7a7; background: #fff6f6; }
.practice-audit-notice--blocked strong { color: #b42318; }

.practice-shell {
  display: grid;
  width: min(1348px, calc(100% - 96px));
  grid-template-columns: minmax(0, 1fr) 378px;
  gap: 44px;
  margin: 0 auto;
  padding: 36px 0 48px;
}

.practice-content {
  min-width: 0;
}

.practice-heading {
  padding-bottom: 20px;
  border-bottom: 1px solid var(--ea-border-color);
}

.practice-heading h1,
.practice-heading h2,
.practice-section h3,
.practice-submission h3 {
  margin: 0;
}

.practice-heading h1 {
  font-size: 30px;
  line-height: 1.3;
}

.practice-heading h2 {
  margin-top: 22px;
  font-size: 23px;
  line-height: 1.4;
}

.practice-section {
  padding: 22px 4px 20px;
  border-bottom: 1px solid var(--ea-border-color);
}

.practice-section > header,
.practice-submission > header {
  display: flex;
  align-items: flex-start;
  gap: 15px;
}

.practice-section > header .el-icon,
.practice-submission > header .el-icon {
  flex: 0 0 auto;
  margin-top: 2px;
  color: var(--ea-primary);
  font-size: 20px;
}

.practice-section h3,
.practice-submission h3 {
  font-size: 17px;
  line-height: 1.5;
}

.practice-section > p {
  margin: 11px 0 0 39px;
  color: var(--ea-text-secondary);
  font-size: 15px;
  line-height: 1.75;
}

.practice-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 13px 0 0 39px;
}

.practice-tags span {
  padding: 6px 12px;
  color: var(--ea-text-secondary);
  font-size: 13px;
  border-radius: 999px;
  background: #f3f6fb;
}

.practice-ordered-list,
.practice-list {
  margin: 10px 0 0 39px;
  padding-left: 22px;
  color: var(--ea-text-secondary);
  font-size: 14px;
  line-height: 1.75;
}

.practice-task-list {
  display: grid;
  gap: 10px;
  margin: 12px 0 0 39px;
}

.practice-task-list article {
  padding: 14px 16px;
  border: 1px solid var(--ea-border-color);
  border-radius: 8px;
  background: #fbfcff;
}

.practice-task-list article > p {
  margin: 6px 0 0;
  color: var(--ea-text-secondary);
  line-height: 1.65;
}

.practice-task-list ul {
  margin: 9px 0 0;
  padding-left: 20px;
  color: var(--ea-text-secondary);
}

.practice-submission {
  margin-top: 22px;
  padding: 20px;
  border: 1px solid var(--ea-border-color);
  border-radius: 10px;
  background: #fbfcff;
}

.practice-submission header p {
  margin: 4px 0 0;
  color: var(--ea-text-secondary);
  font-size: 13px;
}

.practice-submission textarea {
  width: 100%;
  min-height: 118px;
  margin-top: 16px;
  padding: 14px 16px;
  resize: vertical;
  color: var(--ea-text-primary);
  font: inherit;
  line-height: 1.6;
  border: 1px solid var(--ea-border-color);
  border-radius: 8px;
  outline: none;
  background: #fff;
  transition: border-color 0.2s, box-shadow 0.2s;
}

.practice-submission textarea:focus {
  border-color: var(--ea-primary);
  box-shadow: 0 0 0 3px rgba(20, 98, 255, 0.1);
}

.practice-submission > span {
  display: block;
  margin-top: 6px;
  color: var(--ea-text-tertiary);
  font-size: 12px;
  text-align: right;
}

.practice-summary {
  position: sticky;
  top: 36px;
  align-self: start;
  overflow: hidden;
  border: 1px solid var(--ea-border-color);
  border-radius: 10px;
  background: #fff;
}

.practice-summary > header {
  display: flex;
  align-items: center;
  gap: 14px;
  min-height: 68px;
  padding: 0 26px;
  border-bottom: 1px solid var(--ea-border-color);
}

.practice-summary > header .el-icon {
  color: var(--ea-primary);
  font-size: 21px;
}

.practice-summary > header strong {
  font-size: 19px;
}

.practice-summary__item {
  display: flex;
  gap: 17px;
  margin: 0 22px;
  padding: 25px 4px;
  border-bottom: 1px solid var(--ea-border-color);
}

.practice-summary__item:last-child {
  border-bottom: 0;
}

.practice-summary__item > .el-icon {
  flex: 0 0 auto;
  color: var(--ea-primary);
  font-size: 21px;
}

.practice-summary__item div {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 8px;
}

.practice-summary__item strong {
  font-size: 16px;
}

.practice-summary__item span {
  color: var(--ea-text-secondary);
  font-size: 14px;
  line-height: 1.55;
}

.practice-actionbar {
  position: relative;
  z-index: 4;
  display: flex;
  min-height: 90px;
  flex: 0 0 90px;
  align-items: center;
  justify-content: center;
  padding: 0 48px;
  border-top: 1px solid var(--ea-border-color);
  background: rgba(255, 255, 255, 0.98);
}

.practice-actionbar > div {
  display: flex;
  width: min(1348px, 100%);
  align-items: center;
  justify-content: flex-end;
  gap: 18px;
}

.practice-actionbar p {
  margin: 0 auto 0 0;
  color: #c2413b;
  font-size: 13px;
}

.practice-primary-button,
.practice-secondary-button {
  min-width: 146px;
  min-height: 46px;
  padding: 0 24px;
  font: inherit;
  font-size: 15px;
  font-weight: 600;
  border-radius: 7px;
  cursor: pointer;
  transition: opacity 0.2s, box-shadow 0.2s;
}

.practice-primary-button {
  color: #fff;
  border: 1px solid var(--ea-primary);
  background: var(--ea-primary);
  box-shadow: 0 4px 10px rgba(20, 98, 255, 0.18);
}

.practice-secondary-button {
  color: var(--ea-primary);
  border: 1px solid var(--ea-primary);
  background: #fff;
}

.practice-primary-button:hover,
.practice-secondary-button:hover {
  box-shadow: 0 6px 16px rgba(20, 98, 255, 0.16);
}

.practice-primary-button:disabled,
.practice-secondary-button:disabled {
  cursor: not-allowed;
  opacity: 0.5;
  box-shadow: none;
}

@media (max-width: 1080px) {
  .practice-shell {
    width: min(960px, calc(100% - 48px));
    grid-template-columns: minmax(0, 1fr) 310px;
    gap: 26px;
  }
}

@media (max-width: 820px) {
  .practice-topbar {
    min-height: 68px;
    flex-basis: 68px;
    grid-template-columns: 1fr auto;
    padding: 0 20px;
  }

  .practice-topbar__course {
    display: none;
  }

  .practice-shell {
    width: calc(100% - 36px);
    grid-template-columns: 1fr;
    padding-top: 24px;
  }

  .practice-summary {
    position: static;
    grid-row: 1;
  }

  .practice-heading h1 {
    font-size: 26px;
  }

  .practice-actionbar {
    min-height: 78px;
    flex-basis: 78px;
    padding: 0 18px;
  }

  .practice-actionbar > div {
    gap: 10px;
  }

  .practice-actionbar p {
    display: none;
  }

  .practice-primary-button,
  .practice-secondary-button {
    min-width: 0;
    flex: 1;
  }
}
</style>
