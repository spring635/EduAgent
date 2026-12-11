<template>
  <div class="course-path-page">
    <div v-if="loading" class="course-path-skeleton" aria-label="正在加载学习路径">
      <el-skeleton :rows="12" animated />
    </div>

    <template v-else-if="learningPath">
      <CourseShellHeader
        :title="courseSummary.title"
        :summary="courseSummary.summary"
        :difficulty-label="courseSummary.difficultyLabel"
        :chapter-count="pathNodes.length"
        :current-chapter="currentChapterPosition"
        :progress="progress"
        active-tab="path"
        :is-preview="courseSummary.isPreview"
        @tab-change="handleTabChange"
      >
        <template #actions>
          <button
            type="button"
            class="course-primary-action"
            :disabled="isResourceBlocked"
            @click="handleContinueLearning"
          >
            {{ progress > 0 ? '继续学习' : '开始学习' }}
          </button>
        </template>
      </CourseShellHeader>

      <div
        v-if="showsAuditNotice"
        class="path-audit-notice"
        :class="{ 'path-audit-notice--blocked': isQualityRejected }"
        :role="isQualityRejected ? 'alert' : 'status'"
      >
        <strong>{{ auditTitle }}</strong>
        <span>{{ auditMessage }}</span>
        <span v-if="isResourceBlocked">{{ blockedExplanation }}</span>
      </div>

      <section v-if="courseStructureTags.length" class="path-contract-summary" aria-label="课程结构标签">
        <strong>课程结构标签</strong>
        <div>
          <StatusTag
            v-for="tag in courseStructureTags"
            :key="tag"
            :label="tag"
            type="default"
            size="sm"
          />
        </div>
      </section>

      <section class="path-content" aria-label="课程学习路径">
        <div class="path-timeline">
          <article
            v-for="(group, groupIndex) in pathGroups"
            :key="group.key"
            class="path-stage"
            :class="`path-stage--${group.status}`"
          >
            <div class="path-stage__rail" aria-hidden="true">
              <span class="path-stage__marker">
                <el-icon v-if="group.status === 'completed'"><CircleCheckFilled /></el-icon>
                <el-icon v-else-if="group.status === 'current'"><Reading /></el-icon>
                <el-icon v-else><MoreFilled /></el-icon>
              </span>
            </div>

            <div class="path-stage__card">
              <header class="path-stage__header">
                <h2>阶段{{ stageNumber(groupIndex) }} · {{ group.title }}</h2>
                <span class="path-stage__badge">{{ groupStatusLabel(group.status) }}</span>
              </header>

              <div class="path-stage__nodes">
                <div
                  v-for="node in group.nodes"
                  :key="node.order"
                  class="path-node"
                  :class="`path-node--${node.status}`"
                  :data-testid="`path-node-${node.order}`"
                  :data-status="node.status"
                >
                  <span class="path-node__icon" aria-hidden="true">
                    <el-icon v-if="node.status === 'completed'"><CircleCheck /></el-icon>
                    <el-icon v-else-if="node.status === 'current'"><VideoPlay /></el-icon>
                    <el-icon v-else><CircleCheck /></el-icon>
                  </span>
                  <span class="path-node__title">第{{ node.order }}章 · {{ node.title }}</span>
                  <span class="path-node__status">{{ nodeStatusLabel(node.status) }}</span>
                  <div v-if="hasNodeContractDetails(node)" class="path-node__contract">
                    <p v-if="node.goal">{{ node.goal }}</p>
                    <dl>
                      <div v-if="node.required_deliverable">
                        <dt>预期交付物</dt>
                        <dd>{{ node.required_deliverable }}</dd>
                      </div>
                      <div v-if="node.completion_criteria">
                        <dt>完成标准</dt>
                        <dd>{{ node.completion_criteria }}</dd>
                      </div>
                      <div v-if="node.recommended_minutes !== undefined">
                        <dt>建议用时</dt>
                        <dd>{{ node.recommended_minutes }} 分钟</dd>
                      </div>
                      <div v-if="getNextNodeTitle(node)">
                        <dt>衔接节点</dt>
                        <dd>下一节点：{{ getNextNodeTitle(node) }}</dd>
                      </div>
                    </dl>
                  </div>
                </div>
              </div>
            </div>
          </article>
        </div>

        <aside class="path-rationale" aria-label="路径安排说明">
          <header class="path-rationale__heading">
            <el-icon><MagicStick /></el-icon>
            <h2>为什么这样安排？</h2>
          </header>
          <p class="path-rationale__intro">
            {{ rationaleIntro }}
          </p>

          <div class="path-rationale__items">
            <article v-if="profile" class="path-rationale__item">
              <el-icon><User /></el-icon>
              <div>
                <h3>基于你的学习画像</h3>
                <p>{{ profileRationale }}</p>
              </div>
            </article>

            <article class="path-rationale__item">
              <el-icon><Aim /></el-icon>
              <div>
                <h3>依据课程结构</h3>
                <p>{{ structureRationale }}</p>
              </div>
            </article>

            <article class="path-rationale__item">
              <el-icon><TrendCharts /></el-icon>
              <div>
                <h3>循序渐进，稳步提升</h3>
                <p>{{ recommendationCopy }}</p>
              </div>
            </article>
          </div>

          <div class="path-rationale__tip">
            <el-icon><Reading /></el-icon>
            <div>
              <strong>小贴士</strong>
              <p>{{ tipCopy }}</p>
            </div>
          </div>
        </aside>
      </section>

      <section v-if="reviewReport" class="path-review-summary">
        <div>
          <StatusTag :label="reviewStatusLabel" :type="reviewStatusType" size="sm" />
          <StatusTag :label="`风险：${riskLabel}`" :type="riskStatusType" size="sm" />
        </div>
        <p data-testid="review-metrics-summary">{{ reviewSummary }}</p>
      </section>

      <GenerationSourceNotice
        class="path-source-notice"
        :summary="learningPath.generation_source"
        visibility="user-safe"
      />
    </template>

    <EmptyState
      v-else
      :title="errorMessage ? '学习路径加载失败' : '暂无学习路径'"
      :description="errorMessage || '当前课程还没有可展示的学习路径。'"
    >
      <template #action>
        <button type="button" class="course-primary-action" @click="loadLearningPath(routeCourseId)">
          重新加载
        </button>
      </template>
    </EmptyState>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Aim,
  CircleCheck,
  CircleCheckFilled,
  MagicStick,
  MoreFilled,
  Reading,
  TrendCharts,
  User,
  VideoPlay,
} from '@element-plus/icons-vue'
import EmptyState from '@/components/common/EmptyState.vue'
import GenerationSourceNotice from '@/components/common/GenerationSourceNotice.vue'
import StatusTag from '@/components/common/StatusTag.vue'
import CourseShellHeader from '@/components/course/CourseShellHeader.vue'
import { courseApi } from '@/api/course'
import { profileApi } from '@/api/profile'
import { coursePathVisualFixture } from '@/data/course-page-fixtures'
import { resolveVisualFixture } from '@/utils/visual-fixture'
import type {
  CourseLearningPathResult,
  CoursePackage,
  CoursePathNode,
  CourseReviewReport,
} from '@/api/course'
import type { CourseShellTab } from '@/components/course/CourseShellHeader.vue'
import type { ProfileResult } from '@/types/profile'

