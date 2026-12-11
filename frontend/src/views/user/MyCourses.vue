<template>
  <section
    class="my-courses-page"
    aria-labelledby="my-courses-title"
  >
    <div class="my-courses-page__inner">
      <header class="my-courses-intro ea-user-page-intro">
        <div>
          <h1 id="my-courses-title">
            我的课程
          </h1>
          <p>管理并继续你的RAG学习。</p>
        </div>

        <button
          type="button"
          class="my-courses-intro__generate"
          data-testid="generate-course"
          @click="handleGenerateCourse"
        >
          <el-icon aria-hidden="true">
            <Plus />
          </el-icon>
          生成新课程
        </button>
      </header>

      <section
        class="my-courses-filter"
        aria-label="筛选课程"
      >
        <div
          class="my-courses-filter__tabs"
          role="tablist"
          aria-label="课程状态"
        >
          <button
            v-for="tab in courseTabs"
            :key="tab.value"
            type="button"
            role="tab"
            :aria-selected="activeTab === tab.value"
            :class="{ 'is-active': activeTab === tab.value }"
            :data-testid="`course-tab-${tab.value}`"
            @click="activeTab = tab.value"
          >
            {{ tab.label }}
          </button>
        </div>

        <label class="my-courses-filter__search">
          <el-icon aria-hidden="true">
            <Search />
          </el-icon>
          <input
            v-model="keyword"
            type="search"
            data-testid="course-search"
            placeholder="搜索课程名称"
            aria-label="搜索课程名称"
          >
        </label>
      </section>

      <section
        v-if="coursesLoading"
        class="my-courses-grid"
        aria-label="课程加载中"
        aria-busy="true"
      >
        <article
          v-for="index in 6"
          :key="index"
          class="course-card course-card--skeleton"
          aria-hidden="true"
        >
          <span class="course-card-skeleton__cover" />
          <span class="course-card-skeleton__content">
            <i />
            <i />
            <i />
            <i />
          </span>
        </article>
      </section>

      <section
        v-else-if="coursesError"
        class="my-courses-state"
        role="alert"
      >
        <h2>课程加载失败</h2>
        <p>{{ coursesError }}</p>
        <button
          type="button"
          @click="loadCourses"
        >
          重新加载
        </button>
      </section>

      <section
        v-else-if="visibleCourses.length"
        class="my-courses-grid"
        aria-label="课程列表"
      >
        <article
          v-for="entry in visibleCourses"
          :key="entry.item.id"
          class="course-card"
          data-testid="course-card"
          :data-status="entry.item.status"
        >
          <div
            class="course-card__cover"
            aria-hidden="true"
            :style="entry.cover.style"
          >
            <el-icon>
              <component :is="entry.cover.icon" />
            </el-icon>
            <span
              v-if="isFavorited(entry.item.id)"
              class="course-card__favorite-badge"
              :title="`${entry.item.title} 已收藏`"
            >
              <el-icon aria-hidden="true">
                <StarFilled />
              </el-icon>
            </span>
          </div>

          <div class="course-card__body">
            <div class="course-card__topline">
              <h2>{{ entry.item.title }}</h2>
              <button
                type="button"
                class="course-card__menu"
                :aria-label="`${entry.item.title}更多操作`"
                :aria-expanded="openMenuCourseId === entry.item.id"
                @click="toggleCourseMenu(entry.item.id)"
              >
                <el-icon aria-hidden="true">
                  <MoreFilled />
                </el-icon>
              </button>
            </div>

            <p class="course-card__meta">
              {{ entry.item.difficultyLabel }}
              <template v-if="entry.totalChapters !== undefined">
                · {{ entry.totalChapters }}章
              </template>
            </p>

            <p class="course-card__progress-copy">
              <template v-if="entry.completedChapters !== undefined && entry.totalChapters !== undefined">
                已完成 <strong>{{ entry.completedChapters }} / {{ entry.totalChapters }}</strong> 章
              </template>
              <template v-else>
                学习进度 <strong>{{ normalizedProgress(entry.item.progress) }}%</strong>
              </template>
            </p>

            <div
              class="course-card__progress"
              role="progressbar"
              aria-label="学习进度"
              aria-valuemin="0"
              aria-valuemax="100"
              :aria-valuenow="normalizedProgress(entry.item.progress)"
            >
              <span :style="{ width: `${normalizedProgress(entry.item.progress)}%` }" />
            </div>

            <div class="course-card__bottom">
              <span :title="entry.item.updatedAt || undefined">{{ recentStudyLabel(entry) }}</span>
              <button
                type="button"
                data-testid="continue-course"
                @click="handleContinueLearning(entry.item)"
              >
                继续学习
              </button>
            </div>
          </div>

          <div
            v-show="openMenuCourseId === entry.item.id"
            class="course-card__popover"
            role="menu"
          >
            <button
              type="button"
              class="course-card__popover-action"
              :class="{ 'is-favorited': isFavorited(entry.item.id) }"
              data-testid="course-menu-favorite"
              role="menuitem"
              @click="handleToggleFavorite(entry.item)"
            >
              <el-icon aria-hidden="true">
                <StarFilled v-if="isFavorited(entry.item.id)" />
                <Star v-else />
              </el-icon>
              <span>{{ isFavorited(entry.item.id) ? '已收藏' : '收藏' }}</span>
            </button>
            <button
              type="button"
              class="course-card__popover-action course-card__popover-action--danger"
              data-testid="course-menu-delete"
              role="menuitem"
              @click="handleDeleteCourse(entry.item)"
            >
              <el-icon aria-hidden="true">
                <Delete />
              </el-icon>
              <span>删除</span>
            </button>
          </div>
        </article>
      </section>

      <section
        v-else
        class="my-courses-state"
      >
        <el-icon aria-hidden="true">
          <Reading />
        </el-icon>
        <h2>{{ emptyTitle }}</h2>
        <p>{{ emptyDescription }}</p>
        <button
          type="button"
          @click="handleEmptyAction"
        >
          {{ courseList.length ? '清空筛选' : '生成新课程' }}
        </button>
      </section>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Delete, MoreFilled, Plus, Reading, Search, Star, StarFilled } from '@element-plus/icons-vue'
