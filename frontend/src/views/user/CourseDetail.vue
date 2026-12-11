<template>
  <div class="course-detail-page">
    <div v-if="loading" class="course-detail-skeleton" aria-label="正在加载课程">
      <el-skeleton :rows="10" animated />
    </div>

    <template v-else-if="course">
      <CourseShellHeader
        :title="course.basicInfo.title"
        :summary="course.basicInfo.summary"
        :difficulty-label="course.basicInfo.difficultyLabel"
        :chapter-count="course.chapters.length"
        :current-chapter="currentChapterPosition"
        :progress="progress"
        :active-tab="activeTab"
        :is-preview="isPreviewCourse"
        @tab-change="handleTabChange"
      >
        <template #actions>
          <button
            v-if="isPreviewCourse"
            type="button"
            class="course-primary-action"
            :disabled="formalGenerating || !course.basicInfo.canGenerateFull"
            @click="handleGenerateFullCourse"
          >
            {{ formalGenerating ? '正在创建任务' : '生成正式课程' }}
          </button>
          <button
            v-else
            type="button"
            class="course-primary-action"
            :disabled="!canStartLearning"
            @click="handleContinueLearning"
          >
            {{ progress > 0 ? '继续学习' : '开始学习' }}
          </button>
        </template>
      </CourseShellHeader>

      <section v-if="activeTab === 'overview'" class="course-tab-content course-overview" data-testid="course-overview">
        <div class="course-overview__toolbar">
          <ReadAloudControl
            :target="overviewContent"
            :context="`course-detail:${routeCourseId}`"
            :course-id="routeCourseId"
          />
        </div>
        <article class="course-panel course-goal-panel">
          <header class="course-panel__heading">
            <el-icon><Aim /></el-icon>
            <h2>课程目标</h2>
          </header>
          <p class="course-goal-panel__copy">{{ courseGoal }}</p>
          <div v-if="masteryTags.length" class="course-mastery">
            <strong>你将掌握：</strong>
            <span v-for="tag in masteryTags" :key="tag">{{ tag }}</span>
          </div>
        </article>

        <article class="course-panel course-audit-summary">
          <header class="course-panel__heading">
            <el-icon><CircleCheck /></el-icon>
            <div>
              <h2>{{ qualityLabel }}</h2>
              <p v-if="course.basicInfo.qualityMessage">{{ course.basicInfo.qualityMessage }}</p>
            </div>
          </header>
          <dl class="course-audit-meta">
            <div>
              <dt>学习者类型</dt>
              <dd>{{ learnerSegmentLabel }}</dd>
            </div>
            <div>
              <dt>课程结构标签</dt>
              <dd>{{ course.courseStructureTags?.length ? course.courseStructureTags.join('、') : '暂未提供' }}</dd>
            </div>
          </dl>
        </article>

        <article v-if="course.handout" class="course-panel course-handout" data-testid="course-structured-handout">
          <header class="course-panel__heading">
            <el-icon><Reading /></el-icon>
            <div>
              <h2>结构化讲义</h2>
              <p>{{ course.handout.title }}：{{ course.handout.summary }}</p>
            </div>
          </header>
          <section v-for="chapter in course.handout.chapters" :key="chapter.chapter_id" class="course-handout__chapter">
            <h3>{{ chapter.title }}</h3>
            <p>{{ chapter.explanation }}</p>
            <p><strong>实例：</strong>{{ chapter.worked_example }}</p>
            <p v-if="chapter.common_misunderstandings.length"><strong>常见误区：</strong>{{ chapter.common_misunderstandings.join('、') }}</p>
            <p><strong>检查点：</strong>{{ chapter.checkpoint }}</p>
          </section>
        </article>

        <GenerationSourceNotice :summary="course.generationSource" visibility="user-safe" />

        <article class="course-panel course-learning-actions" aria-label="课程学习入口">
          <button type="button" :disabled="!canStartLearning" @click="handleContinueLearning">继续学习</button>
          <button type="button" :disabled="completing || !canStartLearning" @click="handleMarkComplete">标记完成</button>
          <button type="button" :disabled="!canStartLearning" @click="handleOpenCourseResource('slides')">课件</button>
          <button type="button" :disabled="!canStartLearning" @click="handleOpenCourseResource('practice')">实操</button>
          <button type="button" :disabled="!canStartLearning" @click="handleOpenCourseResource('test')">测试</button>
          <button type="button" :disabled="!canStartLearning" @click="handleOpenLearningPath">路径</button>
          <button type="button" :disabled="!canStartLearning || !sceneLaunch" @click="handleOpenScene">互动课堂</button>
          <button type="button" @click="handleOpenCourseTools">扩展工具</button>
        </article>

        <p
          v-if="sceneState === 'unavailable'"
          class="course-scene-unavailable"
          data-testid="course-scene-unavailable"
        >
          {{ sceneMessage }}
        </p>

        <article class="course-panel course-collaboration">
          <h2>多智能体协作记录</h2>
          <CollaborationTracePanel
            v-if="collaborationSnapshot"
            data-testid="course-collaboration-trace"
            :snapshot="collaborationSnapshot"
          />
          <p v-else-if="collaborationState === 'not_configured'" data-testid="course-collaboration-not-configured">
            当前课程未关联多智能体协作任务。
          </p>
          <p v-else-if="collaborationState === 'unavailable'" data-testid="course-collaboration-unavailable">
            协作记录当前不可用。
          </p>
          <p v-else>正在读取协作记录……</p>
        </article>

        <article class="course-panel course-chapters-panel">
          <header class="course-panel__heading">
            <el-icon><List /></el-icon>
            <h2>课程章节</h2>
          </header>

          <div v-if="course.chapters.length" class="course-chapter-list">
            <button
              v-for="(chapter, index) in course.chapters"
              :key="chapter.id"
              type="button"
              class="course-chapter-row"
              :class="{ 'course-chapter-row--current': chapter.status === 'current' }"
              @click="activeChapterId = chapter.id"
            >
              <span class="course-chapter-row__index">{{ String(index + 1).padStart(2, '0') }}</span>
              <span class="course-chapter-row__title">{{ chapter.title }}</span>
              <span class="course-chapter-row__status" :class="`course-chapter-row__status--${chapter.status}`">
                <el-icon v-if="chapter.status === 'completed'"><CircleCheckFilled /></el-icon>
                <el-icon v-else-if="chapter.status === 'current'"><VideoPlay /></el-icon>
                <el-icon v-else><CircleCheck /></el-icon>
                <span class="sr-only">{{ chapterStatusLabel(chapter.status) }}</span>
              </span>
            </button>
          </div>
          <p v-else class="course-empty-copy">课程章节暂未提供。</p>
        </article>
      </section>

      <section v-else-if="activeTab === 'resources'" class="course-tab-content" data-testid="course-resources">
        <article class="course-panel">
          <header class="course-panel__heading">
            <el-icon><Collection /></el-icon>
            <div>
              <h2>学习资源</h2>
              <p>资源数量来自当前课程，不会使用示例数量替代真实数据。</p>
            </div>
          </header>

          <div class="course-resource-grid">
            <button
              type="button"
              class="course-resource-card"
              :disabled="course.slides.length === 0 || !canStartLearning"
              @click="handleOpenCourseResource('slides')"
            >
              <el-icon><Document /></el-icon>
              <strong>课件播放器</strong>
              <span>{{ course.slides.length ? `${course.slides.length} 页课件` : '暂无课件' }}</span>
            </button>
            <button
              type="button"
              class="course-resource-card"
              :disabled="course.practices.length === 0 || !canStartLearning"
              @click="handleOpenCourseResource('practice')"
            >
              <el-icon><EditPen /></el-icon>
              <strong>实操练习</strong>
              <span>{{ course.practices.length ? `${course.practices.length} 项任务` : '暂无实操' }}</span>
            </button>
            <button
              type="button"
              class="course-resource-card"
              :disabled="!canStartLearning"
              @click="handleOpenCourseResource('test')"
            >
              <el-icon><Tickets /></el-icon>
              <strong>课程测试</strong>
              <span>进入后读取真实题目</span>
            </button>
          </div>
        </article>

        <article v-if="course.resources.length" class="course-panel">
          <header class="course-panel__heading">
            <el-icon><Reading /></el-icon>
            <h2>推荐资料</h2>
          </header>
          <ul class="course-reference-list">
            <li v-for="resource in course.resources" :key="resource.id">
              <div>
                <strong>{{ resource.title }}</strong>
                <p>{{ resource.description }}</p>
              </div>
              <a
                v-if="resource.url && resource.url !== '#'"
                :href="resource.url"
                target="_blank"
                rel="noopener noreferrer"
              >查看资料</a>
            </li>
          </ul>
        </article>
      </section>

      <section v-else class="course-tab-content" data-testid="course-quality">
        <article class="course-panel course-quality-panel">
          <header class="course-panel__heading">
            <el-icon><CircleCheck /></el-icon>
            <div>
              <h2>质量审核</h2>
              <p>这里只展示与学习决策相关的审核结论，不展示内部工程字段。</p>
            </div>
            <span class="course-quality-badge" :class="`course-quality-badge--${qualityTone}`">
              {{ qualityLabel }}
            </span>
          </header>

          <p v-if="course.review?.summary" class="course-quality-summary">{{ course.review.summary }}</p>
          <p v-else class="course-quality-summary">当前课程暂无可展示的审核摘要。</p>

          <dl v-if="reviewMetrics.length" class="course-quality-metrics">
            <div v-for="metric in reviewMetrics" :key="metric.label">
              <dt>{{ metric.label }}</dt>
              <dd>{{ metric.value }}</dd>
            </div>
          </dl>

          <ul v-if="course.review?.issues.length" class="course-quality-issues">
            <li v-for="issue in course.review.issues" :key="`${issue.description}-${issue.suggestion}`">
              <strong>{{ issue.description }}</strong>
              <span v-if="issue.suggestion">{{ issue.suggestion }}</span>
            </li>
          </ul>

          <div v-if="!isPreviewCourse && progress < 100" class="course-quality-actions">
            <button
              type="button"
              class="course-secondary-action"
              :disabled="completing || !canStartLearning"
              @click="handleMarkComplete"
            >
              {{ completing ? '正在保存' : '标记整个课程完成' }}
            </button>
          </div>
        </article>

        <GenerationSourceNotice
          :summary="course.generationSource"
          visibility="user-safe"
        />

        <article v-if="isPreviewCourse" class="course-panel course-preview-notice">
          <strong>当前为课程预览版</strong>
          <p>该版本用于确认课程方向；登录后可创建正式课程生成任务。</p>
        </article>
      </section>
    </template>

    <EmptyState
      v-else
      :title="courseEmptyTitle"
      :description="courseEmptyDescription"
    >
      <template #action>
        <button type="button" class="course-primary-action" @click="handleBackToCourses">
          返回我的课程
        </button>
      </template>
    </EmptyState>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  Aim,
  CircleCheck,
  CircleCheckFilled,
  Collection,
  Document,
  EditPen,
  List,
  Reading,
  Tickets,
  VideoPlay,
} from '@element-plus/icons-vue'
import EmptyState from '@/components/common/EmptyState.vue'
import GenerationSourceNotice from '@/components/common/GenerationSourceNotice.vue'
import CourseShellHeader from '@/components/course/CourseShellHeader.vue'
import CollaborationTracePanel from '@/components/multiAgent/CollaborationTracePanel.vue'
import ReadAloudControl from '@/components/readaloud/ReadAloudControl.vue'
import { ApiRequestError } from '@/api/request'
import { courseApi } from '@/api/course'
import { learningApi } from '@/api/learning'
import { getCourseScenes, type SceneSummary } from '@/api/scenePlayer'
import { getCollaborationTrace, type MultiAgentTaskSnapshot } from '@/api/multiAgent'
import { courseDetailVisualFixture } from '@/data/course-page-fixtures'
import { useUserStore } from '@/stores/user'
import { promptLoginRequired } from '@/utils/login-required'
import { resolveVisualFixture } from '@/utils/visual-fixture'
import type { ChapterStatusView, CourseDetailView } from '@/api/course'
import type { CourseShellTab } from '@/components/course/CourseShellHeader.vue'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const routeCourseId = computed(() => Number(route.params.courseId))
const overviewContent = ref<HTMLElement | null>(null)
const visualFixture = computed(() => resolveVisualFixture(route.query?.__visual))
const course = ref<CourseDetailView | null>(null)
const loading = ref(false)
const errorMessage = ref('')
const courseNotFound = ref(false)
const progress = ref(0)
const completing = ref(false)
const formalGenerating = ref(false)
const activeChapterId = ref('')
const activeTab = ref<CourseShellTab>('overview')
const sceneLaunch = ref<SceneSummary | null>(null)
const sceneState = ref<'idle' | 'loading' | 'available' | 'unavailable'>('idle')
const sceneMessage = ref('')
const collaborationSnapshot = ref<MultiAgentTaskSnapshot | null>(null)
const collaborationState = ref<'loading' | 'ready' | 'not_configured' | 'unavailable'>('not_configured')
let requestSeq = 0

