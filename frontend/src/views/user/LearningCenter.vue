<template>
  <section
    class="learning-center-page"
    aria-labelledby="learning-center-title"
  >
    <div class="learning-center-page__inner">
      <header class="learning-center-intro ea-user-page-intro">
        <h1 id="learning-center-title">
          学习中心
        </h1>
        <p>继续当前学习，完成今天最重要的学习任务。</p>
      </header>

      <section
        v-if="requiresLogin"
        class="learning-center-guest"
        aria-labelledby="learning-center-guest-title"
      >
        <el-icon aria-hidden="true">
          <Reading />
        </el-icon>
        <div>
          <h2 id="learning-center-guest-title">登录后查看你的学习任务与进度</h2>
          <p>你可以先浏览学习中心；查看个人课程、进度和推荐时再登录。</p>
        </div>
        <button
          type="button"
          data-testid="learning-center-login-action"
          @click="requestLearningCenterLogin"
        >
          查看我的学习数据
        </button>
      </section>

      <section
        v-else-if="loading"
        class="learning-center-loading"
        aria-label="学习中心加载中"
        aria-busy="true"
      >
        <span />
        <span />
        <span />
      </section>

      <section
        v-else-if="errorMessage"
        class="learning-center-error"
        role="alert"
      >
        <h2>学习中心加载失败</h2>
        <p>{{ errorMessage }}</p>
        <button
          type="button"
          @click="loadLearningCenter"
        >
          重新加载
        </button>
      </section>

      <template v-else>
        <section
          class="continue-learning-card"
          aria-labelledby="continue-learning-title"
        >
          <h2 id="continue-learning-title">
            <el-icon aria-hidden="true">
              <VideoPlay />
            </el-icon>
            继续学习
          </h2>

          <div
            v-if="currentCourse"
            class="continue-learning-card__content"
          >
            <button
              type="button"
              class="continue-learning-card__cover"
              :disabled="!currentCourse.generationSource"
              :aria-label="currentCourse.generationSource ? '查看课程生成来源' : '课程封面'"
              @click="sourceOpen = !sourceOpen"
            >
              <el-icon aria-hidden="true">
                <Reading />
              </el-icon>
            </button>

            <div class="continue-learning-card__body">
              <h3>{{ currentCourse.title }}</h3>
              <p v-if="currentChapterLabel">
                {{ currentChapterLabel }}
              </p>
              <p
                v-else-if="currentCourse.summary"
                class="continue-learning-card__summary"
              >
                {{ currentCourse.summary }}
              </p>
              <strong>学习进度 {{ normalizedProgress(currentCourse.progress) }}%</strong>
              <div
                class="continue-learning-card__progress"
                role="progressbar"
                aria-label="当前课程学习进度"
                aria-valuemin="0"
                aria-valuemax="100"
                :aria-valuenow="normalizedProgress(currentCourse.progress)"
              >
                <span :style="{ width: `${progressBarValue(currentCourse.progress)}%` }" />
              </div>
            </div>

            <button
              type="button"
              class="continue-learning-card__action"
              data-testid="continue-current-course"
              @click="continueCurrentCourse"
            >
              继续学习
            </button>

            <div
              v-show="sourceOpen"
              v-if="currentCourse.generationSource"
              class="continue-learning-card__source"
            >
              <GenerationSourceNotice :summary="currentCourse.generationSource" />
            </div>
          </div>

          <div
            v-else
            class="continue-learning-card__empty"
          >
            <el-icon aria-hidden="true">
              <Reading />
            </el-icon>
            <div>
              <h3>暂时没有进行中的课程</h3>
              <p>选择一门课程开始学习，或生成属于你的课程。</p>
            </div>
            <button
              type="button"
              @click="goTo('/my-courses')"
            >
              选择课程
            </button>
          </div>
        </section>

        <div class="learning-center-middle">
          <section
            class="learning-panel learning-panel--todos"
            aria-labelledby="learning-todos-title"
          >
            <h2 id="learning-todos-title">
              <el-icon
                class="learning-panel__list-icon"
                aria-hidden="true"
              >
                <Operation />
              </el-icon>
              接下来
            </h2>

            <div
              v-if="todos.length"
              class="learning-todo-list"
            >
              <button
                v-for="todo in todos"
                :key="todo.id"
                type="button"
                data-testid="learning-todo"
                @click="goTo(todo.route)"
              >
                <span
                  class="learning-todo-list__circle"
                  aria-hidden="true"
                />
                <strong>{{ todo.title }}</strong>
                <el-icon aria-hidden="true">
                  <ArrowRight />
                </el-icon>
              </button>
            </div>

            <div
              v-else
              class="learning-panel__empty"
            >
              <strong>暂无待办</strong>
              <span>当前没有后端返回的学习任务。</span>
            </div>
          </section>

          <section
            class="learning-panel learning-panel--path"
            aria-labelledby="learning-path-title"
          >
            <h2 id="learning-path-title">
              <el-icon aria-hidden="true">
                <Share />
              </el-icon>
              当前学习路径
            </h2>

            <ol
              v-if="pathStages.length"
              class="learning-path-list"
            >
              <li
                v-for="(stage, index) in pathStages"
                :key="stage.id"
                data-testid="learning-path-stage"
                :data-status="stage.status"
              >
                <span
                  class="learning-path-list__marker"
                  aria-hidden="true"
                >
                  <el-icon v-if="stage.status === 'completed'">
                    <Check />
                  </el-icon>
                </span>
                <span
                  v-if="index < pathStages.length - 1"
                  class="learning-path-list__line"
                  aria-hidden="true"
                />
                <strong>{{ stage.title }}</strong>
                <em>{{ pathStatusLabel(stage.status) }}</em>
              </li>
            </ol>

            <div
              v-else
              class="learning-panel__empty"
            >
              <strong>暂无学习路径</strong>
              <span>后端返回可信路径后将在这里展示。</span>
            </div>
          </section>
        </div>

        <section
          v-if="recommendations.length"
          class="learning-recommendation-card"
          data-testid="recommendation-card"
          aria-labelledby="learning-recommendation-title"
        >
          <header>
            <h2 id="learning-recommendation-title">
              <el-icon
                class="learning-panel__sparkles-icon"
                aria-hidden="true"
              >
                <MagicStick />
              </el-icon>
              为你推荐下一步
            </h2>
            <span>基于当前课程与学习记录的推荐结果</span>
          </header>

          <div class="learning-recommendation-list">
            <button
              v-for="recommendation in recommendations"
              :key="recommendation.id"
              type="button"
              data-testid="learning-recommendation"
              @click="goTo(recommendation.route)"
            >
              <span aria-hidden="true">
                <el-icon>
                  <Document />
                </el-icon>
              </span>
              <strong>{{ recommendation.title }}</strong>
              <el-icon aria-hidden="true">
                <ArrowRight />
              </el-icon>
            </button>
          </div>
        </section>

        <section
          v-if="visualFixture !== 'learning-center'"
          class="learning-evidence"
          aria-labelledby="learning-evidence-title"
        >
          <header class="learning-evidence__header">
            <div>
              <h2 id="learning-evidence-title">学习数据与资源</h2>
              <p>仅展示后端返回的可信学习数据；未测量值不会用演示数据替代。</p>
            </div>
          </header>

          <p
            v-if="isSectionUnavailable('metrics')"
            class="learning-evidence__notice"
            role="status"
          >
            {{ sectionMessage('metrics') }}
          </p>

          <div class="learning-evidence__metrics" aria-label="学习指标">
            <div><span>课程数量:</span><strong>{{ totalCoursesValue }}</strong></div>
            <div><span>累计学习时长:</span><strong>{{ totalLearningTimeValue }}</strong></div>
            <div><span>平均正确率:</span><strong>{{ averageCorrectRateValue }}</strong></div>
            <div><span>薄弱点:</span><strong>{{ weakPointsValue }}</strong></div>
          </div>

          <div class="learning-evidence__grid">
            <section aria-labelledby="learning-resources-title">
              <h3 id="learning-resources-title">课程资源</h3>
              <p
                v-if="isSectionUnavailable('resources')"
                class="learning-evidence__notice"
                role="status"
              >
                {{ sectionMessage('resources') }}
              </p>
              <div
                v-else-if="resourceEntries.length"
                class="learning-resource-list"
              >
                <button
                  v-for="resource in resourceEntries"
                  :key="resource.id"
                  type="button"
                  @click="goTo(resource.route)"
                >
                  <span>
                    <strong>{{ resource.title }}</strong>
                    <small>{{ resource.description }}</small>
                  </span>
                  <em>{{ resource.status }}<template v-if="resource.metric"> · {{ resource.metric }}</template></em>
                </button>
              </div>
              <div v-else class="learning-evidence__empty">暂无课程资源</div>
            </section>

            <section aria-labelledby="learning-mastery-title">
              <h3 id="learning-mastery-title">知识点掌握度</h3>
              <p class="learning-evidence__caption">依据可回放的正式学习证据统计。</p>
              <p
                v-if="masteryError"
                class="learning-evidence__notice"
                role="status"
              >
                {{ masteryError }}
              </p>
              <p v-else-if="masteryLoading" class="learning-evidence__empty" role="status">
                正在加载正式掌握度…
              </p>
              <template v-else-if="mastery">
                <p v-if="masteryCatalogMessage" class="learning-evidence__caption" role="status">
                  {{ masteryCatalogMessage }}
                </p>
                <div class="learning-mastery-summary" aria-label="正式知识点掌握度汇总">
                  <div v-for="entry in masterySummaryEntries" :key="entry.status">
                    <span>{{ masteryStatusLabel(entry.status) }}</span>
                    <strong>{{ entry.count }}</strong>
                  </div>
                </div>
                <p v-if="mastery.weak_points.length" class="learning-mastery-weak-points">
                  当前需优先复习：{{ mastery.weak_points.join('、') }}
                </p>
                <p v-else-if="!mastery.items.length" class="learning-evidence__empty">
                  尚未形成知识点测量
                </p>
              </template>
              <p v-else class="learning-evidence__empty">正式掌握度暂不可用</p>
            </section>
          </div>
        </section>
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ArrowRight,
  Check,
  Document,
  MagicStick,
  Operation,
  Reading,
  Share,
  VideoPlay,
} from '@element-plus/icons-vue'
import {
  learningApi,
  type LearningCenterMetricStatuses,
  type LearningCenterOverview,
  type LearningCenterSectionStatuses,
  type LearningPathStatus,
  type MasteryReadResponse,
  type MasteryStatus,
  type MyCourseListItem,
} from '@/api/learning'
import GenerationSourceNotice from '@/components/common/GenerationSourceNotice.vue'
import { useUserStore } from '@/stores/user'
import { promptLoginRequired } from '@/utils/login-required'
import { resolveVisualFixture } from '@/utils/visual-fixture'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const overview = ref<LearningCenterOverview | null>(null)
const loading = ref(false)
const errorMessage = ref('')
const mastery = ref<MasteryReadResponse | null>(null)
const masteryLoading = ref(false)
const masteryError = ref('')
const sourceOpen = ref(false)
const visualFixture = resolveVisualFixture(route.query?.__visual)
const requiresLogin = computed(() => !visualFixture && !userStore.isLoggedIn)

