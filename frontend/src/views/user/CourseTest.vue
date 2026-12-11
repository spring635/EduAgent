<template>
  <div class="course-test-page" :class="{ 'course-test-page--result': submissionResult }">
    <header v-if="!submissionResult" class="test-toolbar">
      <button class="test-toolbar__back" type="button" @click="handleBackToCourse">
        <el-icon aria-hidden="true"><ArrowLeft /></el-icon>
        <span>返回课程</span>
      </button>

      <div class="test-toolbar__title">
        <strong>{{ courseTitle || '课程测试' }}</strong>
        <span v-if="items.length > 0">课程阶段测试 · 题目 {{ currentIndex + 1 }} / {{ items.length }}</span>
        <span v-else>课程阶段测试</span>
      </div>

      <div class="test-toolbar__progress" aria-live="polite">
        已完成 {{ answeredCount }} / {{ items.length }}
      </div>
    </header>

    <div v-if="loading" class="test-state-card" aria-label="正在加载测试题">
      <el-skeleton :rows="9" animated />
    </div>

    <div v-else-if="errorMessage" class="test-state-card test-state-card--centered">
      <el-icon class="test-state-card__icon" aria-hidden="true"><Warning /></el-icon>
      <h1>测试题加载失败</h1>
      <p>{{ errorMessage }}</p>
      <button class="test-primary-button" type="button" @click="loadTestItems(routeCourseId)">
        <el-icon aria-hidden="true"><Refresh /></el-icon>
        重新加载
      </button>
    </div>

    <template v-else-if="submissionResult">
      <main class="test-result-page">
        <section class="test-result-card" aria-labelledby="test-result-title">
          <header class="test-result-hero">
            <h1 id="test-result-title">测试完成</h1>
            <p>本次测试已提交，以下是你的得分与学习建议</p>
            <div class="test-result-score" :aria-label="`得分 ${scoreDisplay} 分，满分 100 分`">
              <span class="sr-only">得分 {{ scoreDisplay }} 分</span>
              <strong>{{ scoreDisplay }}</strong>
              <span>/ 100</span>
            </div>
          </header>

          <div class="test-result-summary">
            <section class="result-summary-card result-summary-card--performance">
              <div class="result-summary-card__title">
                <el-icon aria-hidden="true"><CircleCheckFilled /></el-icon>
                <h2>本次表现</h2>
              </div>
              <strong>正确率 {{ correctRatePercent }}%</strong>
              <p>得分与正确率来自本次真实提交结果。</p>
            </section>

            <section class="result-summary-card result-summary-card--review">
              <div class="result-summary-card__title">
                <el-icon aria-hidden="true"><Warning /></el-icon>
                <h2>建议复习</h2>
              </div>
              <strong v-if="submissionResult.weak_points.length > 0">
                {{ submissionResult.weak_points.length }} 个复习重点
              </strong>
              <p>
                {{ submissionResult.weak_points.length > 0
                  ? '系统已根据本次结果整理待巩固内容。'
                  : '本次结果未返回明确的复习重点。' }}
              </p>
            </section>
          </div>

          <section class="test-result-recommendation">
            <div class="test-result-recommendation__title">
              <el-icon aria-hidden="true"><Reading /></el-icon>
              <h2>下一步建议</h2>
            </div>
            <p>{{ submissionResult.next_recommendation || '继续巩固当前课程内容。' }}</p>
            <ul v-if="submissionResult.weak_points.length > 0" class="test-result-focus-list">
              <li v-for="point in submissionResult.weak_points" :key="point">
                <el-icon aria-hidden="true"><Reading /></el-icon>
                <span>{{ point }}</span>
              </li>
            </ul>
          </section>

          <div class="test-result-actions">
            <button
              data-testid="continue-learning"
              class="test-primary-button"
              type="button"
              @click="handleContinueLearning"
            >
              继续学习
            </button>
            <button
              data-testid="return-course-overview"
              class="test-secondary-button"
              type="button"
              @click="handleBackToCourse"
            >
              返回课程概览
            </button>
          </div>
        </section>
      </main>
      <AppFooter class="test-result-footer" />
    </template>

    <div v-else-if="currentItem" class="test-workspace">
      <main class="question-panel">
        <section v-if="assessmentTitle || showsAuditNotice" class="assessment-context">
          <h1 v-if="assessmentTitle">{{ assessmentTitle }}</h1>
          <div
            v-if="showsAuditNotice"
            class="assessment-audit-notice"
            :class="{ 'assessment-audit-notice--blocked': isResourceBlocked }"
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
        </section>
        <section class="question-panel__content" :aria-labelledby="`question-${currentItem.id}`">
          <h1 :id="`question-${currentItem.id}`">{{ currentItem.question }}</h1>

          <dl v-if="hasAssessmentMetadata(currentItem)" class="assessment-metadata">
            <div v-if="currentItem.assessment_dimension">
              <dt>测评维度</dt>
              <dd>{{ assessmentDimensionLabel(currentItem.assessment_dimension) }}</dd>
            </div>
            <div>
              <dt>难度</dt>
              <dd>{{ difficultyLabel(currentItem.difficulty) }}</dd>
            </div>
            <div v-if="currentItem.learner_segment">
              <dt>学习者类型</dt>
              <dd>{{ learnerSegmentLabel(currentItem.learner_segment) }}</dd>
            </div>
            <div v-if="currentItem.expected_capability">
              <dt>预期能力</dt>
              <dd>{{ currentItem.expected_capability }}</dd>
            </div>
          </dl>
          <div v-if="currentItem.knowledge_tags?.length" class="assessment-tags">
            <span v-for="tag in currentItem.knowledge_tags" :key="tag">{{ tag }}</span>
          </div>

          <div v-if="currentItem.options.length > 0" class="answer-options" role="radiogroup" :aria-label="currentItem.question">
            <button
              v-for="(option, optionIndex) in currentItem.options"
              :key="option"
              :data-testid="`answer-${currentItem.id}-${optionIndex}`"
              class="answer-option"
              :class="{ 'answer-option--selected': answers[currentItem.id] === option }"
              type="button"
              role="radio"
              :aria-checked="answers[currentItem.id] === option"
              :disabled="isResourceBlocked"
              @click="selectOption(currentItem.id, option)"
            >
              <span class="answer-option__letter">{{ optionLetter(optionIndex) }}</span>
              <span>{{ option }}</span>
            </button>
          </div>

          <label v-else class="text-answer">
            <span>你的答案</span>
            <textarea
              v-model="answers[currentItem.id]"
              :data-testid="`text-answer-${currentItem.id}`"
              rows="8"
              placeholder="请输入你的答案"
              :disabled="isResourceBlocked"
            />
          </label>
        </section>

        <nav class="question-actions" aria-label="题目切换">
          <button
            data-testid="previous-question"
            class="test-secondary-button"
            type="button"
            :disabled="currentIndex === 0"
            @click="goToQuestion(currentIndex - 1)"
          >
            <el-icon aria-hidden="true"><ArrowLeft /></el-icon>
            上一题
          </button>
          <button
            v-if="currentIndex < items.length - 1"
            data-testid="next-question"
            class="test-primary-button"
            type="button"
            @click="goToQuestion(currentIndex + 1)"
          >
            下一题
            <el-icon aria-hidden="true"><ArrowRight /></el-icon>
          </button>
          <button
            v-else
            data-testid="submit-test"
            class="test-primary-button"
            type="button"
            :disabled="submitting || isResourceBlocked"
            @click="handleSubmitTest"
          >
            {{ submitting ? '提交中…' : '提交测试' }}
            <el-icon v-if="!submitting" aria-hidden="true"><Check /></el-icon>
          </button>
        </nav>
      </main>

      <aside class="question-nav" aria-label="题目导航">
        <h2>题目导航</h2>
        <div class="question-nav__grid">
          <button
            v-for="(item, index) in items"
            :key="item.id"
            :data-testid="`question-nav-${index + 1}`"
            class="question-nav__item"
            :class="{
              'question-nav__item--current': currentIndex === index,
              'question-nav__item--answered': isAnswered(item.id),
            }"
            type="button"
            :aria-current="currentIndex === index ? 'step' : undefined"
            :aria-label="`前往第 ${index + 1} 题${isAnswered(item.id) ? '，已完成' : ''}`"
            @click="goToQuestion(index)"
          >
            <span>{{ index + 1 }}</span>
            <el-icon v-if="isAnswered(item.id) && currentIndex !== index" aria-hidden="true"><CircleCheckFilled /></el-icon>
          </button>
        </div>

        <div class="question-nav__legend">
          <span><el-icon class="legend-icon legend-icon--answered" aria-hidden="true"><CircleCheckFilled /></el-icon>已完成</span>
          <span><i class="legend-icon legend-icon--current" aria-hidden="true" />当前题目</span>
          <span><i class="legend-icon legend-icon--pending" aria-hidden="true" />未完成</span>
        </div>
      </aside>
    </div>

    <div v-else class="test-state-card test-state-card--centered">
      <el-icon class="test-state-card__icon" aria-hidden="true"><Document /></el-icon>
      <h1>暂无测试题</h1>
      <p>当前课程尚未提供可作答的测试内容。</p>
      <button class="test-secondary-button" type="button" @click="handleBackToCourse">返回课程</button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  ArrowLeft,
  ArrowRight,
  Check,
  CircleCheckFilled,
  Document,
  Reading,
  Refresh,
  Warning,
} from '@element-plus/icons-vue'
import { courseApi } from '@/api/course'
import { learningApi } from '@/api/learning'
import AppFooter from '@/components/layout/AppFooter.vue'
import GenerationSourceNotice from '@/components/common/GenerationSourceNotice.vue'
import { courseTestVisualFixture } from '@/data/course-page-fixtures'
import { useUserStore } from '@/stores/user'
import { promptLoginRequired } from '@/utils/login-required'
import { resolveVisualFixture } from '@/utils/visual-fixture'
import type { CoursePackage, CourseTestItem, CourseTestItemsResult } from '@/api/course'
import type { TestSubmissionResult } from '@/api/learning'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const routeCourseId = computed(() => Number(route.params.courseId))
const visualFixture = computed(() => resolveVisualFixture(route.query?.__visual))

