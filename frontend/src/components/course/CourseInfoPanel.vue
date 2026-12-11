<template>
  <div
    class="course-info-panel"
    :class="{ 'is-expanded': isOpen }"
    data-testid="course-info-panel"
  >
    <!-- Trigger bar (always visible) -->
    <button
      type="button"
      class="course-info-panel__trigger"
      @click="toggle"
      :aria-expanded="isOpen"
      :aria-label="isOpen ? '收起课程信息' : '展开课程信息'"
    >
      <el-icon><Reading /></el-icon>
      <span>课程信息</span>
      <el-icon class="course-info-panel__chevron" :class="{ 'is-up': isOpen }"><ArrowDown /></el-icon>
    </button>

    <!-- Expandable body -->
    <div class="course-info-panel__body-wrapper">
      <div class="course-info-panel__body">
      <!-- Tab bar -->
      <div class="course-info-panel__tabs" role="tablist">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          type="button"
          class="course-info-panel__tab"
          :class="{ 'is-active': activeTab === tab.key }"
          role="tab"
          :aria-selected="activeTab === tab.key"
          @click="handleTabClick(tab.key)"
        >
          <el-icon v-if="tab.key === 'overview'"><Reading /></el-icon>
          <el-icon v-else-if="tab.key === 'path'"><Guide /></el-icon>
          <el-icon v-else-if="tab.key === 'resources'"><Collection /></el-icon>
          <el-icon v-else><CircleCheck /></el-icon>
          <span>{{ tab.label }}</span>
        </button>
        <button
          type="button"
          class="course-info-panel__collapse-btn"
          @click="toggle"
          aria-label="收起课程信息"
        >
          <el-icon><ArrowUp /></el-icon>
        </button>
      </div>

      <!-- Tab content -->
      <div class="course-info-panel__content">
        <div v-if="loading" class="course-info-panel__loading">
          <el-skeleton :rows="6" animated />
        </div>

        <template v-else-if="course">
          <!-- Overview -->
          <div v-if="activeTab === 'overview'" class="course-info-tab course-overview">
            <article class="course-info-card">
              <header class="course-info-card__header">
                <el-icon><Aim /></el-icon>
                <h3>课程目标</h3>
              </header>
              <p class="course-info-card__text">{{ courseGoal }}</p>
              <div v-if="masteryTags.length" class="course-mastery">
                <strong>你将掌握：</strong>
                <span v-for="tag in masteryTags" :key="tag" class="course-mastery__tag">{{ tag }}</span>
              </div>
            </article>

            <article class="course-info-card">
              <header class="course-info-card__header">
                <el-icon><CircleCheck /></el-icon>
                <div>
                  <h3>{{ qualityLabel }}</h3>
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
                  <dd>{{ courseStructureTagsLabel }}</dd>
                </div>
              </dl>
            </article>

            <article v-if="course.handout" class="course-info-card">
              <header class="course-info-card__header">
                <el-icon><Document /></el-icon>
                <div>
                  <h3>结构化讲义</h3>
                  <p>{{ course.handout.title }}：{{ course.handout.summary }}</p>
                </div>
              </header>
              <section
                v-for="chapter in course.handout.chapters.slice(0, 3)"
                :key="chapter.chapter_id"
                class="course-handout-chapter"
              >
                <h4>{{ chapter.title }}</h4>
                <p>{{ chapter.explanation }}</p>
              </section>
              <p v-if="course.handout.chapters.length > 3" class="course-handout-more">
                共 {{ course.handout.chapters.length }} 个章节……
              </p>
            </article>

            <article class="course-info-card">
              <header class="course-info-card__header">
                <el-icon><List /></el-icon>
                <h3>课程章节（{{ course.chapters.length }}）</h3>
              </header>
              <div v-if="course.chapters.length" class="course-chapter-list">
                <div
                  v-for="(chapter, index) in course.chapters.slice(0, 8)"
                  :key="chapter.id"
                  class="course-chapter-row"
                  :class="{ 'course-chapter-row--current': chapter.status === 'current' }"
                >
                  <span class="course-chapter-row__index">{{ String(index + 1).padStart(2, '0') }}</span>
                  <span class="course-chapter-row__title">{{ chapter.title }}</span>
                  <span class="course-chapter-row__status">
                    <el-icon v-if="chapter.status === 'completed'"><CircleCheckFilled /></el-icon>
                    <el-icon v-else-if="chapter.status === 'current'"><VideoPlay /></el-icon>
                    <el-icon v-else><CircleCheck /></el-icon>
                  </span>
                </div>
              </div>
            </article>
          </div>

          <!-- Learning Path -->
          <div v-else-if="activeTab === 'path'" class="course-info-tab course-path">
            <div v-if="pathLoading" class="course-info-panel__loading">
              <el-skeleton :rows="8" animated />
            </div>

            <template v-else-if="pathNodes.length">
              <article class="course-info-card">
                <header class="course-info-card__header">
                  <el-icon><Guide /></el-icon>
                  <div>
                    <h3>学习路径</h3>
                    <p>共 {{ pathNodes.length }} 个学习节点</p>
                  </div>
                </header>

                <div class="path-node-list">
                  <div
                    v-for="(node, idx) in pathNodes"
                    :key="node.order ?? idx"
                    class="path-node-item"
                    :class="`path-node-item--${node.status}`"
                  >
                    <div class="path-node-item__icon">
                      <el-icon v-if="node.status === 'completed'"><CircleCheckFilled /></el-icon>
                      <el-icon v-else-if="node.status === 'current'"><VideoPlay /></el-icon>
                      <el-icon v-else><CircleCheck /></el-icon>
                    </div>
                    <div class="path-node-item__body">
                      <div class="path-node-item__head">
                        <span class="path-node-item__order">第{{ node.order }}章</span>
                        <span class="path-node-item__status">{{ nodeStatusLabel(node.status) }}</span>
                      </div>
                      <h4 class="path-node-item__title">{{ node.title }}</h4>
                      <p v-if="node.goal" class="path-node-item__goal">{{ node.goal }}</p>
                      <div v-if="node.completion_criteria" class="path-node-item__criteria">
                        <strong>完成标准：</strong>{{ node.completion_criteria }}
                      </div>
                    </div>
                  </div>
                </div>
              </article>
            </template>

            <div v-else class="course-info-panel__empty">
              <el-empty description="暂无学习路径" />
            </div>
          </div>

          <!-- Resources -->
          <div v-else-if="activeTab === 'resources'" class="course-info-tab course-resources">
            <article class="course-info-card">
              <header class="course-info-card__header">
                <el-icon><Collection /></el-icon>
                <div>
                  <h3>学习资源</h3>
                  <p>来自当前课程的真实资源数量。</p>
                </div>
              </header>

              <div class="course-resource-grid">
                <button
                  type="button"
                  class="course-resource-card"
                  :disabled="course.slides.length === 0"
                  @click="handleOpenResource('slides')"
                >
                  <el-icon><Document /></el-icon>
                  <strong>课件播放器</strong>
                  <span>{{ course.slides.length ? `${course.slides.length} 页课件` : '暂无课件' }}</span>
                </button>
                <button
                  type="button"
                  class="course-resource-card"
                  :disabled="course.practices.length === 0"
                  @click="handleOpenResource('practice')"
                >
                  <el-icon><EditPen /></el-icon>
                  <strong>实操练习</strong>
                  <span>{{ course.practices.length ? `${course.practices.length} 项任务` : '暂无实操' }}</span>
                </button>
                <button
                  type="button"
                  class="course-resource-card"
                  @click="handleOpenResource('test')"
                >
                  <el-icon><Tickets /></el-icon>
                  <strong>课程测试</strong>
                  <span>进入后读取真实题目</span>
                </button>
              </div>
            </article>

            <article v-if="course.resources.length" class="course-info-card">
              <header class="course-info-card__header">
                <el-icon><Reading /></el-icon>
                <h3>推荐资料</h3>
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
          </div>

          <!-- Quality -->
          <div v-else-if="activeTab === 'quality'" class="course-info-tab course-quality">
            <article class="course-info-card">
              <header class="course-info-card__header">
                <el-icon><CircleCheck /></el-icon>
                <div>
                  <h3>质量审核</h3>
                  <p>只展示与学习决策相关的审核结论。</p>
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
                <li v-for="(issue, idx) in course.review.issues" :key="idx">
                  <strong>{{ issue.description }}</strong>
                  <span v-if="issue.suggestion">{{ issue.suggestion }}</span>
                </li>
              </ul>
            </article>
          </div>
        </template>

          <div v-else-if="errorMessage" class="course-info-panel__error">
            <p>{{ errorMessage }}</p>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  Aim,
  ArrowDown,
  ArrowUp,
  CircleCheck,
  CircleCheckFilled,
  Collection,
  Document,
  EditPen,
  Guide,
  List,
  Reading,
  Tickets,
  VideoPlay,
} from '@element-plus/icons-vue'
import { ElSkeleton } from 'element-plus'
import { courseApi } from '@/api/course'
import type { CourseDetailView, CoursePathNode } from '@/api/course'
import { ApiRequestError } from '@/api/request'