import { learningApi, type MyCourseListItem, deleteMyCourse } from '@/api/learning'
import { resolveCourseCoverFor, type CourseCoverPreset } from '@/components/course/course-cover-presets'
import { isMockEnabled } from '@/api/mock-switch'
import { useUserStore } from '@/stores/user'
import { promptLoginRequired } from '@/utils/login-required'
import { resolveVisualFixture } from '@/utils/visual-fixture'
import { formatRelativeDay } from '@/utils/datetime'
import { toUserMessage } from '@/utils/api-error'

type CourseTab = 'all' | 'learning' | 'completed' | 'favorite'

interface CourseCardEntry {
  item: MyCourseListItem
  /** 由课程元数据（标题/领域/主题/标签）在生成时解析出的封面主题 */
  cover: CourseCoverPreset
  completedChapters?: number
  totalChapters?: number
  recentLabel?: string
}

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const useLearningMock = isMockEnabled('learning')
const visualFixture = resolveVisualFixture(route.query?.__visual)
const requiresLogin = computed(() => !useLearningMock && !userStore.isLoggedIn)

const activeTab = ref<CourseTab>('all')
const keyword = ref('')
const coursesLoading = ref(false)
const coursesError = ref('')
const courseList = ref<MyCourseListItem[]>([])
const openMenuCourseId = ref<number | null>(null)

/* 收藏：仅前端内存态（Set） */
const favoriteIds = ref<Set<number>>(new Set())

function isFavorited(id: number): boolean {
  return favoriteIds.value.has(id)
}

const courseTabs: Array<{ label: string; value: CourseTab }> = [
  { label: '全部', value: 'all' },
  { label: '学习中', value: 'learning' },
  { label: '已完成', value: 'completed' },
  { label: '已收藏', value: 'favorite' },
]