watch(
  () => route.query?.tab,
  (value) => {
    const tab = Array.isArray(value) ? value[0] : value
    activeTab.value = tab === 'resources' || tab === 'quality' ? tab : 'overview'
  },
  { immediate: true },
)

watch(
  course,
  (value) => {
    progress.value = value?.basicInfo.progress ?? 0
    activeChapterId.value =
      value?.chapters.find((chapter) => chapter.status === 'current')?.id
      ?? value?.chapters[0]?.id
      ?? ''
  },
  { immediate: true },
)

watch(
  [routeCourseId, visualFixture],
  ([courseId]) => {
    void loadCourse(courseId)
  },
  { immediate: true },
)

const currentChapterPosition = computed(() => {
  if (!course.value?.chapters.length) return 0
  const currentIndex = course.value.chapters.findIndex((chapter) => chapter.status === 'current')
  if (currentIndex >= 0) return currentIndex + 1
  const completed = course.value.chapters.filter((chapter) => chapter.status === 'completed').length
  return Math.min(course.value.chapters.length, Math.max(1, completed))
})

const activeContent = computed(() => (
  course.value?.chapterContents.find((content) => content.chapterId === activeChapterId.value)
  ?? course.value?.chapterContents[0]
))

const courseGoal = computed(() => (
  activeContent.value?.learningObjectives.find((item) => item.trim())
  ?? course.value?.basicInfo.summary
  ?? '课程目标暂未提供。'
))