type InfoTab = 'overview' | 'path' | 'resources' | 'quality'

const props = withDefaults(defineProps<{
  courseId: number
  expanded?: boolean
}>(), {
  expanded: false,
})

const emit = defineEmits<{
  'update:expanded': [value: boolean]
}>()

const router = useRouter()

const isOpen = ref(props.expanded)
const activeTab = ref<InfoTab>('overview')
const course = ref<CourseDetailView | null>(null)
const pathNodes = ref<CoursePathNode[]>([])
const pathLoading = ref(false)
const pathLoaded = ref(false)
const loading = ref(false)
const errorMessage = ref('')
let detailLoaded = false

const tabs: Array<{ key: InfoTab; label: string }> = [
  { key: 'overview', label: '课程概览' },
  { key: 'path', label: '学习路径' },
  { key: 'resources', label: '课程资源' },
  { key: 'quality', label: '质量与来源' },
]

function toggle() {
  isOpen.value = !isOpen.value
  emit('update:expanded', isOpen.value)
  if (isOpen.value) {
    void loadDetail()
  }
}

function handleTabClick(tab: InfoTab) {
  activeTab.value = tab
  if (tab === 'path' && !pathLoaded.value) {
    void loadLearningPath()
  }
}

function handleOpenResource(resource: 'slides' | 'practice' | 'test') {
  router.push(`/courses/${props.courseId}/${resource}`)
}