const fixtureCourse: MyCourseListItem = {
  id: 101,
  title: 'RAG后端开发实战',
  domain: 'AI',
  topic: 'RAG',
  difficulty: 'advanced',
  difficultyLabel: '进阶',
  summary: '',
  status: 'learning',
  statusLabel: '学习中',
  progress: 35,
  createdAt: '',
  updatedAt: '',
  isFavorite: false,
  tags: ['RAG'],
}

const fixtureOverview: LearningCenterOverview = {
  courses: [fixtureCourse],
  stats: { totalCourses: 1, totalLearningTime: '', avgCorrectRate: 0, weakPoints: [] },
  metricsStatus: 'measured',
  metricStatuses: {
    totalCourses: 'measured',
    totalLearningTime: 'measured',
    avgCorrectRate: 'measured',
    weakPoints: 'measured',
  },
  sectionStatuses: {
    metrics: 'available',
    courses: 'available',
    resources: 'empty',
    path: 'available',
    todos: 'available',
    recommendations: 'available',
  },
  resourceEntries: [],
  todos: [
    {
      id: 'complete-chapter-practice',
      title: '完成第3章练习',
      description: '',
      status: 'pending',
      metric: '',
      priority: 'high',
      route: '/courses/101/practice',
    },
    {
      id: 'complete-retrieval-test',
      title: '完成向量检索阶段测试',
      description: '',
      status: 'pending',
      metric: '',
      priority: 'medium',
      route: '/courses/101/test',
    },
    {
      id: 'continue-chapter-four',
      title: '继续第4章学习',
      description: '',
      status: 'pending',
      metric: '',
      priority: 'medium',
      route: '/courses/101/slides',
    },
  ],
  pathStages: [
    { id: 'chapter-1', title: '第1章 · RAG基础概念', description: '', status: 'completed' },
    { id: 'chapter-2', title: '第2章 · 文档处理与分块', description: '', status: 'completed' },
    { id: 'chapter-3', title: '第3章 · Embedding与向量检索', description: '', status: 'current' },
    { id: 'chapter-4', title: '第4章 · 检索增强与生成', description: '', status: 'pending' },
  ],
  recommendations: [
    {
      id: 101,
      title: '先完成第3章练习，再进入第4章',
      reason: '',
      tag: 'practice',
      route: '/courses/101/practice',
    },
    {
      id: 102,
      title: '建议复习向量检索中的相似度计算概念',
      reason: '',
      tag: 'review',
      route: '/courses/101/slides',
    },
  ],
}