type PathGroupStatus = CoursePathNode['status']

interface PathNodeView extends CoursePathNode {
  moduleTitle: string
  keyPoints: string[]
}

interface PathGroup {
  key: string
  title: string
  status: PathGroupStatus
  nodes: PathNodeView[]
}

const route = useRoute()
const router = useRouter()

const routeCourseId = computed(() => Number(route.params.courseId))
const visualFixture = computed(() => resolveVisualFixture(route.query?.__visual))
const coursePackage = ref<CoursePackage | null>(null)
const learningPath = ref<CourseLearningPathResult | null>(null)
const profile = ref<ProfileResult | null>(null)
const reviewReport = ref<CourseReviewReport | null>(null)
const loading = ref(false)
const errorMessage = ref('')
let requestSeq = 0

watch(
  [routeCourseId, visualFixture],
  ([courseId]) => {
    void loadLearningPath(courseId)
  },
  { immediate: true },
)

const pathNodes = computed<PathNodeView[]>(() => {
  const chapters = coursePackage.value?.view?.chapters ?? []
  return [...(learningPath.value?.path_nodes ?? [])]
    .sort((left, right) => left.order - right.order)
    .map((node) => {
      const chapter = chapters[node.order - 1]
      return {
        ...node,
        moduleTitle: chapter?.moduleTitle?.trim() || '学习阶段',
        keyPoints: chapter?.keyPoints?.filter(Boolean) ?? [],
      }
    })
})