const masteryTags = computed(() => {
  const values = [
    ...(course.value?.basicInfo.tags ?? []),
    ...(activeContent.value?.keyPoints ?? []),
    ...((course.value?.chapters ?? []).flatMap((chapter) => chapter.keyPoints ?? [])),
  ]
  return [...new Set(values.map((item) => item.trim()).filter(Boolean))].slice(0, 8)
})

const canStartLearning = computed(() => course.value?.basicInfo.canStartLearning !== false)
const isPreviewCourse = computed(() => (
  course.value?.basicInfo.isPreview || course.value?.basicInfo.courseVariant === 'preview'
))
const usesDemoSceneScope = computed(() => (
  isPreviewCourse.value || course.value?.basicInfo.courseVariant === 'personal'
))

const learnerSegmentLabel = computed(() => {
  const segment = course.value?.basicInfo.learnerSegment
  const labels: Record<string, string> = {
    beginner_student: '零基础学生',
    backend_developer: '后端开发者',
    knowledge_operator: '知识运营人员',
  }
  return segment ? labels[segment] ?? segment : '暂未提供'
})

const qualityLabel = computed(() => {
  const status = String(course.value?.basicInfo.qualityStatus || course.value?.review?.qualityStatus || '')
  if (['approved', 'passed', 'preview_ready'].includes(status)) return '审核通过'
  if (['warning', 'preview_warning'].includes(status)) return '课程存在需要关注的风险'
  if (['rejected', 'preview_failed', 'failed'].includes(status)) return '审核未通过'
  return '待确认'
})