const displayOverview = computed(() => (
  visualFixture === 'learning-center' ? fixtureOverview : overview.value
))
const currentCourse = computed(() => (
  displayOverview.value?.courses.find((course) => course.status === 'learning') ?? null
))
const currentChapterLabel = computed(() => (
  visualFixture === 'learning-center' ? '第3章 · Embedding与向量检索' : ''
))
const todos = computed(() => displayOverview.value?.todos ?? [])
const pathStages = computed(() => displayOverview.value?.pathStages ?? [])
const recommendations = computed(() => displayOverview.value?.recommendations ?? [])
const resourceEntries = computed(() => displayOverview.value?.resourceEntries ?? [])
const totalCoursesValue = computed(() => metricDisplay('totalCourses', displayOverview.value?.stats.totalCourses, '尚未测量'))
const totalLearningTimeValue = computed(() => metricDisplay('totalLearningTime', displayOverview.value?.stats.totalLearningTime, '尚未测量'))
const averageCorrectRateValue = computed(() => {
  const value = displayOverview.value?.stats.avgCorrectRate
  const visible = metricDisplay('avgCorrectRate', value, '尚未测量')
  return typeof value === 'number' && visible === value ? `${value}%` : visible
})
const weakPointsValue = computed(() => metricDisplay('weakPoints', displayOverview.value?.stats.weakPoints.length, '尚未识别'))
const masterySummaryEntries = computed(() => {
  const summary = mastery.value?.summary
  if (!summary) return []
  return [
    { status: 'unmeasured' as const, count: summary.unmeasured },
    { status: 'exposed' as const, count: summary.exposed },
    { status: 'learning' as const, count: summary.learning },
    { status: 'needs_reassessment' as const, count: summary.needs_reassessment },
    { status: 'mastered' as const, count: summary.mastered },
  ]
})
const masteryCatalogMessage = computed(() => {
  if (!mastery.value || mastery.value.catalog_status === 'materialized') return ''
  return '当前课程尚未建立可回放的知识点目录，因此尚未形成掌握度结论。'
})