const pathGroups = computed<PathGroup[]>(() => {
  const groups = new Map<string, PathNodeView[]>()
  pathNodes.value.forEach((node) => {
    const key = node.moduleTitle
    const nodes = groups.get(key) ?? []
    nodes.push(node)
    groups.set(key, nodes)
  })

  return [...groups.entries()].map(([title, nodes], index) => ({
    key: `${index}-${title}`,
    title,
    status: getGroupStatus(nodes),
    nodes,
  }))
})
const courseStructureTags = computed(() => (
  Array.from(new Set(pathNodes.value.flatMap((node) => node.knowledge_tags ?? [])))
))
const qualityStatus = computed(() => reviewReport.value?.quality_status ?? reviewReport.value?.review_status)
const isQualityRejected = computed(() => qualityStatus.value === 'rejected')
const isPreviewResource = computed(() => (
  reviewReport.value?.is_preview === true || String(qualityStatus.value).startsWith('preview_')
))
const isResourceBlocked = computed(() => (
  reviewReport.value?.can_start_learning === false || isQualityRejected.value
))
const showsAuditNotice = computed(() => (
  isResourceBlocked.value || isPreviewResource.value || qualityStatus.value === 'warning'
))
const auditTitle = computed(() => {
  if (isQualityRejected.value) return '审核未通过'
  if (isPreviewResource.value) return '课程预览版'
  if (isResourceBlocked.value) return '当前暂不可学习'
  return '审核提示'
})
const auditMessage = computed(() => (
  reviewReport.value?.quality_message
  || (isQualityRejected.value ? '该学习路径未通过质量审核。' : '该学习路径包含需要留意的审核风险。')
))
const blockedExplanation = computed(() => (
  isPreviewResource.value
    ? '预览路径仅供确认课程方向，生成正式课程后才可推进学习节点。'
    : '当前仅可查看学习路径，暂不能开始或推进学习节点。'
))
const reviewSummary = computed(() => {
  if (!reviewReport.value) return ''
  if (reviewReport.value.metrics_status === 'measured') return reviewReport.value.summary
  if (reviewReport.value.metrics_status === 'not_measured') return '审核指标尚未测量，当前不提供固定测量结论。'
  return '审核指标暂不可用，当前不提供固定测量结论。'
})
const reviewStatusLabel = computed(() => ({
  pending: '待审核', passed: '已通过', warning: '有风险', rejected: '未通过',
} as Record<string, string>)[reviewReport.value?.review_status ?? 'pending'] ?? reviewReport.value?.review_status ?? '待审核')
const reviewStatusType = computed(() => {
  if (reviewReport.value?.review_status === 'passed') return 'success'
  if (reviewReport.value?.review_status === 'rejected') return 'danger'
  return 'warning'
})
const riskLabel = computed(() => ({
  low: '低', medium: '中', high: '高', not_measured: '尚未测量',
}[reviewReport.value?.risk_level ?? 'not_measured'] ?? reviewReport.value?.risk_level ?? '尚未测量'))
const riskStatusType = computed(() => {
  if (reviewReport.value?.risk_level === 'low') return 'success'
  if (reviewReport.value?.risk_level === 'high') return 'danger'
  if (reviewReport.value?.risk_level === 'not_measured') return 'default'
  return 'warning'
})

const completedCount = computed(() => pathNodes.value.filter((node) => node.status === 'completed').length)
const progress = computed(() => (
  pathNodes.value.length ? (completedCount.value / pathNodes.value.length) * 100 : 0
))
const currentChapterPosition = computed(() => {
  const currentIndex = pathNodes.value.findIndex((node) => node.status === 'current')
  if (currentIndex >= 0) return currentIndex + 1
  return Math.min(pathNodes.value.length, Math.max(0, completedCount.value))
})

const courseSummary = computed(() => {
  const packageValue = coursePackage.value
  const basicInfo = packageValue?.view?.basicInfo
  return {
    title: basicInfo?.title || packageValue?.title || '课程',
    summary: basicInfo?.summary || packageValue?.summary || '课程简介暂未提供。',
    difficultyLabel: basicInfo?.difficultyLabel || difficultyLabel(packageValue?.difficulty),
    isPreview: Boolean(basicInfo?.isPreview || packageValue?.is_preview || packageValue?.course_variant === 'preview'),
  }
})