const qualityTone = computed(() => {
  if (qualityLabel.value === '审核通过') return 'success'
  if (qualityLabel.value.includes('需要关注')) return 'warning'
  if (qualityLabel.value === '审核未通过') return 'danger'
  return 'neutral'
})

const reviewMetrics = computed(() => {
  const coverage = course.value?.review?.assessmentCoverage
  if (!coverage) return []
  return [
    { label: '完整章节', value: String(coverage.full_chapters) },
    { label: '已覆盖章节', value: String(coverage.covered_chapters) },
    { label: '摘要章节', value: String(coverage.summary_chapters) },
  ]
})

const courseEmptyTitle = computed(() => {
  if (courseNotFound.value) return '课程不存在或已被移除'
  if (errorMessage.value) return '课程加载失败'
  return '课程不存在'
})

const courseEmptyDescription = computed(() => {
  if (courseNotFound.value) {
    return '未找到对应课程，请返回我的课程列表重新选择。'
  }
  return errorMessage.value || '未找到对应课程，请返回我的课程列表重新选择。'
})

async function loadCourse(courseId: number) {
  const requestId = ++requestSeq
  loading.value = true
  errorMessage.value = ''
  courseNotFound.value = false
  sceneLaunch.value = null
  sceneState.value = 'idle'
  sceneMessage.value = ''
  collaborationSnapshot.value = null
  collaborationState.value = 'not_configured'

  if (visualFixture.value === 'course-detail') {
    course.value = cloneFixture(courseDetailVisualFixture)
    loading.value = false
    return
  }

  if (!Number.isFinite(courseId) || courseId <= 0) {
    course.value = null
    errorMessage.value = '课程参数无效，请返回我的课程重新选择。'
    loading.value = false
    return
  }

  try {
    const [coursePackage, slidesResult, practiceGuide, learningPath, reviewReport] = await Promise.all([
      courseApi.getCoursePackage(courseId),
      courseApi.getCourseSlides(courseId),
      courseApi.getPracticeGuide(courseId),
      courseApi.getCourseLearningPath(courseId),
      courseApi.getCourseReviewReport(courseId),
    ])

    if (requestId !== requestSeq) return
    course.value = courseApi.toCourseDetailView({
      coursePackage,
      slidesResult,
      practiceGuide,
      learningPath,
      reviewReport,
    })
    void loadSceneEntry(courseId, requestId)
    void loadCollaborationEntry(course.value.multiAgentTaskId, requestId)
  } catch (error) {
    if (requestId !== requestSeq) return
    course.value = null
    courseNotFound.value = error instanceof ApiRequestError && error.status === 404
    errorMessage.value = error instanceof Error ? error.message : '课程加载失败，请稍后重试。'
  } finally {
    if (requestId === requestSeq) loading.value = false
  }
}