/** 每门课程在进入列表时即按元数据解析出对应封面，保证生成课程时图标同步生成。 */
function toCourseEntry(item: MyCourseListItem): CourseCardEntry {
  return { item, cover: resolveCourseCoverFor(item) }
}

function fixtureCourse(
  id: number,
  title: string,
  difficultyLabel: string,
  completedChapters: number,
  recentLabel: string,
): CourseCardEntry {
  const totalChapters = 8
  const status = completedChapters === 0 ? 'saved' : 'learning'
  const item: MyCourseListItem = {
    id,
    title,
    domain: 'RAG',
    topic: 'RAG',
    difficulty: difficultyLabel,
    difficultyLabel,
    summary: '',
    status,
    statusLabel: status === 'saved' ? '已保存' : '学习中',
    progress: completedChapters / totalChapters * 100,
    createdAt: '',
    updatedAt: '',
    isFavorite: false,
    tags: ['RAG'],
  }
  return {
    ...toCourseEntry(item),
    completedChapters,
    totalChapters,
    recentLabel,
  }
}

const fixtureCourses: CourseCardEntry[] = [
  fixtureCourse(101, 'RAG后端开发实战', '进阶', 3, '昨天'),
  fixtureCourse(102, 'RAG零基础入门', '入门', 1, '3天前'),
  fixtureCourse(103, '企业RAG知识运营', '应用', 0, '尚未开始'),
  fixtureCourse(104, 'RAG应用落地指南', '进阶', 4, '2天前'),
  fixtureCourse(105, '向量数据库实战', '进阶', 2, '5天前'),
  fixtureCourse(106, 'RAG项目实战：电商问答', '应用', 0, '尚未开始'),
]

const courseEntries = computed<CourseCardEntry[]>(() => (
  visualFixture === 'my-courses'
    ? fixtureCourses
    : courseList.value.map(toCourseEntry)
))

const visibleCourses = computed(() => courseEntries.value.filter((entry) => {
  const course = entry.item
  if (activeTab.value === 'learning' && !isCourseInProgress(course)) return false
  if (activeTab.value === 'completed' && !isCourseCompleted(course)) return false
  if (activeTab.value === 'favorite' && !isFavorited(course.id)) return false

  const query = keyword.value.trim().toLocaleLowerCase()
  if (!query) return true
  return [course.title, course.domain, course.topic, ...course.tags]
    .join(' ')
    .toLocaleLowerCase()
    .includes(query)
}))

const emptyTitle = computed(() => {
  if (requiresLogin.value) return '登录后查看我的课程'
  return courseList.value.length ? '没有符合条件的课程' : '还没有课程'
})

const emptyDescription = computed(() => {
  if (requiresLogin.value) return '登录后可以查看已生成和正在学习的课程。'
  if (courseList.value.length) return '当前筛选或搜索条件下没有课程。'
  return '生成一门适合你的 RAG 课程，从你的学习目标开始。'
})

async function loadCourses() {
  if (visualFixture === 'my-courses') return
  coursesLoading.value = true
  coursesError.value = ''

  if (!useLearningMock && !userStore.ensureValidSession()) {
    courseList.value = []
    coursesLoading.value = false
    return
  }

  try {
    const data = await learningApi.getMyCourses({ page: 1, page_size: 20 })
    courseList.value = data.items
  } catch (error) {
    courseList.value = []
    coursesError.value = toUserMessage(error, '我的课程加载失败，请稍后重试。')
  } finally {
    coursesLoading.value = false
  }
}

function normalizedProgress(progress: number) {
  if (!Number.isFinite(progress)) return 0
  return Math.min(100, Math.max(0, Math.round(progress)))
}

function isCourseCompleted(course: MyCourseListItem) {
  return course.status === 'completed' || normalizedProgress(course.progress) >= 100
}

function isCourseInProgress(course: MyCourseListItem) {
  const progress = normalizedProgress(course.progress)
  return course.status === 'learning' || (progress > 0 && progress < 100)
}