async function loadDetail() {
  if (detailLoaded || loading.value) return
  if (!Number.isFinite(props.courseId) || props.courseId <= 0) return
  loading.value = true
  errorMessage.value = ''
  try {
    const [pkg, slides, practice, learningPath, review] = await Promise.all([
      courseApi.getCoursePackage(props.courseId),
      courseApi.getCourseSlides(props.courseId),
      courseApi.getPracticeGuide(props.courseId).catch(() => undefined),
      courseApi.getCourseLearningPath(props.courseId).catch(() => undefined),
      courseApi.getCourseReviewReport(props.courseId).catch(() => undefined),
    ])
    course.value = courseApi.toCourseDetailView({
      coursePackage: pkg,
      slidesResult: slides,
      practiceGuide: practice,
      learningPath,
      reviewReport: review,
    })
    detailLoaded = true
    if (learningPath?.path_nodes?.length) {
      pathNodes.value = learningPath.path_nodes
      pathLoaded.value = true
    }
  } catch (error) {
    if (error instanceof ApiRequestError && error.status === 404) {
      errorMessage.value = '课程不存在或已被移除。'
    } else {
      errorMessage.value = error instanceof Error ? error.message : '课程信息加载失败。'
    }
  } finally {
    loading.value = false
  }
}

async function loadLearningPath() {
  if (pathLoaded.value || pathLoading.value) return
  pathLoading.value = true
  try {
    const result = await courseApi.getCourseLearningPath(props.courseId)
    pathNodes.value = result?.path_nodes ?? []
    pathLoaded.value = true
  } catch {
    pathNodes.value = []
  } finally {
    pathLoading.value = false
  }
}