const courseTitle = ref('')
const coursePackage = ref<CoursePackage | null>(null)
const testResource = ref<CourseTestItemsResult | null>(null)
const items = ref<CourseTestItem[]>([])
const answers = ref<Record<number, string>>({})
const currentIndex = ref(0)
const submissionResult = ref<TestSubmissionResult | null>(null)
const loading = ref(false)
const submitting = ref(false)
const errorMessage = ref('')
let requestSeq = 0

const currentItem = computed(() => items.value[currentIndex.value] ?? null)
const assessmentTitle = computed(() => testResource.value?.assessment_title?.trim() ?? '')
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
  || (isResourceBlocked.value ? '该测评资源未通过质量审核，当前仅可查看。' : '该测评资源包含需要留意的审核风险。')
))
const answeredCount = computed(() => (
  items.value.filter((item) => isAnswered(item.id)).length
))
const scoreDisplay = computed(() => {
  const score = Number(submissionResult.value?.score ?? 0)
  return Number.isInteger(score) ? score : score.toFixed(1)
})
const correctRatePercent = computed(() => Math.round(
  Number(submissionResult.value?.correct_rate ?? 0) * 100,
))

watch(
  [routeCourseId, visualFixture],
  ([courseId]) => {
    void loadTestItems(courseId)
  },
  { immediate: true },
)