function recentStudyLabel(entry: CourseCardEntry) {
  if (entry.recentLabel) return `最近学习：${entry.recentLabel}`
  return entry.item.updatedAt ? `最近学习：${formatRelativeDay(entry.item.updatedAt)}` : '最近学习：暂无记录'
}

function toggleCourseMenu(courseId: number) {
  openMenuCourseId.value = openMenuCourseId.value === courseId ? null : courseId
}

function handleGenerateCourse() {
  if (requiresLogin.value) {
    void promptLoginRequired(router, route, { message: '生成课程需要登录后才能使用。' })
    return
  }
  void router.push('/generation/0')
}

function handleContinueLearning(course: MyCourseListItem) {
  if (requiresLogin.value) {
    void promptLoginRequired(router, route, { message: '继续学习需要登录后才能使用。' })
    return
  }
  if (course.canStartLearning === false) {
    ElMessage.warning(course.qualityMessage || '课程质量审核未通过，请先查看详情。')
    void router.push(`/courses/${course.id}`)
    return
  }
  void router.push(`/courses/${course.id}/slides`)
}

function handleToggleFavorite(course: MyCourseListItem) {
  if (favoriteIds.value.has(course.id)) {
    favoriteIds.value.delete(course.id)
    ElMessage.success('已取消收藏')
  } else {
    favoriteIds.value.add(course.id)
    ElMessage.success('已收藏')
  }
  // 触发 Set 变更响应式
  favoriteIds.value = new Set(favoriteIds.value)
  openMenuCourseId.value = null
}

async function handleDeleteCourse(course: MyCourseListItem) {
  openMenuCourseId.value = null
  try {
    await ElMessageBox.confirm(
      `删除后「${course.title}」将从你的课程列表中移除，此操作不可撤销。`,
      '确认删除课程？',
      {
        type: 'warning',
        confirmButtonText: '删除',
        cancelButtonText: '取消',
        autofocus: false,
      },
    )
  } catch {
    return
  }
  try {
    await deleteMyCourse(course.id)
    courseList.value = courseList.value.filter((c) => c.id !== course.id)
    if (favoriteIds.value.has(course.id)) {
      favoriteIds.value.delete(course.id)
      favoriteIds.value = new Set(favoriteIds.value)
    }
    ElMessage.success('课程已删除')
  } catch (err) {
    ElMessage.error(toUserMessage(err, '删除失败，请稍后重试'))
  }
}

function handleEmptyAction() {
  if (courseList.value.length) {
    activeTab.value = 'all'
    keyword.value = ''
    return
  }
  handleGenerateCourse()
}

onMounted(loadCourses)

watch(
  () => userStore.isLoggedIn,
  () => {
    if (visualFixture !== 'my-courses') void loadCourses()
  },
)
</script>

<style scoped lang="scss">
.my-courses-page {
  min-height: calc(100vh - var(--ea-header-height) - var(--ea-footer-min-height));
  color: var(--ea-text-primary);
  background: #fff;
}

.my-courses-page__inner {
  width: min(var(--ea-my-courses-max-width), calc(100% - 40px));
  margin: 0 auto;
}

.my-courses-intro {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
}

.my-courses-intro__generate {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 160px;
  height: 49px;
  margin-top: 10px;
  margin-right: 17px;
  gap: 10px;
  color: #fff;
  font-size: 15px;
  font-weight: 500;
  border-radius: var(--ea-radius-control);
  background: var(--ea-primary);
}

.my-courses-intro__generate:hover {
  background: var(--ea-primary-hover);
}

.my-courses-intro__generate .el-icon {
  font-size: 20px;
}

.my-courses-filter {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 73px;
  padding: 0 17px 0 21px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-md);
  background: #fff;
}

.my-courses-filter__tabs {
  display: flex;
  align-self: stretch;
  gap: 48px;
}