async function loadSceneEntry(courseId: number, requestId: number) {
  const scope = usesDemoSceneScope.value ? 'demo' : 'formal'
  sceneState.value = 'loading'
  try {
    const scenes = await getCourseScenes({ courseId, scope })
    if (requestId !== requestSeq) return
    sceneLaunch.value = scenes.find((scene) => scene.publishable) ?? null
    sceneState.value = sceneLaunch.value ? 'available' : 'unavailable'
    if (!sceneLaunch.value) sceneMessage.value = `${scope === 'formal' ? '正式范围' : '演示范围'}暂不可用。`
  } catch {
    if (requestId !== requestSeq) return
    sceneLaunch.value = null
    sceneState.value = 'unavailable'
    sceneMessage.value = `${scope === 'formal' ? '正式范围' : '演示范围'}暂不可用。`
  }
}

async function loadCollaborationEntry(taskId: number | null | undefined, requestId: number) {
  if (!taskId) {
    collaborationState.value = 'not_configured'
    return
  }
  collaborationState.value = 'loading'
  try {
    const snapshot = await getCollaborationTrace(taskId)
    if (requestId !== requestSeq) return
    if (!snapshot || snapshot.task_id !== taskId) {
      collaborationState.value = 'unavailable'
      return
    }
    collaborationSnapshot.value = snapshot
    collaborationState.value = 'ready'
  } catch {
    if (requestId !== requestSeq) return
    collaborationState.value = 'unavailable'
  }
}