async function loadTestItems(courseId: number) {
  const requestId = ++requestSeq
  courseTitle.value = ''
  coursePackage.value = null
  testResource.value = null
  items.value = []
  answers.value = {}
  currentIndex.value = 0
  submissionResult.value = null
  errorMessage.value = ''

  if (!Number.isFinite(courseId) || courseId <= 0) {
    errorMessage.value = '课程参数无效，请返回我的课程重新选择。'
    loading.value = false
    return
  }

  if (visualFixture.value === 'course-test' || visualFixture.value === 'course-test-result') {
    courseTitle.value = courseTestVisualFixture.coursePackage.title
    coursePackage.value = courseTestVisualFixture.coursePackage
    items.value = courseTestVisualFixture.items.map((item) => ({ ...item, options: [...item.options] }))
    answers.value = { ...courseTestVisualFixture.initialAnswers }
    currentIndex.value = courseTestVisualFixture.currentIndex
    if (visualFixture.value === 'course-test-result') {
      submissionResult.value = { ...courseTestVisualFixture.result, weak_points: [...courseTestVisualFixture.result.weak_points] }
    }
    loading.value = false
    return
  }

  loading.value = true
  try {
    const [testResult, packageResult] = await Promise.all([
      courseApi.getCourseTestItems(courseId),
      courseApi.getCoursePackage(courseId).catch(() => null),
    ])
    if (requestId !== requestSeq) return
    items.value = testResult.items
    testResource.value = testResult
    coursePackage.value = packageResult
    answers.value = Object.fromEntries(testResult.items.map((item) => [item.id, '']))
    courseTitle.value = packageResult?.title ?? '当前课程'
  } catch {
    if (requestId !== requestSeq) return
    errorMessage.value = '测试题加载失败，请稍后重试。'
  } finally {
    if (requestId === requestSeq) {
      loading.value = false
    }
  }
}