.my-courses-filter__tabs button {
  position: relative;
  min-width: 58px;
  color: var(--ea-text-secondary);
  font-size: 15px;
  font-weight: 600;
  outline: 0;
}

.my-courses-filter__tabs button:not(.is-active):focus-visible {
  border-radius: 5px;
  box-shadow: inset 0 0 0 2px rgba(7, 84, 254, 0.24);
}

.my-courses-filter__tabs button.is-active {
  color: var(--ea-primary);
}

.my-courses-filter__tabs button.is-active::after {
  position: absolute;
  right: 0;
  bottom: -1px;
  left: 0;
  height: 2px;
  content: '';
  border-radius: 2px 2px 0 0;
  background: var(--ea-primary);
}

.my-courses-filter__search {
  display: flex;
  align-items: center;
  width: 331px;
  height: 43px;
  gap: 12px;
  padding: 0 14px;
  color: #334155;
  border: 1px solid var(--ea-border-strong);
  border-radius: var(--ea-radius-control);
  background: #fff;
}

.my-courses-filter__search:focus-within {
  border-color: #9ebaff;
  box-shadow: 0 0 0 3px rgba(7, 84, 254, 0.08);
}

.my-courses-filter__search .el-icon {
  flex: 0 0 auto;
  font-size: 18px;
}

.my-courses-filter__search input {
  min-width: 0;
  height: 100%;
  flex: 1;
  padding: 0;
  color: var(--ea-text-primary);
  font: inherit;
  font-size: 14px;
  border: 0;
  outline: 0;
  background: transparent;
  appearance: none;
}

.my-courses-filter__search input::placeholder {
  color: var(--ea-text-tertiary);
}

.my-courses-filter__search input::-webkit-search-cancel-button {
  display: none;
}

.my-courses-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 23px 24px;
  margin-top: 33px;
}

.course-card {
  position: relative;
  display: grid;
  grid-template-columns: 109px minmax(0, 1fr);
  height: 227px;
  gap: 25px;
  padding: 22px 20px 17px 21px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-md);
  background: #fff;
}

.course-card__cover {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 109px;
  height: 160px;
  color: #fff;
  font-size: 46px;
  border-radius: var(--ea-radius-control);
}

.course-card__body {
  position: relative;
  min-width: 0;
  height: 187px;
  padding-top: 2px;
}

.course-card__topline {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 24px;
  align-items: start;
  gap: 10px;
}

.course-card__topline h2 {
  overflow: hidden;
  color: #111827;
  font-size: var(--ea-font-card-title);
  font-weight: 600;
  line-height: 25px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.course-card__menu {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 25px;
  color: var(--ea-text-secondary);
  font-size: 18px;
  border-radius: 6px;
}

.course-card__menu:hover {
  color: var(--ea-primary);
  background: var(--ea-primary-soft);
}

.course-card__meta {
  margin-top: 6px;
  color: var(--ea-text-secondary);
  font-size: 13px;
  line-height: 20px;
}

.course-card__progress-copy {
  margin-top: 17px;
  color: #111827;
  font-size: 14px;
  line-height: 20px;
}

.course-card__progress-copy strong {
  color: var(--ea-primary);
  font-weight: 600;
}

.course-card__progress {
  width: 182px;
  height: 6px;
  margin-top: 8px;
  overflow: hidden;
  border-radius: 3px;
  background: var(--ea-progress-track);
}

.course-card__progress span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--ea-primary);
}

.course-card__bottom {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  color: var(--ea-text-secondary);
  font-size: 13px;
}

.course-card__bottom > span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.course-card__bottom button {
  flex: 0 0 auto;
  min-width: 91px;
  height: 36px;
  padding: 0 13px;
  color: var(--ea-primary);
  font-size: 14px;
  font-weight: 600;
  border: 1px solid var(--ea-primary);
  border-radius: var(--ea-radius-xs);
  background: #fff;
}

.course-card__bottom button:hover {
  color: #fff;
  background: var(--ea-primary);
}