const moduleTitles = computed(() => pathGroups.value.map((group) => group.title))
const profileRationale = computed(() => {
  if (!profile.value) return ''
  const strongPoint = profile.value.ability_profile.strong_points.find(Boolean)
  const goal = profile.value.goal_summary?.trim().replace(/[。．.]+$/u, '')
  if (strongPoint && goal) return `你具备${strongPoint}基础，当前目标是${goal}。`
  if (strongPoint) return `课程安排会衔接你已有的${strongPoint}基础。`
  if (goal) return `课程顺序围绕你的目标“${goal}”展开。`
  return '已结合当前可用的学习画像信息安排课程顺序。'
})
const structureRationale = computed(() => {
  const titles = moduleTitles.value.filter((title) => title !== '学习阶段')
  if (titles.length) return `课程按${titles.join('、')}组织，阶段名称来自当前课程结构。`
  return '当前课程未提供阶段名称，因此按章节顺序组织为中性的学习阶段。'
})
const recommendationCopy = computed(() => (
  learningPath.value?.next_recommendation?.trim()
  || '建议按当前章节顺序学习，完成本阶段后再进入下一阶段。'
))
const rationaleIntro = computed(() => (
  profile.value
    ? 'EduAgent 根据当前课程结构与可用的学习画像，为你呈现这条学习路径。'
    : 'EduAgent 根据当前课程返回的真实阶段与章节顺序，为你呈现这条学习路径。'
))
const tipCopy = computed(() => (
  learningPath.value?.next_recommendation?.trim()
  || '建议按顺序完成当前阶段内容，巩固基础后再继续学习。'
))

async function loadLearningPath(courseId: number) {
  const requestId = ++requestSeq
  loading.value = true
  errorMessage.value = ''
  coursePackage.value = null
  learningPath.value = null
  profile.value = null
  reviewReport.value = null

  if (visualFixture.value === 'course-path') {
    const fixture = cloneFixture(coursePathVisualFixture)
    coursePackage.value = fixture.coursePackage
    learningPath.value = fixture.learningPath
    profile.value = fixture.profile
    loading.value = false
    return
  }

  if (!Number.isFinite(courseId) || courseId <= 0) {
    errorMessage.value = '课程参数无效，请返回我的课程重新选择。'
    loading.value = false
    return
  }

  // The route is authenticated by the router. Keep profile enrichment optional so
  // a missing or expired profile never blocks the authoritative learning path.
  const profileRequest = typeof courseApi.getCoursePackage === 'function'
    ? profileApi.getMyProfile().catch(() => null)
    : Promise.resolve(null)

  try {
    const packageRequest = typeof courseApi.getCoursePackage === 'function'
      ? courseApi.getCoursePackage(courseId).catch(() => null)
      : Promise.resolve(null)
    const reviewRequest = typeof courseApi.getCourseReviewReport === 'function'
      ? courseApi.getCourseReviewReport(courseId).catch(() => null)
      : Promise.resolve(null)
    const [packageResult, pathResult, profileResult, reportResult] = await Promise.all([
      packageRequest,
      courseApi.getCourseLearningPath(courseId),
      profileRequest,
      reviewRequest,
    ])
    if (requestId !== requestSeq) return
    coursePackage.value = packageResult
    learningPath.value = pathResult
    profile.value = profileResult
    reviewReport.value = reportResult
  } catch {
    if (requestId !== requestSeq) return
    errorMessage.value = '学习路径加载失败，请稍后重试。'
  } finally {
    if (requestId === requestSeq) loading.value = false
  }
}

function cloneFixture<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

function getGroupStatus(nodes: PathNodeView[]): PathGroupStatus {
  if (nodes.every((node) => node.status === 'completed')) return 'completed'
  if (nodes.some((node) => node.status === 'current')) return 'current'
  return 'pending'
}

function stageNumber(index: number) {
  return ['一', '二', '三', '四', '五', '六', '七', '八', '九', '十'][index] ?? String(index + 1)
}

function groupStatusLabel(status: PathGroupStatus) {
  if (status === 'completed') return '已完成'
  if (status === 'current') return '学习中'
  return '未开始'
}

function nodeStatusLabel(status: CoursePathNode['status']) {
  if (status === 'completed') return '已完成'
  if (status === 'current') return '学习中'
  return '未开始'
}