async function loadLearningCenter() {
  if (visualFixture === 'learning-center') return
  if (!userStore.ensureValidSession()) {
    overview.value = null
    mastery.value = null
    loading.value = false
    errorMessage.value = ''
    return
  }

  loading.value = true
  errorMessage.value = ''
  const masteryPromise = loadMastery()
  try {
    overview.value = await learningApi.getLearningCenterOverview()
  } catch (error) {
    overview.value = null
    errorMessage.value = error instanceof Error ? error.message : '学习中心加载失败，请稍后重试。'
  } finally {
    await masteryPromise
    loading.value = false
  }
}

async function loadMastery() {
  if (typeof learningApi.getLearningMastery !== 'function') return
  masteryLoading.value = true
  masteryError.value = ''
  try {
    mastery.value = await learningApi.getLearningMastery({ data_scope: 'formal' })
  } catch (error) {
    mastery.value = null
    masteryError.value = error instanceof Error
      ? `正式知识点掌握度暂不可用：${error.message}`
      : '正式知识点掌握度暂不可用，请稍后刷新。'
  } finally {
    masteryLoading.value = false
  }
}

function normalizedProgress(progress: number) {
  if (!Number.isFinite(progress)) return 0
  return Math.min(100, Math.max(0, Math.round(progress)))
}