.course-card__popover {
  position: absolute;
  top: 53px;
  right: 18px;
  z-index: 5;
  width: 200px;
  padding: 6px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
  background: #fff;
  box-shadow: 0 12px 28px rgba(15, 23, 42, 0.12);
}

.course-card__popover-action {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 8px 10px;
  color: var(--ea-text-primary);
  font-size: 13px;
  text-align: left;
  background: transparent;
  border: 0;
  border-radius: var(--ea-radius-xs);
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;
}

.course-card__popover-action:hover {
  background: var(--ea-primary-soft-2);
}

.course-card__popover-action.is-favorited {
  color: #d97706;
}

.course-card__popover-action.is-favorited .el-icon {
  color: #f59e0b;
}

.course-card__popover-action--danger {
  color: var(--ea-danger, #ef4444);
}

.course-card__popover-action--danger:hover {
  background: #fef2f2;
  color: #dc2626;
}

.course-card__popover-action .el-icon {
  flex: 0 0 auto;
  font-size: 15px;
}

.course-card__favorite-badge {
  position: absolute;
  top: 10px;
  left: 10px;
  z-index: 3;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  color: #f59e0b;
  font-size: 14px;
  background: rgba(255, 255, 255, 0.95);
  border-radius: 50%;
  box-shadow: 0 2px 6px rgba(15, 23, 42, 0.18);
}

.course-card--skeleton {
  grid-template-columns: 109px minmax(0, 1fr);
}

.course-card-skeleton__cover {
  width: 109px;
  height: 160px;
  border-radius: var(--ea-radius-control);
  background: var(--ea-skeleton);
}

.course-card-skeleton__content {
  display: grid;
  align-content: start;
  gap: 16px;
  padding-top: 5px;
}

.course-card-skeleton__content i {
  display: block;
  height: 11px;
  border-radius: 5px;
  background: var(--ea-skeleton);
}

.course-card-skeleton__content i:nth-child(1) { width: 76%; }
.course-card-skeleton__content i:nth-child(2) { width: 46%; }
.course-card-skeleton__content i:nth-child(3) { width: 84%; }
.course-card-skeleton__content i:nth-child(4) { width: 64%; }

.my-courses-state {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 510px;
  flex-direction: column;
  gap: 10px;
  color: var(--ea-text-secondary);
  text-align: center;
}

.my-courses-state > .el-icon {
  margin-bottom: 4px;
  color: #c7ccd5;
  font-size: 52px;
}

.my-courses-state h2 {
  color: var(--ea-text-primary);
  font-size: 20px;
  font-weight: 600;
}

.my-courses-state p {
  max-width: 420px;
  font-size: 14px;
  line-height: 22px;
}

.my-courses-state button {
  min-width: 112px;
  height: 40px;
  margin-top: 5px;
  padding: 0 18px;
  color: #fff;
  font-size: 14px;
  border-radius: var(--ea-radius-control);
  background: var(--ea-primary);
}

@media (max-width: 1100px) {
  .my-courses-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 760px) {
  .my-courses-page__inner {
    width: calc(100% - 32px);
  }

  .my-courses-intro {
    height: auto;
    min-height: 150px;
    gap: 20px;
  }

  .my-courses-intro__generate {
    min-width: 142px;
  }

  .my-courses-filter {
    align-items: stretch;
    height: auto;
    padding: 0 14px 14px;
    flex-direction: column;
  }

  .my-courses-filter__tabs {
    height: 64px;
    gap: 20px;
  }

  .my-courses-filter__search {
    width: 100%;
  }

  .my-courses-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 480px) {
  .my-courses-intro {
    padding-top: 28px;
    flex-direction: column;
  }

  .my-courses-filter__tabs {
    overflow-x: auto;
  }

  .course-card {
    grid-template-columns: 88px minmax(0, 1fr);
    gap: 16px;
    padding-right: 14px;
    padding-left: 14px;
  }

  .course-card__cover {
    width: 88px;
  }

  .course-card__progress {
    width: 100%;
  }
}
</style>