function isAnswered(itemId: number) {
  return Boolean(answers.value[itemId]?.trim())
}

function selectOption(itemId: number, option: string) {
  if (isResourceBlocked.value) return
  answers.value = { ...answers.value, [itemId]: option }
}

function goToQuestion(index: number) {
  if (index < 0 || index >= items.value.length) return
  currentIndex.value = index
}

async function handleSubmitTest() {
  if (items.value.length === 0 || submitting.value) return
  if (isResourceBlocked.value) {
    ElMessage.warning('该测评资源未通过质量审核，当前仅可查看。')
    return
  }
  const usesVisualFixture = visualFixture.value === 'course-test'
  if (!usesVisualFixture && !userStore.ensureValidSession()) {
    await promptLoginRequired(router, route, { message: '提交测评需要登录后才能使用。' })
    return
  }

  const payloadAnswers = items.value.map((item) => ({
    item_id: item.id,
    answer: answers.value[item.id]?.trim() ?? '',
  }))
  const firstIncompleteIndex = payloadAnswers.findIndex((answer) => !answer.answer)

  if (firstIncompleteIndex >= 0) {
    currentIndex.value = firstIncompleteIndex
    ElMessage.warning('请先完成所有测试题')
    return
  }

  submitting.value = true
  try {
    submissionResult.value = usesVisualFixture
      ? { ...courseTestVisualFixture.result, weak_points: [...courseTestVisualFixture.result.weak_points] }
      : await learningApi.submitTest({
          course_id: routeCourseId.value,
          answers: payloadAnswers,
        })
    ElMessage.success('测试已提交')
  } catch {
    ElMessage.error('测试暂未提交，请稍后重试。')
  } finally {
    submitting.value = false
  }
}

function optionLetter(index: number) {
  return String.fromCharCode(65 + index)
}

function hasAssessmentMetadata(item: CourseTestItem) {
  return Boolean(
    item.assessment_dimension
    || item.learner_segment
    || item.expected_capability
    || item.knowledge_tags?.length,
  )
}

function assessmentDimensionLabel(dimension: string) {
  const labels: Record<string, string> = {
    concept_understanding: '概念理解',
    application_reasoning: '应用推理',
    effect_evaluation: '效果评估',
    operation_decision: '运营决策',
  }
  return labels[dimension] ?? dimension
}

function difficultyLabel(difficulty: string) {
  const labels: Record<string, string> = {
    easy: '初级', beginner: '初级', intermediate: '中级', medium: '中级', advanced: '高级', hard: '高级',
  }
  return labels[difficulty] ?? difficulty
}

function learnerSegmentLabel(segment: string) {
  const labels: Record<string, string> = {
    beginner: '零基础学生', backend_developer: '后端开发者', knowledge_operator: '知识运营人员',
  }
  return labels[segment] ?? segment
}

function handleBackToCourse() {
  router.push(`/courses/${routeCourseId.value}`)
}

function handleContinueLearning() {
  router.push(`/courses/${routeCourseId.value}/slides`)
}
</script>

<style scoped lang="scss">
.course-test-page {
  min-height: calc(100vh - var(--ea-header-height, 68px));
  color: var(--ea-text-primary);
  background: #fff;
}

.course-test-page--result {
  display: flex;
  flex-direction: column;
}

.test-toolbar {
  position: relative;
  display: grid;
  width: 100%;
  min-height: 104px;
  grid-template-columns: 1fr auto 1fr;
  align-items: center;
  padding: 16px 42px;
  border-bottom: 1px solid var(--ea-border-light);
  background: rgba(255, 255, 255, 0.98);
}

.test-toolbar__back,
.test-toolbar__progress {
  color: var(--ea-text-secondary);
  font-size: 16px;
}

.test-toolbar__back {
  display: inline-flex;
  width: max-content;
  align-items: center;
  gap: 10px;
  padding: 10px 0;
  border: 0;
  background: transparent;
  cursor: pointer;
}

.test-toolbar__back:hover {
  color: var(--ea-primary);
}

.test-toolbar__title {
  display: flex;
  align-items: center;
  flex-direction: column;
  gap: 7px;
  text-align: center;
}