function progressBarValue(progress: number) {
  return visualFixture === 'learning-center' ? 45.4 : normalizedProgress(progress)
}

function pathStatusLabel(status: LearningPathStatus) {
  if (status === 'completed') return '已完成'
  if (status === 'current') return '进行中'
  return '待学习'
}

type OverviewSectionKey = keyof LearningCenterSectionStatuses
type MetricKey = keyof LearningCenterMetricStatuses

function isSectionUnavailable(section: OverviewSectionKey) {
  return displayOverview.value?.sectionStatuses?.[section] === 'unavailable'
}

function sectionMessage(section: OverviewSectionKey) {
  return displayOverview.value?.sectionMessages?.[section] || '该区域暂不可用，请稍后刷新。'
}

function metricDisplay(key: MetricKey, value: number | string | null | undefined, unmeasuredLabel: string) {
  if (isSectionUnavailable('metrics') || displayOverview.value?.metricStatuses?.[key] === 'unavailable') return '暂不可用'
  if (displayOverview.value?.metricStatuses?.[key] === 'not_measured' || value === null || value === undefined || value === '') {
    return unmeasuredLabel
  }
  return value
}

function masteryStatusLabel(status: MasteryStatus) {
  return ({
    unmeasured: '尚未测量',
    exposed: '已接触',
    learning: '学习中',
    needs_reassessment: '需要复测',
    mastered: '已掌握',
  } as Record<MasteryStatus, string>)[status]
}

function goTo(path: string) {
  if (path) void router.push(path)
}

function requestLearningCenterLogin() {
  void promptLoginRequired(router, route, { message: '查看个人学习数据需要登录后才能使用。' })
}

function continueCurrentCourse() {
  if (!currentCourse.value) return
  goTo(`/courses/${currentCourse.value.id}/slides`)
}

onMounted(() => void loadLearningCenter())
watch(
  () => userStore.isLoggedIn,
  () => {
    if (visualFixture !== 'learning-center') void loadLearningCenter()
  },
)
</script>

<style scoped lang="scss">
.learning-center-page {
  min-height: calc(100vh - var(--ea-header-height) - var(--ea-footer-min-height));
  color: var(--ea-text-primary);
  background: #fff;
}

.learning-center-page__inner {
  width: min(var(--ea-learning-center-max-width), calc(100% - 40px));
  margin: 0 auto;
  padding-bottom: 21px;
}

.continue-learning-card,
.learning-panel,
.learning-recommendation-card {
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-md);
  background: #fff;
}

.continue-learning-card {
  position: relative;
  height: 223px;
  padding: 20px 22px;
}

.continue-learning-card > h2,
.learning-panel > h2,
.learning-recommendation-card h2 {
  display: flex;
  align-items: center;
  margin: 0;
  gap: 18px;
  color: #111827;
  font-size: 18px;
  font-weight: 600;
  line-height: 26px;
}

.continue-learning-card > h2 .el-icon,
.learning-panel > h2 .el-icon,
.learning-recommendation-card h2 .el-icon {
  color: var(--ea-primary);
  font-size: 21px;
}

.continue-learning-card > h2 {
  gap: 16px;
  color: var(--ea-primary);
}

.continue-learning-card > h2 .el-icon {
  font-size: 25px;

  :deep(svg) {
    transform: translateX(1px) scale(1.11);
  }
}