function hasNodeContractDetails(node: CoursePathNode) {
  return Boolean(
    node.goal
    || node.required_deliverable
    || node.completion_criteria
    || node.recommended_minutes !== undefined
    || node.next_node_id,
  )
}

function getNextNodeTitle(node: CoursePathNode) {
  if (!node.next_node_id) return ''
  return pathNodes.value.find((item) => item.node_id === node.next_node_id)?.title ?? node.next_node_id
}

function difficultyLabel(difficulty: CoursePackage['difficulty'] | undefined) {
  const labels: Record<string, string> = {
    beginner: '入门',
    easy: '入门',
    intermediate: '进阶',
    medium: '进阶',
    advanced: '高级',
    hard: '高级',
  }
  return difficulty ? labels[String(difficulty)] ?? String(difficulty) : '难度未提供'
}

function handleTabChange(tab: CourseShellTab) {
  if (tab === 'path') return
  const courseId = coursePackage.value?.course_id ?? routeCourseId.value
  if (tab === 'overview') {
    router.push(`/courses/${courseId}`)
    return
  }
  router.push({ path: `/courses/${courseId}`, query: { tab } })
}

function handleContinueLearning() {
  const courseId = coursePackage.value?.course_id ?? routeCourseId.value
  router.push(`/courses/${courseId}/slides`)
}
</script>

<style scoped lang="scss">
.course-path-page {
  width: min(100%, 1146px);
  margin: 0 auto;
  color: var(--ea-text-primary);
}

.course-path-skeleton {
  min-height: 760px;
  padding: 30px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-card);
  background: #fff;
}

.course-primary-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 45px;
  padding: 0 28px;
  color: #fff;
  border-radius: 7px;
  background: var(--ea-primary);
  font-size: 15px;
  font-weight: 600;
  transition: 0.18s ease;
}

.course-primary-action:hover:not(:disabled) {
  background: var(--ea-primary-hover);
}

.course-primary-action:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.path-content {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(300px, 1fr);
  gap: 24px;
  align-items: start;
  margin-top: 22px;
  padding-bottom: 8px;
}

.path-timeline {
  display: grid;
  gap: 18px;
}

.path-stage {
  display: grid;
  grid-template-columns: 46px minmax(0, 1fr);
  min-width: 0;
}

.path-stage__rail {
  position: relative;
  display: flex;
  justify-content: flex-start;
}

.path-stage__rail::after {
  position: absolute;
  top: 34px;
  bottom: -18px;
  left: 17px;
  width: 1px;
  background: var(--ea-border);
  content: '';
}

.path-stage:last-child .path-stage__rail::after {
  display: none;
}

.path-stage__marker {
  position: relative;
  z-index: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  color: #7d8ba5;
  border: 1px solid #adbad0;
  border-radius: 50%;
  background: #fff;
  font-size: 18px;
}

.path-stage--completed .path-stage__marker {
  color: #fff;
  border-color: #25ad71;
  background: #25ad71;
}

.path-stage--current .path-stage__marker {
  color: #fff;
  border-color: var(--ea-primary);
  background: var(--ea-primary);
  box-shadow: 0 0 0 4px var(--ea-primary-soft-2);
}

.path-stage__card,
.path-rationale {
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
  background: #fff;
  box-shadow: var(--ea-shadow-xs);
}

.path-stage__card {
  overflow: hidden;
  padding: 0 14px 8px;
}

.path-stage__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  min-height: 47px;
  padding: 0 6px;
}

.path-stage__header h2 {
  margin: 0;
  color: var(--ea-text-primary);
  font-size: 15px;
  font-weight: 650;
}

.path-stage__badge {
  flex: 0 0 auto;
  padding: 4px 10px;
  color: #667085;
  border-radius: 999px;
  background: #f2f4f7;
  font-size: 11px;
}

.path-stage--completed .path-stage__badge {
  color: #087f5b;
  background: #eafaf2;
}

.path-stage--current .path-stage__badge {
  color: var(--ea-primary);
  background: var(--ea-primary-soft-2);
}

.path-stage__nodes {
  overflow: hidden;
  border: 1px solid var(--ea-border-light);
  border-radius: 6px;
}

.path-node {
  display: grid;
  grid-template-columns: 24px minmax(0, 1fr) auto;
  gap: 10px;
  align-items: center;
  min-height: 36px;
  padding: 0 12px;
  color: var(--ea-text-primary);
  border-bottom: 1px solid var(--ea-border-light);
  font-size: 13px;
}