// If expanded prop changes externally, sync
watch(() => props.expanded, (val) => {
  isOpen.value = val
  if (val) void loadDetail()
}, { immediate: true })

const courseGoal = computed(() => {
  if (!course.value) return '课程目标暂未提供。'
  const firstObjective = course.value.chapterContents[0]?.learningObjectives.find((item) => item.trim())
  return firstObjective ?? course.value.basicInfo.summary ?? '课程目标暂未提供。'
})

const masteryTags = computed(() => {
  if (!course.value) return []
  const values = [
    ...(course.value.basicInfo.tags ?? []),
    ...(course.value.chapterContents[0]?.keyPoints ?? []),
    ...(course.value.chapters.flatMap((ch) => ch.keyPoints ?? [])),
  ]
  return [...new Set(values.map((item) => item.trim()).filter(Boolean))].slice(0, 8)
})

const learnerSegmentLabel = computed(() => {
  const segment = course.value?.basicInfo.learnerSegment
  const labels: Record<string, string> = {
    beginner_student: '零基础学生',
    backend_developer: '后端开发者',
    knowledge_operator: '知识运营人员',
  }
  return segment ? labels[segment] ?? segment : '暂未提供'
})

const courseStructureTagsLabel = computed(() => {
  const tags = course.value?.courseStructureTags
  return tags?.length ? tags.join('、') : '暂未提供'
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

function nodeStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    completed: '已完成',
    current: '进行中',
    locked: '未解锁',
    upcoming: '即将开始',
  }
  return labels[status] ?? status
}

const reviewMetrics = computed(() => {
  const coverage = course.value?.review?.assessmentCoverage
  if (!coverage) return []
  return [
    { label: '完整章节', value: String(coverage.full_chapters) },
    { label: '已覆盖章节', value: String(coverage.covered_chapters) },
    { label: '摘要章节', value: String(coverage.summary_chapters) },
  ]
})
</script>

<style scoped lang="scss">
.course-info-panel {
  width: 100%;
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.06);
  overflow: hidden;
}

.course-info-panel__trigger {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  width: 100%;
  padding: 10px 16px;
  border: none;
  background: #f8fafc;
  color: #64748b;
  font-size: 13px;
  cursor: pointer;
  transition: background 0.2s, color 0.2s;

  &:hover {
    background: #eef2ff;
    color: #6366f1;
  }
}

.course-info-panel__chevron {
  transition: transform 0.3s ease;
  font-size: 14px;

  &.is-up {
    transform: rotate(180deg);
  }
}

/* Body fills available height (controlled by parent for smooth transition) */
.course-info-panel__body-wrapper {
  display: flex;
  flex-direction: column;
  width: 100%;
  min-height: 320px;
  max-height: calc(100vh - 200px);
}

.course-info-panel__body {
  display: flex;
  flex-direction: column;
  width: 100%;
  flex: 1;
  min-height: 0;
}

.course-info-panel__tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 0 12px;
  border-bottom: 1px solid var(--ea-border-light);
  background: #f8fafc;
}

.course-info-panel__tab {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 12px 16px;
  border: none;
  background: none;
  color: #64748b;
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
  border-bottom: 2px solid transparent;
  margin-bottom: -1px;
  transition: color 0.2s, border-color 0.2s;

  &:hover {
    color: var(--ea-primary);
  }

  &.is-active {
    color: var(--ea-primary);
    border-bottom-color: var(--ea-primary);
  }
}