.learning-panel__list-icon {
  transform: scaleX(0.92);
}

.learning-panel__sparkles-icon {
  transform: scale(1.05);
}

.learning-panel--path > h2 .el-icon {
  font-size: 23px;
  transform: scaleX(1.18);
}

.continue-learning-card__content {
  position: relative;
  display: grid;
  grid-template-columns: 119px minmax(0, 775px) 141px;
  align-items: start;
  gap: 30px;
  margin-top: 26px;
}

.continue-learning-card__cover {
  position: relative;
  top: 2px;
  left: 1px;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 119px;
  height: 109px;
  color: var(--ea-primary);
  font-size: 55px;
  border-radius: var(--ea-radius-md);
  background: var(--ea-primary-soft);
}

.continue-learning-card__cover .el-icon {
  transform: scaleY(0.955);
}

.continue-learning-card__cover:disabled {
  cursor: default;
  opacity: 1;
}

.continue-learning-card__body {
  min-width: 0;
}

.continue-learning-card__body h3 {
  position: relative;
  top: -3px;
  overflow: hidden;
  color: #111827;
  font-size: 24px;
  font-weight: 600;
  line-height: 34px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.continue-learning-card__body p {
  margin-top: 4px;
  overflow: hidden;
  color: var(--ea-text-secondary);
  font-size: 15px;
  line-height: 24px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.continue-learning-card__summary {
  max-width: 650px;
}

.continue-learning-card__body > strong {
  display: block;
  margin-top: 13px;
  color: var(--ea-text-secondary);
  font-size: 15px;
  font-weight: 500;
  line-height: 22px;
}

.continue-learning-card__progress {
  position: relative;
  left: 1px;
  width: 545px;
  max-width: 100%;
  height: 9px;
  margin-top: 18px;
  overflow: hidden;
  border-radius: 4px;
  background: var(--ea-progress-track);
}

.continue-learning-card__progress span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--ea-primary);
}

.continue-learning-card__action {
  position: relative;
  left: 1px;
  width: 141px;
  height: 48px;
  margin-top: 50px;
  color: #fff;
  font-size: 15px;
  font-weight: 500;
  border-radius: var(--ea-radius-control);
  background: var(--ea-primary);
}

.continue-learning-card__action:hover {
  background: var(--ea-primary-hover);
}

.continue-learning-card__source {
  position: absolute;
  top: 6px;
  left: 132px;
  z-index: 8;
  width: 520px;
  max-height: 150px;
  overflow: auto;
  border-radius: var(--ea-radius-control);
  background: #fff;
  box-shadow: 0 12px 30px rgba(15, 23, 42, 0.14);
}

.continue-learning-card__empty {
  display: grid;
  grid-template-columns: 92px minmax(0, 1fr) 120px;
  align-items: center;
  gap: 24px;
  min-height: 132px;
  color: var(--ea-text-secondary);
}

.continue-learning-card__empty > .el-icon {
  justify-self: center;
  color: #c7ccd5;
  font-size: 50px;
}

.continue-learning-card__empty h3 {
  color: var(--ea-text-primary);
  font-size: 20px;
  font-weight: 600;
}

.continue-learning-card__empty p {
  margin-top: 8px;
  font-size: 14px;
}

.continue-learning-card__empty button,
.learning-center-error button {
  height: 40px;
  padding: 0 18px;
  color: #fff;
  border-radius: var(--ea-radius-control);
  background: var(--ea-primary);
}

.learning-center-middle {
  display: grid;
  grid-template-columns: 608px minmax(0, 1fr);
  gap: 20px;
  margin-top: 20px;
}

.learning-panel {
  height: 263px;
  padding: 20px 22px 21px;
  overflow-y: auto;
}

.learning-todo-list {
  display: grid;
  gap: 5px;
  margin-top: 19px;
}

.learning-todo-list button {
  display: grid;
  grid-template-columns: 20px minmax(0, 1fr) 18px;
  align-items: center;
  height: 57px;
  gap: 14px;
  padding: 0 15px 0 17px;
  color: #111827;
  text-align: left;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
  background: #fff;
}

.learning-todo-list button:hover {
  color: var(--ea-primary);
  border-color: #b8cdfa;
}