function cloneFixture(value: CourseDetailView): CourseDetailView {
  return {
    ...value,
    basicInfo: { ...value.basicInfo, tags: [...value.basicInfo.tags] },
    chapters: value.chapters.map((chapter) => ({ ...chapter, keyPoints: [...(chapter.keyPoints ?? [])] })),
    chapterContents: value.chapterContents.map((content) => ({
      ...content,
      learningObjectives: [...content.learningObjectives],
      paragraphs: [...content.paragraphs],
      keyPoints: [...content.keyPoints],
    })),
    slides: value.slides.map((slide) => ({ ...slide, points: [...slide.points] })),
    practices: value.practices.map((practice) => ({ ...practice })),
    resources: value.resources.map((resource) => ({ ...resource })),
  }
}

function handleTabChange(tab: CourseShellTab) {
  if (!course.value) return
  if (tab === 'path') {
    router.push(`/courses/${course.value.basicInfo.id}/path`)
    return
  }
  activeTab.value = tab
}

function handleContinueLearning() {
  if (!course.value) return
  if (!canStartLearning.value) {
    ElMessage.warning(course.value.basicInfo.qualityMessage || '课程质量审核未通过，不建议直接学习。')
    return
  }
  router.push(`/courses/${course.value.basicInfo.id}/slides`)
}

function handleOpenCourseResource(resource: 'slides' | 'practice' | 'test') {
  if (!course.value) return
  if (!canStartLearning.value) {
    ElMessage.warning(course.value.basicInfo.qualityMessage || '当前课程不能进入正式学习资源。')
    return
  }
  router.push(`/courses/${course.value.basicInfo.id}/${resource}`)
}

function handleOpenLearningPath() {
  if (!course.value || !canStartLearning.value) return
  router.push(`/courses/${course.value.basicInfo.id}/path`)
}

function handleOpenScene() {
  if (!course.value || !sceneLaunch.value || !canStartLearning.value) return
  router.push({
    name: 'ScenePlay',
    params: { courseId: String(course.value.basicInfo.id), sceneId: sceneLaunch.value.scene_id },
    query: { scope: sceneLaunch.value.data_scope },
  })
}

function handleOpenCourseTools() {
  if (!course.value) return
  router.push(`/courses/${course.value.basicInfo.id}/tools`)
}

async function handleGenerateFullCourse() {
  if (!course.value || formalGenerating.value) return
  if (!userStore.ensureValidSession()) {
    await promptLoginRequired(router, route, { message: '生成完整课程需要登录后才能使用。' })
    return
  }

  formalGenerating.value = true
  try {
    const task = await courseApi.generateFullCourse(course.value.basicInfo.id)
    ElMessage.success('正式课程生成任务已创建')
    router.push(`/generation/${task.task_id}`)
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '正式课程生成失败，请稍后重试。')
  } finally {
    formalGenerating.value = false
  }
}

async function handleMarkComplete() {
  if (!course.value || completing.value) return
  if (!canStartLearning.value) {
    ElMessage.warning(course.value.basicInfo.qualityMessage || '课程质量审核未通过，不建议标记完成。')
    return
  }
  if (!userStore.ensureValidSession()) {
    await promptLoginRequired(router, route, { message: '标记课程完成需要登录后才能使用。' })
    return
  }

  completing.value = true
  try {
    await learningApi.completeCourse(course.value.basicInfo.id)
    progress.value = 100
    course.value.basicInfo.progress = 100
    ElMessage.success('已标记课程完成')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '标记完成失败，请稍后重试。')
  } finally {
    completing.value = false
  }
}