.course-info-panel__collapse-btn {
  margin-left: auto;
  padding: 8px 12px;
  border: none;
  background: none;
  color: #94a3b8;
  cursor: pointer;
  transition: color 0.2s;

  &:hover {
    color: var(--ea-primary);
  }
}

.course-info-panel__content {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 20px 24px;
  scrollbar-width: thin;
  scrollbar-color: var(--ea-border) transparent;

  &::-webkit-scrollbar {
    width: 6px;
  }
  &::-webkit-scrollbar-track {
    background: transparent;
  }
  &::-webkit-scrollbar-thumb {
    background: var(--ea-border);
    border-radius: 3px;
  }
}

.course-info-panel__loading,
.course-info-panel__error {
  padding: 24px;
}

.course-info-panel__error {
  color: #b42318;
  text-align: center;
}

/* ---- Tab content layout ---- */
.course-info-tab {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.course-info-card {
  padding: 18px 20px;
  border: 1px solid var(--ea-border-light);
  border-radius: 10px;
  background: #fff;
}

.course-info-card__header {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 12px;
  color: var(--ea-primary);

  h3 {
    margin: 0;
    font-size: 16px;
    font-weight: 600;
    color: #0f172a;
  }

  p {
    margin: 2px 0 0;
    font-size: 13px;
    color: #64748b;
  }
}

.course-info-card__text {
  margin: 0;
  line-height: 1.7;
  color: #334155;
}

/* Mastery tags */
.course-mastery {
  margin-top: 12px;

  strong {
    display: block;
    margin-bottom: 6px;
    font-size: 13px;
    color: #475569;
  }
}

.course-mastery__tag {
  display: inline-block;
  margin: 3px 6px 3px 0;
  padding: 3px 10px;
  background: var(--ea-primary-soft-2);
  color: var(--ea-primary);
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
}

/* Audit meta */
.course-audit-meta {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 12px;
  margin: 0;

  dt {
    margin: 0 0 4px;
    font-size: 12px;
    color: #94a3b8;
  }
  dd {
    margin: 0;
    font-size: 14px;
    color: #334155;
    font-weight: 500;
  }
}

/* Handout */
.course-handout-chapter {
  padding: 10px 0;
  border-bottom: 1px dashed var(--ea-border-light);

  &:last-child {
    border-bottom: none;
  }

  h4 {
    margin: 0 0 6px;
    font-size: 14px;
    font-weight: 600;
    color: #1e293b;
  }

  p {
    margin: 0;
    font-size: 13px;
    line-height: 1.7;
    color: #475569;
  }
}

.course-handout-more {
  margin: 8px 0 0;
  font-size: 12px;
  color: #94a3b8;
  text-align: right;
}

/* Chapter list */
.course-chapter-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.course-chapter-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 6px;
  font-size: 13px;
  transition: background 0.15s;

  &--current {
    background: var(--ea-primary-soft-2);

    .course-chapter-row__title {
      color: var(--ea-primary);
      font-weight: 600;
    }
  }
}

.course-chapter-row__index {
  flex: 0 0 auto;
  width: 28px;
  font-size: 12px;
  font-weight: 600;
  color: #94a3b8;
  font-variant-numeric: tabular-nums;
}

.course-chapter-row__title {
  flex: 1;
  min-width: 0;
  color: #334155;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.course-chapter-row__status {
  flex: 0 0 auto;
  color: #94a3b8;
}

/* Resource grid */
.course-resource-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
}

.course-resource-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 18px 12px;
  border: 1px solid var(--ea-border-light);
  border-radius: 8px;
  background: #fff;
  cursor: pointer;
  transition: border-color 0.2s, transform 0.15s;

  &:hover:not(:disabled) {
    border-color: var(--ea-primary);
    transform: translateY(-1px);
  }

  &:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .el-icon {
    font-size: 24px;
    color: var(--ea-primary);
  }

  strong {
    font-size: 13px;
    font-weight: 600;
    color: #1e293b;
  }

  span {
    font-size: 12px;
    color: #64748b;
  }
}