.path-node:last-child {
  border-bottom: 0;
}

.path-node--current {
  color: var(--ea-primary);
  border: 1px solid var(--ea-primary);
  background: var(--ea-primary-soft-2);
}

.path-node__icon {
  display: inline-flex;
  color: #9aa7bd;
  font-size: 17px;
}

.path-node--completed .path-node__icon {
  color: #25ad71;
}

.path-node--current .path-node__icon {
  color: var(--ea-primary);
}

.path-node__title {
  overflow: hidden;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.path-node__status {
  color: #7d8ba5;
  font-size: 12px;
}

.path-node--current .path-node__status {
  color: var(--ea-primary);
}

.path-audit-notice,
.path-contract-summary,
.path-review-summary {
  margin-top: 16px;
  padding: 14px 18px;
  border: 1px solid #f3c969;
  border-radius: 8px;
  background: #fffaf0;
}

.path-audit-notice {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  color: var(--ea-text-secondary);
}

.path-audit-notice strong { color: #b46b05; }
.path-audit-notice--blocked { border-color: #f2a7a7; background: #fff6f6; }
.path-audit-notice--blocked strong { color: #b42318; }

.path-contract-summary,
.path-review-summary { border-color: var(--ea-border); background: #fff; }
.path-contract-summary > div,
.path-review-summary > div { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
.path-review-summary p { margin: 10px 0 0; color: var(--ea-text-secondary); }

.path-node__contract {
  grid-column: 2 / -1;
  padding: 4px 0 10px;
  color: var(--ea-text-secondary);
  line-height: 1.6;
}

.path-node__contract p { margin: 0 0 8px; }
.path-node__contract dl { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 18px; margin: 0; }
.path-node__contract dt { color: #7d8ba5; font-size: 11px; }
.path-node__contract dd { margin: 2px 0 0; }

.path-rationale {
  position: sticky;
  top: 88px;
  padding: 22px 20px 18px;
}

.path-rationale__heading {
  display: flex;
  align-items: center;
  gap: 12px;
}

.path-rationale__heading .el-icon {
  color: var(--ea-primary);
  font-size: 21px;
}

.path-rationale__heading h2 {
  margin: 0;
  font-size: 17px;
  font-weight: 650;
}

.path-rationale__intro {
  margin: 12px 0 0;
  color: var(--ea-text-secondary);
  font-size: 13px;
  line-height: 1.75;
}

.path-rationale__items {
  display: grid;
  gap: 21px;
  margin-top: 22px;
}

.path-rationale__item {
  display: grid;
  grid-template-columns: 34px minmax(0, 1fr);
  gap: 12px;
}

.path-rationale__item > .el-icon {
  color: var(--ea-primary);
  font-size: 25px;
}

.path-rationale__item h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
}

.path-rationale__item p {
  margin: 7px 0 0;
  color: var(--ea-text-secondary);
  font-size: 12px;
  line-height: 1.75;
}

.path-rationale__tip {
  display: grid;
  grid-template-columns: 24px minmax(0, 1fr);
  gap: 10px;
  margin-top: 22px;
  padding: 12px;
  color: var(--ea-text-secondary);
  border-radius: 7px;
  background: #f6f8fb;
}

.path-rationale__tip .el-icon {
  margin-top: 2px;
  color: var(--ea-primary);
  font-size: 17px;
}

.path-rationale__tip strong {
  color: var(--ea-text-primary);
  font-size: 13px;
}

.path-rationale__tip p {
  margin: 4px 0 0;
  font-size: 11px;
  line-height: 1.6;
}

.path-source-notice {
  margin-top: 48px;
}

@media (max-width: 900px) {
  .course-path-page {
    width: 100%;
  }

  .path-content {
    grid-template-columns: 1fr;
  }

  .path-rationale {
    position: static;
  }
}

@media (min-width: 1200px) {
  .course-path-page {
    position: relative;
    left: 1.6px;
  }
}

@media (max-width: 640px) {
  .path-stage {
    grid-template-columns: 36px minmax(0, 1fr);
  }

  .path-stage__marker {
    width: 28px;
    height: 28px;
    font-size: 15px;
  }

  .path-stage__rail::after {
    top: 28px;
    left: 14px;
  }

  .path-node {
    grid-template-columns: 20px minmax(0, 1fr);
  }

  .path-node__status {
    display: none;
  }
}
</style>