.test-toolbar__title strong {
  font-size: 20px;
  font-weight: 650;
  letter-spacing: -0.01em;
}

.test-toolbar__title span {
  color: var(--ea-text-secondary);
  font-size: 15px;
}

.test-toolbar__progress {
  justify-self: end;
  font-weight: 500;
}

.test-workspace {
  display: grid;
  width: calc(100% - 86px);
  max-width: var(--ea-user-page-max-width);
  min-height: clamp(620px, calc(100vh - 270px), 760px);
  grid-template-columns: minmax(0, 1fr) 400px;
  gap: 24px;
  margin: 32px auto 40px;
}

.question-panel,
.question-nav,
.test-state-card,
.test-result-card {
  border: 1px solid var(--ea-border);
  border-radius: 10px;
  background: #fff;
  box-shadow: var(--ea-shadow-card);
}

.question-panel {
  display: flex;
  min-width: 0;
  flex-direction: column;
  padding: 48px 36px 42px;
}

.assessment-context {
  display: grid;
  gap: 12px;
  margin-bottom: 26px;
  padding-bottom: 22px;
  border-bottom: 1px solid var(--ea-border);
}

.assessment-context > h1 { margin: 0; font-size: 21px; }
.assessment-audit-notice { display: flex; flex-wrap: wrap; gap: 8px 16px; padding: 12px 14px; color: var(--ea-text-secondary); border: 1px solid #f3c969; border-radius: 8px; background: #fffaf0; }
.assessment-audit-notice strong { color: #b46b05; }
.assessment-audit-notice--blocked { border-color: #f2a7a7; background: #fff6f6; }
.assessment-audit-notice--blocked strong { color: #b42318; }

.assessment-metadata { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 22px; margin: 18px 0 0; }
.assessment-metadata dt { color: var(--ea-text-secondary); font-size: 12px; }
.assessment-metadata dd { margin: 3px 0 0; line-height: 1.6; }
.assessment-tags { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.assessment-tags span { padding: 4px 10px; color: var(--ea-primary); border-radius: 999px; background: var(--ea-primary-soft-2); font-size: 12px; }

.question-panel__content {
  display: flex;
  flex: 1;
  flex-direction: column;
}

.question-panel__content h1 {
  margin: 0;
  color: #101828;
  font-size: clamp(23px, 1.8vw, 28px);
  font-weight: 650;
  line-height: 1.45;
  letter-spacing: -0.02em;
}

.answer-options {
  display: grid;
  gap: 18px;
  margin-top: 34px;
}

.answer-option {
  display: flex;
  width: 100%;
  min-height: 99px;
  align-items: center;
  gap: 24px;
  padding: 18px 20px;
  color: var(--ea-text-primary);
  font: inherit;
  font-size: 18px;
  text-align: left;
  border: 1px solid var(--ea-border);
  border-radius: 10px;
  background: #fff;
  cursor: pointer;
  transition: border-color 0.18s ease, background-color 0.18s ease, box-shadow 0.18s ease;
}

.answer-option:hover {
  border-color: #8fb8ff;
  background: #fafcff;
}

.answer-option--selected {
  border-color: var(--ea-primary);
  background: #f7faff;
  box-shadow: 0 0 0 1px rgba(17, 102, 255, 0.08);
}

.answer-option__letter {
  display: inline-flex;
  width: 48px;
  height: 48px;
  flex: 0 0 48px;
  align-items: center;
  justify-content: center;
  color: #101828;
  font-size: 20px;
  border-radius: 50%;
  background: #f3f5f8;
}

.answer-option--selected .answer-option__letter {
  color: #fff;
  background: var(--ea-primary);
}

.text-answer {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-top: 36px;
  color: var(--ea-text-secondary);
  font-size: 14px;
  font-weight: 600;
}

.text-answer textarea {
  width: 100%;
  min-height: 250px;
  padding: 20px;
  color: var(--ea-text-primary);
  font: inherit;
  font-size: 16px;
  line-height: 1.7;
  resize: vertical;
  border: 1px solid var(--ea-border);
  border-radius: 10px;
  outline: none;
}

.text-answer textarea:focus {
  border-color: var(--ea-primary);
  box-shadow: 0 0 0 3px rgba(17, 102, 255, 0.1);
}

.question-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  margin-top: 38px;
}

.test-primary-button,
.test-secondary-button {
  display: inline-flex;
  min-width: 164px;
  min-height: 56px;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 12px 28px;
  font: inherit;
  font-size: 16px;
  font-weight: 600;
  border-radius: 9px;
  cursor: pointer;
}

.test-primary-button {
  color: #fff;
  border: 1px solid var(--ea-primary);
  background: var(--ea-primary);
}

.test-primary-button:hover:not(:disabled) {
  background: #0058e6;
}

.test-secondary-button {
  color: var(--ea-text-secondary);
  border: 1px solid var(--ea-border);
  background: #fff;
}

.test-secondary-button:hover:not(:disabled) {
  color: var(--ea-primary);
  border-color: var(--ea-primary);
}

.test-primary-button:disabled,
.test-secondary-button:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.question-nav {
  padding: 36px 30px;
}

.question-nav h2 {
  margin: 0 0 34px;
  color: #101828;
  font-size: 20px;
  font-weight: 650;
}

.question-nav__grid {
  display: grid;
  grid-template-columns: repeat(5, 1fr);
  gap: 26px 18px;
}

.question-nav__item {
  position: relative;
  display: inline-flex;
  width: 52px;
  height: 54px;
  align-items: center;
  justify-content: center;
  justify-self: center;
  color: var(--ea-text-primary);
  font: inherit;
  font-size: 18px;
  border: 1px solid var(--ea-border);
  border-radius: 9px;
  background: #fff;
  cursor: pointer;
}

.question-nav__item:hover {
  color: var(--ea-primary);
  border-color: var(--ea-primary);
}

.question-nav__item--answered {
  color: var(--ea-primary);
  border-color: var(--ea-primary);
}

.question-nav__item--current {
  color: #fff;
  border-color: var(--ea-primary);
  background: var(--ea-primary);
}

.question-nav__item .el-icon {
  position: absolute;
  right: -6px;
  bottom: -6px;
  color: var(--ea-primary);
  font-size: 20px;
  border: 2px solid #fff;
  border-radius: 50%;
  background: #fff;
}

.question-nav__legend {
  display: flex;
  align-items: flex-start;
  flex-direction: column;
  gap: 20px;
  margin-top: 42px;
  color: var(--ea-text-secondary);
  font-size: 15px;
}

.question-nav__legend span {
  display: inline-flex;
  align-items: center;
  gap: 12px;
}

.legend-icon {
  display: inline-flex;
  width: 20px;
  height: 20px;
  flex: 0 0 20px;
}

.legend-icon--answered {
  color: var(--ea-primary);
}

.legend-icon--current,
.legend-icon--pending {
  border: 2px solid var(--ea-primary);
  border-radius: 4px;
}

.legend-icon--pending {
  border-color: var(--ea-border);
}

.test-state-card {
  width: calc(100% - 86px);
  max-width: var(--ea-user-page-max-width);
  min-height: 620px;
  margin: 32px auto 40px;
  padding: 48px;
}

.test-state-card--centered {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-direction: column;
  text-align: center;
}

.test-state-card__icon {
  margin-bottom: 20px;
  color: var(--ea-primary);
  font-size: 54px;
}

.test-state-card h1 {
  margin: 0 0 12px;
  font-size: 28px;
}

.test-state-card p {
  margin: 0 0 24px;
  color: var(--ea-text-secondary);
  line-height: 1.7;
}

.test-result-page {
  display: flex;
  min-height: 800px;
  flex: 1;
  align-items: flex-start;
  justify-content: center;
  padding: 26px 24px 20px;
}

.test-result-card {
  width: 100%;
  max-width: 1020px;
  min-height: 754px;
  padding: 18px 30px 28px;
}

.test-result-hero {
  text-align: center;
}

.test-result-hero h1 {
  margin: 0;
  color: #101828;
  font-size: 36px;
  font-weight: 680;
  line-height: 1.35;
  letter-spacing: -0.02em;
}

.test-result-hero > p {
  margin: 8px 0 0;
  color: var(--ea-text-secondary);
  font-size: 16px;
}

.test-result-score {
  display: flex;
  align-items: baseline;
  justify-content: center;
  gap: 16px;
  margin-top: 14px;
}

.test-result-score strong {
  color: var(--ea-primary);
  font-size: 76px;
  font-weight: 680;
  line-height: 1;
  letter-spacing: -0.04em;
}

.test-result-score > span:not(.sr-only) {
  color: #667085;
  font-size: 34px;
  font-weight: 650;
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  white-space: nowrap;
  border: 0;
  clip: rect(0, 0, 0, 0);
}

.test-result-summary {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 20px;
  margin-top: 24px;
}

.result-summary-card {
  min-height: 164px;
  padding: 22px 24px;
  border: 1px solid var(--ea-border);
  border-radius: 10px;
  background: #fff;
}

.result-summary-card__title {
  display: flex;
  align-items: center;
  gap: 12px;
}

.result-summary-card__title .el-icon {
  font-size: 28px;
}

.result-summary-card--performance .result-summary-card__title .el-icon {
  color: #16b364;
}

.result-summary-card--review .result-summary-card__title .el-icon {
  color: #f79009;
}

.result-summary-card h2,
.test-result-recommendation h2 {
  margin: 0;
  color: #101828;
  font-size: 18px;
  font-weight: 650;
}

.result-summary-card > strong {
  display: block;
  margin-top: 20px;
  color: #16a45b;
  font-size: 18px;
}

.result-summary-card--review > strong {
  color: #e66a0a;
}

.result-summary-card p {
  margin: 9px 0 0;
  color: var(--ea-text-secondary);
  font-size: 14px;
  line-height: 1.6;
}

.test-result-recommendation {
  min-height: 245px;
  margin-top: 20px;
  padding: 22px 24px;
  border: 1px solid var(--ea-border);
  border-radius: 10px;
  background: #fff;
}

.test-result-recommendation__title {
  display: flex;
  align-items: center;
  gap: 12px;
}

.test-result-recommendation__title .el-icon {
  color: var(--ea-primary);
  font-size: 26px;
}

.test-result-recommendation p {
  margin: 18px 0 0;
  color: var(--ea-text-secondary);
  font-size: 15px;
  line-height: 1.8;
}

.test-result-focus-list {
  display: grid;
  margin: 18px 0 0;
  padding: 0;
  color: var(--ea-text-secondary);
  list-style: none;
  border-top: 1px solid var(--ea-border-light);
}

.test-result-focus-list li {
  display: flex;
  min-height: 42px;
  align-items: center;
  gap: 12px;
  border-bottom: 1px solid var(--ea-border-light);
}

.test-result-focus-list .el-icon {
  color: var(--ea-primary);
  font-size: 18px;
}

.test-result-actions {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 28px;
  margin-top: 24px;
}

.test-result-actions .test-primary-button,
.test-result-actions .test-secondary-button {
  min-width: 180px;
  min-height: 48px;
}

.test-result-footer {
  --ea-footer-min-height: 124px;
  height: 124px;
  min-height: 124px;
  overflow: hidden;
}

@media (max-width: 1180px) {
  .test-workspace {
    grid-template-columns: minmax(0, 1fr) 330px;
  }

  .question-nav {
    padding-right: 20px;
    padding-left: 20px;
  }

  .question-nav__grid {
    gap: 22px 10px;
  }

  .question-nav__item {
    width: 46px;
    height: 48px;
  }
}

@media (max-width: 900px) {
  .test-toolbar {
    grid-template-columns: auto 1fr;
    gap: 18px;
    padding: 16px 20px;
  }

  .test-toolbar__progress {
    display: none;
  }

  .test-workspace,
  .test-state-card {
    width: calc(100% - 40px);
  }

  .test-workspace {
    grid-template-columns: 1fr;
  }

  .question-nav {
    grid-row: 1;
  }

  .question-nav__legend {
    align-items: center;
    flex-direction: row;
    flex-wrap: wrap;
  }

  .test-result-page {
    min-height: auto;
  }

  .test-result-summary {
    grid-template-columns: 1fr;
  }

  .test-result-card {
    min-height: 0;
  }
}

@media (max-width: 600px) {
  .test-toolbar__back span {
    display: none;
  }

  .test-toolbar__title {
    align-items: flex-start;
    text-align: left;
  }

  .question-panel {
    padding: 30px 20px;
  }

  .answer-option {
    min-height: 82px;
    gap: 14px;
    font-size: 16px;
  }

  .answer-option__letter {
    width: 40px;
    height: 40px;
    flex-basis: 40px;
  }

  .question-actions {
    align-items: stretch;
    flex-direction: column-reverse;
  }

  .test-primary-button,
  .test-secondary-button {
    width: 100%;
  }

  .test-result-actions {
    align-items: stretch;
    flex-direction: column;
  }
}
</style>