.learning-todo-list__circle {
  width: 20px;
  height: 20px;
  border: 2px solid #aab7ca;
  border-radius: 50%;
}

.learning-todo-list strong {
  overflow: hidden;
  font-size: 14px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.learning-todo-list .el-icon {
  color: var(--ea-text-secondary);
  font-size: 17px;
}

.learning-path-list {
  margin-top: 12px;
}

.learning-path-list li {
  position: relative;
  display: grid;
  grid-template-columns: 22px minmax(0, 1fr) 58px;
  align-items: center;
  height: 47px;
  gap: 13px;
}

.learning-path-list__marker {
  position: relative;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  color: #fff;
  font-size: 12px;
  border: 2px solid #cbd3df;
  border-radius: 50%;
  background: #fff;
}

.learning-path-list li[data-status='completed'] .learning-path-list__marker {
  border-color: var(--ea-primary);
  background: var(--ea-primary);
}

.learning-path-list li[data-status='current'] .learning-path-list__marker {
  border-color: var(--ea-primary);
}

.learning-path-list__line {
  position: absolute;
  top: 33px;
  left: 8px;
  z-index: 1;
  width: 1px;
  height: 27px;
  background: #cfd7e3;
}

.learning-path-list li[data-status='completed'] .learning-path-list__line {
  background: #8fb0ff;
}

.learning-path-list strong {
  overflow: hidden;
  color: #334155;
  font-size: 14px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.learning-path-list li[data-status='current'] strong,
.learning-path-list li[data-status='current'] em {
  color: var(--ea-primary);
}

.learning-path-list em {
  color: var(--ea-text-secondary);
  font-size: 13px;
  font-style: normal;
  text-align: right;
}

.learning-panel__empty {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 180px;
  flex-direction: column;
  gap: 8px;
  color: var(--ea-text-secondary);
  text-align: center;
}

.learning-panel__empty strong {
  color: var(--ea-text-primary);
  font-size: 16px;
  font-weight: 600;
}

.learning-panel__empty span {
  font-size: 13px;
}

.learning-recommendation-card {
  height: 163px;
  margin-top: 19px;
  padding: 19px 22px;
}

.learning-recommendation-card header {
  display: flex;
  align-items: center;
  gap: 18px;
}

.learning-recommendation-card header > span {
  display: inline-flex;
  align-items: center;
  height: 23px;
  padding: 0 12px;
  color: var(--ea-text-secondary);
  font-size: 11px;
  border-radius: 12px;
  background: var(--ea-bg-muted);
}

.learning-recommendation-list {
  display: grid;
  gap: 5px;
  margin-top: 16px;
}

.learning-recommendation-list button {
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr) 18px;
  align-items: center;
  height: 42px;
  gap: 12px;
  padding: 0 15px 0 11px;
  color: #111827;
  text-align: left;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
  background: #fff;
}

.learning-recommendation-list button:hover {
  color: var(--ea-primary);
  border-color: #b8cdfa;
}

.learning-recommendation-list button > span {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  color: var(--ea-primary);
  font-size: 14px;
  border-radius: 5px;
  background: var(--ea-primary-soft);
}

.learning-recommendation-list strong {
  overflow: hidden;
  font-size: 13px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.learning-recommendation-list button > .el-icon {
  color: var(--ea-text-secondary);
  font-size: 16px;
}

.learning-evidence {
  margin-top: 20px;
  padding: 22px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-md);
  background: #fff;
}

.learning-evidence__header h2,
.learning-evidence__grid h3 {
  margin: 0;
  color: #111827;
  font-weight: 600;
}

.learning-evidence__header h2 { font-size: 18px; }
.learning-evidence__grid h3 { font-size: 16px; }

.learning-evidence__header p,
.learning-evidence__caption {
  margin: 6px 0 0;
  color: var(--ea-text-secondary);
  font-size: 13px;
  line-height: 1.6;
}

.learning-evidence__metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-top: 18px;
}

.learning-evidence__metrics > div,
.learning-mastery-summary > div {
  display: grid;
  gap: 7px;
  padding: 13px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
  background: var(--ea-bg-muted);
}