function chapterStatusLabel(status: ChapterStatusView) {
  if (status === 'completed') return '已完成'
  if (status === 'current') return '学习中'
  return '未开始'
}

function handleBackToCourses() {
  router.push('/my-courses')
}
</script>

<style scoped lang="scss">
.course-detail-page {
  width: min(100%, 1146px);
  margin: 0 auto;
  color: var(--ea-text-primary);
}

.course-detail-skeleton {
  min-height: 650px;
  padding: 30px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-card);
  background: #fff;
}

.course-primary-action,
.course-secondary-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 45px;
  padding: 0 24px;
  border-radius: 7px;
  font-size: 15px;
  font-weight: 600;
  transition: 0.18s ease;
}

.course-primary-action {
  color: #fff;
  background: var(--ea-primary);
}

.course-primary-action:hover:not(:disabled) {
  background: var(--ea-primary-hover);
}

.course-secondary-action {
  min-height: 34px;
  color: var(--ea-primary);
  font-size: 13px;
  background: transparent;
}

.course-primary-action:disabled,
.course-secondary-action:disabled,
.course-resource-card:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.course-tab-content {
  display: grid;
  gap: 20px;
  margin-top: 22px;
  padding-bottom: 6px;
}

.course-overview__toolbar {
  display: flex;
  justify-content: flex-end;
}

.course-panel {
  padding: 20px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
  background: #fff;
  box-shadow: var(--ea-shadow-xs);
}

.course-panel__heading {
  display: flex;
  align-items: flex-start;
  gap: 20px;
}

.course-panel__heading > .el-icon {
  flex: 0 0 auto;
  margin-top: 1px;
  color: var(--ea-primary);
  font-size: 21px;
}

.course-panel__heading h2 {
  margin: 0;
  color: var(--ea-text-primary);
  font-size: 18px;
  font-weight: 650;
  line-height: 1.35;
}

.course-panel__heading p {
  margin: 5px 0 0;
  color: var(--ea-text-secondary);
  font-size: 13px;
  line-height: 1.6;
}

.course-goal-panel__copy {
  margin: 5px 0 0 41px;
  color: var(--ea-text-secondary);
  font-size: 14px;
  line-height: 1.7;
}

.course-mastery {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin: 15px 0 0 41px;
  color: var(--ea-text-secondary);
  font-size: 13px;
}

.course-mastery strong {
  margin-right: 4px;
  color: var(--ea-text-primary);
}

.course-mastery span {
  padding: 6px 14px;
  border-radius: 999px;
  background: #f3f5f8;
}

.course-chapter-list {
  overflow: hidden;
  margin-top: 9px;
  border: 1px solid var(--ea-border-light);
  border-radius: 6px;
}

.course-chapter-row {
  display: grid;
  grid-template-columns: 48px minmax(0, 1fr) 34px;
  align-items: center;
  width: 100%;
  min-height: 45px;
  padding: 0 16px;
  color: var(--ea-text-primary);
  text-align: left;
  border-bottom: 1px solid var(--ea-border-light);
  background: #fff;
}

.course-chapter-row:last-child {
  border-bottom: 0;
}

.course-chapter-row:hover {
  background: #fbfcff;
}