/* Reference list */
.course-reference-list {
  list-style: none;
  margin: 0;
  padding: 0;

  li {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 0;
    border-bottom: 1px dashed var(--ea-border-light);

    &:last-child {
      border-bottom: none;
    }
  }

  strong {
    display: block;
    margin-bottom: 2px;
    font-size: 13px;
    color: #1e293b;
  }

  p {
    margin: 0;
    font-size: 12px;
    color: #64748b;
  }

  a {
    flex-shrink: 0;
    color: var(--ea-primary);
    font-size: 12px;
    text-decoration: none;
    font-weight: 500;
  }
}

/* Quality */
.course-quality-badge {
  margin-left: auto;
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;

  &--success {
    background: #dcfce7;
    color: #166534;
  }
  &--warning {
    background: #fef3c7;
    color: #92400e;
  }
  &--danger {
    background: #fee2e2;
    color: #991b1b;
  }
  &--neutral {
    background: #f1f5f9;
    color: #475569;
  }
}

.course-quality-summary {
  margin: 0 0 12px;
  padding: 12px 16px;
  background: #f8fafc;
  border-radius: 6px;
  font-size: 13px;
  line-height: 1.7;
  color: #334155;
}

.course-quality-metrics {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 10px;
  margin: 0 0 14px;

  dt {
    margin: 0 0 4px;
    font-size: 12px;
    color: #94a3b8;
  }
  dd {
    margin: 0;
    font-size: 18px;
    font-weight: 700;
    color: var(--ea-primary);
  }
}

.course-quality-issues {
  list-style: none;
  margin: 0;
  padding: 0;

  li {
    padding: 10px 12px;
    border-left: 3px solid #f59e0b;
    background: #fffbeb;
    border-radius: 0 6px 6px 0;
    margin-bottom: 8px;

    strong {
      display: block;
      font-size: 13px;
      color: #92400e;
      margin-bottom: 2px;
    }

    span {
      font-size: 12px;
      color: #a16207;
    }
  }
}

/* ---- Learning Path tab ---- */
.course-path {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.path-node-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.path-node-item {
  display: flex;
  gap: 12px;
  padding: 14px 16px;
  border: 1px solid var(--ea-border-light);
  border-radius: 8px;
  background: #fff;
  transition: border-color 0.2s, transform 0.15s;

  &--completed {
    border-color: #bbf7d0;
    background: #f0fdf4;
  }

  &--current {
    border-color: var(--ea-primary);
    background: var(--ea-primary-soft-2);
    box-shadow: 0 2px 8px rgba(99, 102, 241, 0.1);
  }
}

.path-node-item__icon {
  flex-shrink: 0;
  width: 32px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  background: #e2e8f0;
  color: #94a3b8;
  font-size: 14px;

  .path-node-item--completed & {
    background: #bbf7d0;
    color: #15803d;
  }

  .path-node-item--current & {
    background: #fff;
    color: var(--ea-primary);
  }
}

.path-node-item__body {
  flex: 1;
  min-width: 0;
}

.path-node-item__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 4px;
}

.path-node-item__order {
  font-size: 12px;
  color: #94a3b8;
  font-weight: 500;
}

.path-node-item__status {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background: #e2e8f0;
  color: #475569;

  .path-node-item--completed & {
    background: #bbf7d0;
    color: #15803d;
  }

  .path-node-item--current & {
    background: var(--ea-primary);
    color: #fff;
  }
}

.path-node-item__title {
  margin: 0 0 6px;
  font-size: 15px;
  font-weight: 600;
  color: #0f172a;
}

.path-node-item__goal {
  margin: 0 0 6px;
  font-size: 13px;
  line-height: 1.6;
  color: #475569;
}

.path-node-item__criteria {
  font-size: 12px;
  color: #64748b;
  line-height: 1.6;

  strong {
    color: #334155;
    font-weight: 600;
  }
}

.course-info-panel__empty {
  padding: 24px;
  text-align: center;
}
</style>