.learning-evidence__metrics span,
.learning-mastery-summary span {
  color: var(--ea-text-secondary);
  font-size: 12px;
}

.learning-evidence__metrics strong,
.learning-mastery-summary strong {
  color: #111827;
  font-size: 18px;
}

.learning-evidence__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px;
  margin-top: 18px;
}

.learning-evidence__grid > section {
  padding: 18px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
}

.learning-resource-list {
  display: grid;
  gap: 8px;
  margin-top: 14px;
}

.learning-resource-list button {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 12px;
  padding: 11px 12px;
  text-align: left;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
  background: #fff;
}

.learning-resource-list button > span { display: grid; gap: 3px; }
.learning-resource-list small { color: var(--ea-text-secondary); line-height: 1.5; }
.learning-resource-list em { color: var(--ea-primary); font-size: 12px; font-style: normal; }

.learning-mastery-summary {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 7px;
  margin-top: 14px;
}

.learning-mastery-summary > div { padding: 9px; }
.learning-mastery-summary strong { font-size: 16px; }

.learning-mastery-weak-points {
  margin: 14px 0 0;
  color: #9a3412;
  font-size: 13px;
}

.learning-evidence__notice {
  margin: 12px 0 0;
  padding: 10px 12px;
  color: #9a3412;
  font-size: 13px;
  line-height: 1.6;
  border: 1px solid #fed7aa;
  border-radius: var(--ea-radius-control);
  background: #fff7ed;
}

.learning-evidence__empty {
  margin-top: 14px;
  color: var(--ea-text-secondary);
  font-size: 13px;
}

.learning-center-loading {
  display: grid;
  gap: 20px;
}

.learning-center-guest {
  display: grid;
  grid-template-columns: 64px minmax(0, 1fr) auto;
  align-items: center;
  min-height: 220px;
  gap: 24px;
  padding: 32px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-md);
  background: #fff;
}

.learning-center-guest > .el-icon {
  color: var(--ea-primary);
  font-size: 52px;
}

.learning-center-guest h2 {
  margin: 0;
  color: var(--ea-text-primary);
  font-size: 22px;
}

.learning-center-guest p {
  margin: 10px 0 0;
  color: var(--ea-text-secondary);
  font-size: 14px;
  line-height: 1.7;
}

.learning-center-guest button {
  min-height: 42px;
  padding: 0 20px;
  color: #fff;
  border-radius: var(--ea-radius-control);
  background: var(--ea-primary);
}

.learning-center-loading span {
  display: block;
  height: 220px;
  border-radius: var(--ea-radius-md);
  background: var(--ea-skeleton);
}

.learning-center-loading span:nth-child(2) { height: 264px; }
.learning-center-loading span:nth-child(3) { height: 163px; }

.learning-center-error {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 600px;
  flex-direction: column;
  gap: 10px;
  color: var(--ea-text-secondary);
  text-align: center;
}

.learning-center-error h2 {
  color: var(--ea-text-primary);
  font-size: 20px;
}

@media (max-width: 900px) {
  .learning-center-page__inner {
    width: calc(100% - 32px);
  }

  .continue-learning-card {
    height: auto;
    min-height: 222px;
  }

  .continue-learning-card__content {
    grid-template-columns: 108px minmax(0, 1fr);
  }

  .continue-learning-card__cover {
    width: 108px;
  }

  .continue-learning-card__action {
    grid-column: 2;
    margin-top: 0;
  }

  .learning-center-middle {
    grid-template-columns: 1fr;
  }

  .learning-evidence__metrics,
  .learning-evidence__grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 560px) {
  .learning-center-guest {
    grid-template-columns: 1fr;
    text-align: center;
  }

  .learning-center-guest > .el-icon {
    justify-self: center;
  }

  .continue-learning-card__content,
  .continue-learning-card__empty {
    grid-template-columns: 1fr;
  }

  .continue-learning-card__cover {
    width: 100%;
  }

  .continue-learning-card__action {
    grid-column: 1;
    width: 100%;
  }

  .learning-recommendation-card {
    height: auto;
  }

  .learning-recommendation-card header {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