.course-chapter-row--current {
  position: relative;
  color: var(--ea-primary);
  background: linear-gradient(90deg, #f3f7ff, #f7f9ff);
}

.course-chapter-row--current::before {
  position: absolute;
  top: 0;
  bottom: 0;
  left: 0;
  width: 2px;
  background: var(--ea-primary);
  content: '';
}

.course-chapter-row__index {
  color: #64748b;
  font-variant-numeric: tabular-nums;
}

.course-chapter-row--current .course-chapter-row__index {
  color: var(--ea-primary);
}

.course-chapter-row__title {
  overflow: hidden;
  font-size: 14px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.course-chapter-row__status {
  display: inline-flex;
  justify-content: flex-end;
  color: #94a3b8;
  font-size: 18px;
}

.course-chapter-row__status--completed {
  color: #16b86a;
}

.course-chapter-row__status--current {
  color: var(--ea-primary);
}

.course-resource-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
  margin-top: 18px;
}

.course-resource-card {
  display: grid;
  grid-template-columns: 42px minmax(0, 1fr);
  gap: 4px 12px;
  align-items: center;
  min-height: 112px;
  padding: 18px;
  color: var(--ea-text-primary);
  text-align: left;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
  background: #fff;
}

.course-resource-card:hover:not(:disabled) {
  color: var(--ea-primary);
  border-color: #a9c2ff;
  background: var(--ea-primary-soft-2);
}

.course-resource-card .el-icon {
  grid-row: 1 / 3;
  color: var(--ea-primary);
  font-size: 29px;
}

.course-resource-card strong {
  font-size: 15px;
}

.course-resource-card span {
  color: var(--ea-text-secondary);
  font-size: 12px;
}

.course-reference-list {
  display: grid;
  gap: 0;
  margin: 14px 0 0;
  padding: 0;
  list-style: none;
}

.course-reference-list li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  min-height: 64px;
  padding: 12px 8px;
  border-top: 1px solid var(--ea-border-light);
}

.course-reference-list strong {
  font-size: 14px;
}

.course-reference-list p {
  margin: 4px 0 0;
  color: var(--ea-text-secondary);
  font-size: 13px;
}

.course-reference-list a {
  flex: 0 0 auto;
  color: var(--ea-primary);
  font-size: 13px;
}

.course-quality-panel .course-panel__heading {
  align-items: center;
}

.course-quality-badge {
  margin-left: auto;
  padding: 5px 11px;
  color: var(--ea-text-secondary);
  font-size: 12px;
  border-radius: 999px;
  background: var(--ea-bg-muted);
}

.course-quality-badge--success {
  color: #047857;
  background: #ecfdf3;
}

.course-quality-badge--warning {
  color: #9a5b00;
  background: #fff7e6;
}

.course-quality-badge--danger {
  color: #b42318;
  background: #fef3f2;
}

.course-quality-summary {
  margin: 18px 0 0 41px;
  color: var(--ea-text-secondary);
  font-size: 14px;
  line-height: 1.7;
}

.course-quality-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin: 18px 0 0 41px;
}

.course-quality-metrics div {
  padding: 12px;
  border-radius: 8px;
  background: var(--ea-bg-subtle);
}

.course-quality-metrics dt {
  color: var(--ea-text-secondary);
  font-size: 12px;
}

.course-quality-metrics dd {
  margin: 5px 0 0;
  font-size: 18px;
  font-weight: 650;
}

.course-quality-issues {
  display: grid;
  gap: 8px;
  margin: 18px 0 0 41px;
  padding: 0;
  list-style: none;
}

.course-quality-issues li {
  padding: 12px;
  border: 1px solid #f1dfbd;
  border-radius: 8px;
  background: #fffbf2;
}

.course-quality-issues strong,
.course-quality-issues span {
  display: block;
  font-size: 13px;
  line-height: 1.6;
}

.course-quality-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
}

.course-quality-issues span {
  color: var(--ea-text-secondary);
}

.course-preview-notice strong {
  color: #9a5b00;
}

.course-preview-notice p,
.course-empty-copy {
  margin: 8px 0 0;
  color: var(--ea-text-secondary);
  font-size: 13px;
  line-height: 1.6;
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
}

@media (max-width: 900px) {
  .course-detail-page {
    width: 100%;
  }

  .course-resource-grid {
    grid-template-columns: 1fr;
  }
}

@media (min-width: 1200px) {
  .course-detail-page {
    position: relative;
    left: 1.6px;
  }
}

@media (max-width: 640px) {
  .course-panel {
    padding: 16px;
  }

  .course-mastery,
  .course-goal-panel__copy,
  .course-quality-summary,
  .course-quality-metrics,
  .course-quality-issues {
    margin-left: 0;
  }

  .course-quality-metrics {
    grid-template-columns: 1fr;
  }
}
</style>
