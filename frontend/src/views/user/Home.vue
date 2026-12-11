<template>
  <div class="home-page">
    <section
      class="home-hero"
      aria-labelledby="home-title"
    >
      <div class="home-hero__inner">
        <h1
          id="home-title"
          class="sr-only"
        >
          EduAgent — 多智能体协作生成个性化课程
        </h1>

        <div class="home-hero__brand">
          <EduAgentBrand size="hero" />
        </div>

        <p class="home-hero__subtitle">
          多智能体协作生成个性化课程
        </p>

        <form
          class="home-goal"
          @submit.prevent="handleGenerate"
        >
          <textarea
            id="home-learning-goal"
            v-model="learningGoal"
            class="home-goal__textarea"
            data-testid="learning-goal"
            maxlength="500"
            aria-label="告诉 EduAgent 你想掌握什么"
            placeholder="我有 Python 后端基础，希望掌握从文档处理到检索评估的完整 RAG 开发流程"
          />

          <ul
            v-if="attachedFiles.length"
            class="home-goal__attachments"
            aria-label="已上传文件"
          >
            <li
              v-for="file in attachedFiles"
              :key="file.name"
              class="home-goal__attachment-chip"
            >
              <el-icon aria-hidden="true">
                <Document />
              </el-icon>
              <span class="home-goal__attachment-name">{{ file.name }}</span>
              <button
                type="button"
                class="home-goal__attachment-remove"
                aria-label="移除文件"
                @click="removeFile(file.name)"
              >
                <el-icon aria-hidden="true">
                  <Close />
                </el-icon>
              </button>
            </li>
          </ul>

          <div class="home-goal__footer">
            <label class="home-goal__upload">
              <input
                type="file"
                class="sr-only"
                multiple
                @change="handleFileUpload"
              >
              <el-icon aria-hidden="true"><Paperclip /></el-icon>
              <span>上传文件</span>
            </label>

            <div class="home-goal__action">
              <span
                v-if="!userStore.isLoggedIn"
                class="home-goal__login-hint"
              >
                <el-icon aria-hidden="true"><Lock /></el-icon>
                登录后编辑
              </span>
              <button
                type="submit"
                class="ea-primary-button"
                data-testid="generate-course"
              >
                <span>生成我的学习方案</span>
                <el-icon aria-hidden="true">
                  <ArrowRight />
                </el-icon>
              </button>
            </div>
          </div>
        </form>

        <div
          class="home-goal__suggestions"
          aria-label="推荐学习目标"
        >
          <span>试试这些目标：</span>
          <button
            v-for="suggestion in goalSuggestions"
            :key="suggestion"
            type="button"
            @click="learningGoal = suggestion"
          >
            {{ suggestion }}
            <el-icon aria-hidden="true">
              <ArrowRight />
            </el-icon>
          </button>
        </div>
      </div>
    </section>

    <section
      id="example-courses"
      class="home-courses"
      aria-labelledby="home-courses-title"
    >
      <h2
        id="home-courses-title"
        class="sr-only"
      >
        课程列表
      </h2>

      <div class="home-courses__toolbar">
        <div
          class="home-courses__tabs"
          role="tablist"
          aria-label="课程分类"
        >
          <button
            type="button"
            role="tab"
            :aria-selected="activeTab === 'hot'"
            :class="{ active: activeTab === 'hot' }"
            @click="handleTabChange('hot')"
          >
            <el-icon aria-hidden="true">
              <HotWater />
            </el-icon>
            热门
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="activeTab === 'mine'"
            :class="{ active: activeTab === 'mine' }"
            @click="handleTabChange('mine')"
          >
            <el-icon aria-hidden="true">
              <Reading />
            </el-icon>
            我的课程
          </button>
        </div>

        <button
          v-if="activeTab === 'hot'"
          type="button"
          class="home-courses__more"
          data-testid="view-more-hot-courses"
          @click="router.push({ name: 'HotCourses' })"
        >
          查看更多&gt;&gt;
        </button>

        <div
          v-else
          class="home-courses__tools"
        >
          <label
            v-if="searchOpen"
            class="home-courses__search"
          >
            <span class="sr-only">搜索课程</span>
            <input
              v-model="searchQuery"
              type="search"
              placeholder="搜索课程"
            >
          </label>
          <button
            type="button"
            aria-label="搜索课程"
            :aria-pressed="searchOpen"
            @click="searchOpen = !searchOpen"
          >
            <el-icon><Search /></el-icon>
          </button>
          <button
            type="button"
            aria-label="刷新课程"
            @click="loadCourses"
          >
            <el-icon><Refresh /></el-icon>
          </button>
        </div>
      </div>

      <div
        class="home-courses__content"
        :aria-busy="coursesLoading"
      >
        <div
          v-if="activeTab === 'hot'"
          class="home-course-grid home-course-grid--popular"
        >
          <PopularCourseCard
            v-for="course in popularCourses"
            :key="course.id"
            :title="course.title"
            :description="course.description"
            :href="course.href"
            :source="course.source"
            :icon="course.icon"
            :view-count="course.viewCount"
            :favorite-count="course.favoriteCount"
          />
        </div>

        <template v-else>
          <div
            v-if="coursesLoading"
            class="home-course-grid"
          >
            <article
              v-for="index in 8"
              :key="index"
              class="home-course-skeleton"
              data-testid="course-skeleton"
              aria-hidden="true"
            >
              <div class="home-course-skeleton__cover" />
              <div class="home-course-skeleton__lines">
                <span class="home-course-skeleton__title" />
                <span />
                <span />
                <span class="home-course-skeleton__short" />
              </div>
            </article>
          </div>

          <div
            v-else-if="filteredCourses.length"
            class="home-course-grid"
          >
            <button
              v-for="course in filteredCourses"
              :key="course.id"
              type="button"
              class="home-course-card"
              data-testid="course-card"
              @click="router.push(`/courses/${course.id}`)"
            >
              <span
                class="home-course-card__cover"
                aria-hidden="true"
              >
                <el-icon><Reading /></el-icon>
              </span>
              <span class="home-course-card__content">
                <strong>{{ course.title }}</strong>
                <span>{{ course.domain || course.topic }}</span>
                <span>{{ course.difficultyLabel }}</span>
                <span>学习进度 {{ course.progress }}%</span>
              </span>
            </button>
          </div>

          <div
            v-else
            class="home-courses__empty"
            data-testid="course-empty"
          >
            <el-icon aria-hidden="true">
              <Reading />
            </el-icon>
            <strong>{{ emptyStateTitle }}</strong>
            <span>{{ emptyStateDescription }}</span>
          </div>
        </template>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ArrowRight,
  Close,
  Document,
  HotWater,
  Lock,
  Paperclip,
  Reading,
  Refresh,
  Search,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { learningApi, type MyCourseListItem } from '@/api/learning'
import EduAgentBrand from '@/components/layout/EduAgentBrand.vue'
import PopularCourseCard from '@/components/course/PopularCourseCard.vue'
import { createPopularCourseFixtures, type PopularCourseCardModel } from '@/data/popular-course-fixtures'
import { useUserStore } from '@/stores/user'
import { promptLoginRequired } from '@/utils/login-required'
import { resolveVisualFixture } from '@/utils/visual-fixture'

type CourseTab = 'hot' | 'mine'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const visualFixture = resolveVisualFixture(route.query.__visual)
const activeTab = ref<CourseTab>('hot')
const learningGoal = ref(typeof route.query.goal === 'string' ? route.query.goal : '')
const searchOpen = ref(false)
const searchQuery = ref('')
const coursesLoading = ref(false)
const courses = ref<MyCourseListItem[]>([])
const popularCourses = ref<PopularCourseCardModel[]>(createPopularCourseFixtures(3))

const goalSuggestions = [
  '帮我学习 RAG 基础知识',
  '如何在业务中落地 RAG 应用？',
  '从检索优化到评估的完整流程',
]

const filteredCourses = computed(() => {
  const keyword = searchQuery.value.trim().toLowerCase()
  if (!keyword) return courses.value.slice(0, 8)
  return courses.value
    .filter((course) => [course.title, course.domain, course.topic]
      .some((value) => value?.toLowerCase().includes(keyword)))
    .slice(0, 8)
})

const emptyStateTitle = computed(() => {
  if (!userStore.isLoggedIn) return '登录后查看我的课程'
  if (searchQuery.value) return '没有匹配的课程'
  return '你还没有课程'
})

const emptyStateDescription = computed(() => {
  if (!userStore.isLoggedIn) return '登录后即可查看和继续学习已保存的课程。'
  if (searchQuery.value) return '试试缩短关键词或清空搜索条件。'
  return '输入学习目标，开始生成第一门个性化课程。'
})

onMounted(() => {
  if (visualFixture === 'home') return
  if (activeTab.value === 'mine') void loadCourses()
  else void loadPopularCourses()
})

watch(
  () => userStore.isLoggedIn,
  () => {
    if (visualFixture === 'home') return
    if (activeTab.value === 'mine') void loadCourses()
    else void loadPopularCourses()
  },
)

async function loadPopularCourses() {
  if (!userStore.isLoggedIn) return
  try {
    const overview = await learningApi.getLearningCenterOverview()
    syncPopularCourses(overview.courses)
  } catch {
    // 加载失败时保留当前 mock 占位，不影响页面展示
  }
}

async function handleTabChange(tab: CourseTab) {
  if (activeTab.value === tab) return
  activeTab.value = tab
  searchQuery.value = ''
  await loadCourses()
}

async function loadCourses() {
  if (activeTab.value === 'hot') {
    coursesLoading.value = false
    courses.value = []
    return
  }

  coursesLoading.value = true
  courses.value = []

  if (activeTab.value === 'mine' && userStore.isLoggedIn) {
    try {
      const overview = await learningApi.getLearningCenterOverview()
      courses.value = overview.courses
    } catch {
      courses.value = []
    }
  }

  coursesLoading.value = false
}

function syncPopularCourses(sourceCourses: MyCourseListItem[]) {
  if (!userStore.isLoggedIn || !sourceCourses.length) return
  const previewCourses = sourceCourses.slice(0, 3)
  popularCourses.value = previewCourses.map((course) => ({
    id: String(course.id),
    title: course.title,
    description: course.summary || course.domain || course.topic || '个性化生成的课程',
  }))
}

function handleGenerate() {
  const goal = learningGoal.value.trim()
  if (!goal) {
    ElMessage.warning('请输入想要学习的内容')
    return
  }

  if (!userStore.isLoggedIn) {
    void promptLoginRequired(router, route, {
      message: '生成学习方案需要登录后才能使用。',
      redirect: `/generation/0?goal=${encodeURIComponent(goal)}`,
    })
    return
  }

  router.push({ path: '/generation/0', query: { goal } })
}

interface AttachedFile {
  name: string
}

const attachedFiles = ref<AttachedFile[]>([])

function handleFileUpload(event: Event) {
  const target = event.target as HTMLInputElement
  if (!target.files) return

  for (const file of Array.from(target.files)) {
    if (!attachedFiles.value.some((item) => item.name === file.name)) {
      attachedFiles.value.push({ name: file.name })
    }
  }

  target.value = ''
}

function removeFile(name: string) {
  attachedFiles.value = attachedFiles.value.filter((item) => item.name !== name)
}
</script>

<style scoped lang="scss">
.home-page {
  display: flex;
  min-height: calc(100vh - var(--ea-header-height) - var(--ea-footer-min-height));
  flex-direction: column;
  overflow-x: hidden;
  background: var(--ea-bg-page);
}

.home-hero {
  padding: 46px 0 10px;
  background: var(--ea-bg-white);
}

.home-hero__inner {
  width: min(820px, calc(100% - 40px));
  margin: 0 auto;
  text-align: center;
}

.home-hero__brand {
  display: flex;
  justify-content: center;
  margin-bottom: 18px;
}

.home-hero__subtitle {
  margin: 0 0 26px;
  color: var(--ea-text-secondary);
  font-size: var(--ea-font-body-large);
  line-height: 1.5;
}

.home-goal {
  display: flex;
  flex-direction: column;
  min-height: 0;
  text-align: left;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-md);
  background: var(--ea-bg-white);
  box-shadow: var(--ea-shadow-card);
  overflow: hidden;
  transition: border-color 0.18s ease, box-shadow 0.18s ease;
}

.home-goal:focus-within {
  border-color: #b8cdfa;
  box-shadow: 0 0 0 3px rgba(7, 84, 254, 0.1), var(--ea-shadow-card);
}

.home-goal__textarea {
  width: 100%;
  min-height: 64px;
  max-height: 320px;
  padding: 16px 22px;
  color: var(--ea-text-primary);
  font: inherit;
  font-size: 15px;
  line-height: 1.7;
  border: none;
  outline: none;
  background: transparent;
  resize: none;
}

.home-goal__textarea::placeholder {
  color: var(--ea-text-secondary);
  opacity: 1;
}

.home-goal__attachments {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 0 22px 8px;
  padding: 0;
  list-style: none;
}

.home-goal__attachment-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  height: 28px;
  padding: 0 6px 0 10px;
  color: var(--ea-text-secondary);
  font-size: 12px;
  border-radius: 14px;
  background: var(--ea-primary-soft);
}

.home-goal__attachment-chip .el-icon {
  color: var(--ea-primary);
  font-size: 14px;
}

.home-goal__attachment-name {
  overflow: hidden;
  max-width: 200px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.home-goal__attachment-remove {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  color: var(--ea-text-tertiary);
  font-size: 12px;
  border-radius: 50%;
  background: transparent;
  transition: color 0.18s ease, background 0.18s ease;
}

.home-goal__attachment-remove:hover {
  color: var(--ea-primary);
  background: rgba(7, 84, 254, 0.12);
}

.home-goal__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 16px 14px;
}

.home-goal__upload {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 38px;
  padding: 0 14px;
  color: var(--ea-text-secondary);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
  background: var(--ea-bg-white);
  cursor: pointer;
  transition: color 0.18s ease, border-color 0.18s ease, background 0.18s ease;
}

.home-goal__upload:hover {
  color: var(--ea-primary);
  border-color: #b8cdfa;
  background: var(--ea-primary-soft);
}

.home-goal__upload .el-icon {
  font-size: 16px;
}

.home-goal__action {
  display: inline-flex;
  align-items: center;
  gap: 12px;
}

.ea-primary-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  min-width: 200px;
  height: 52px;
  padding: 0 26px;
  color: #fff;
  font-size: 15px;
  font-weight: 600;
  border-radius: var(--ea-radius-control);
  background: var(--ea-primary);
  box-shadow: 0 4px 10px rgba(7, 84, 254, 0.14);
  transition: background 0.18s ease, transform 0.18s ease, box-shadow 0.18s ease;
}

.ea-primary-button .el-icon {
  font-size: 17px;
}

.ea-primary-button:hover {
  background: var(--ea-primary-hover);
}

.ea-primary-button:active {
  background: var(--ea-primary-active);
  transform: translateY(1px);
}

.home-goal__login-hint {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--ea-text-tertiary);
  font-size: 12px;
  white-space: nowrap;
}

.home-goal__login-hint .el-icon {
  font-size: 13px;
}

.home-goal__suggestions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 8px;
  margin-top: 18px;
  color: var(--ea-text-secondary);
  font-size: 12px;
}

.home-goal__suggestions > span {
  margin-right: 2px;
}

.home-goal__suggestions button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 14px;
  color: var(--ea-text-secondary);
  font-size: 12px;
  border-radius: 14px;
  background: #f4f6f8;
  transition: color 0.18s ease, background 0.18s ease;
}

.home-goal__suggestions button:hover {
  color: var(--ea-primary);
  background: var(--ea-primary-soft);
}

.home-courses {
  width: min(var(--ea-user-page-max-width), calc(100% - 40px));
  min-height: 403px;
  flex: 1;
  margin: 0 auto;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-md);
  background: #fff;
}

.home-courses__toolbar {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  height: 64px;
}

.home-courses__tabs {
  display: flex;
  align-self: stretch;
  gap: 34px;
}

.home-courses__tabs button {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: #475569;
  font-size: 14px;
  font-weight: 500;
}

.home-courses__tabs button::after {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  height: 2px;
  background: var(--ea-primary);
  content: '';
  opacity: 0;
}

.home-courses__tabs button.active {
  color: #111827;
}

.home-courses__tabs button.active::after {
  opacity: 1;
}

.home-courses__tabs .el-icon {
  font-size: 17px;
}

.home-courses__tools {
  position: absolute;
  right: max(9.5%, 94px);
  display: flex;
  align-items: center;
  gap: 9px;
}

.home-courses__more {
  position: absolute;
  right: 28px;
  color: var(--ea-text-tertiary);
  font-size: 13px;
  transition: color 0.18s ease;
}

.home-courses__more:hover,
.home-courses__more:focus-visible {
  color: #0754fe;
}

.home-courses__more:focus-visible {
  outline: 2px solid rgba(7, 84, 254, 0.24);
  outline-offset: 4px;
}

.home-courses__tools > button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  color: #344054;
  font-size: 19px;
  border: 1px solid var(--ea-border);
  border-radius: 50%;
  background: #fff;
}

.home-courses__tools > button:hover {
  color: var(--ea-primary);
  border-color: #b8cdfa;
}

.home-courses__search input {
  width: 180px;
  height: 38px;
  padding: 0 12px;
  color: var(--ea-text-primary);
  font-size: 13px;
  border: 1px solid var(--ea-border);
  border-radius: 19px;
  outline: none;
}

.home-courses__content {
  width: min(1288px, calc(100% - 48px));
  min-height: 288px;
  margin: 17px auto 32px;
}

.home-course-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 20px;
}

.home-course-grid--popular {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.home-course-skeleton,
.home-course-card {
  display: grid;
  grid-template-columns: 86px minmax(0, 1fr);
  align-items: center;
  min-width: 0;
  height: 134px;
  padding: 20px;
  gap: 21px;
  text-align: left;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-md);
  background: #fff;
}

.home-course-skeleton__cover,
.home-course-card__cover {
  width: 86px;
  height: 86px;
  border-radius: var(--ea-radius-control);
  background: var(--ea-skeleton);
}

.home-course-skeleton__lines {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 8px;
}

.home-course-skeleton__lines span {
  display: block;
  width: 100%;
  height: 6px;
  border-radius: 999px;
  background: #e9edf2;
}

.home-course-skeleton__lines .home-course-skeleton__title {
  width: 58%;
  height: 15px;
  margin-bottom: 4px;
  background: #eceff3;
}

.home-course-skeleton__lines .home-course-skeleton__short {
  width: 68%;
}

.home-course-card {
  color: var(--ea-text-secondary);
  transition: border-color 0.18s ease, box-shadow 0.18s ease;
}

.home-course-card:hover {
  border-color: #c4d4f5;
  box-shadow: var(--ea-shadow-card);
}

.home-course-card__cover {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: #bec6d2;
  font-size: 38px;
}

.home-course-card__content {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 4px;
  font-size: 11px;
}

.home-course-card__content strong {
  overflow: hidden;
  color: var(--ea-text-primary);
  font-size: 14px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.home-courses__empty {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 288px;
  color: var(--ea-text-tertiary);
  flex-direction: column;
  gap: 8px;
  text-align: center;
}

.home-courses__empty .el-icon {
  font-size: 42px;
}

.home-courses__empty strong {
  color: var(--ea-text-secondary);
  font-size: 15px;
}

.home-courses__empty span {
  font-size: 12px;
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

@media (max-width: 1180px) {
  .home-hero {
    padding-bottom: 24px;
  }

  .home-course-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .home-courses__tools {
    right: 28px;
  }
}

@media (max-width: 760px) {
  .home-hero {
    padding: 36px 0 22px;
  }

  .home-hero__inner {
    width: calc(100% - 32px);
  }

  .home-goal__footer {
    flex-wrap: wrap;
  }

  .home-goal__action {
    flex: 1;
    justify-content: flex-end;
  }

  .home-goal__login-hint {
    display: none;
  }

  .home-goal__suggestions {
    justify-content: flex-start;
  }

  .home-courses {
    width: calc(100% - 28px);
  }

  .home-courses__toolbar {
    justify-content: flex-start;
    padding: 0 18px;
  }

  .home-courses__tools {
    right: 18px;
  }

  .home-courses__more {
    right: 18px;
  }

  .home-courses__search {
    display: none;
  }

  .home-courses__content {
    width: calc(100% - 32px);
  }
}

@media (max-width: 560px) {
  .home-hero__subtitle {
    font-size: 13px;
  }

  .home-goal__textarea {
    min-height: 120px;
    padding: 14px 16px;
    font-size: 14px;
  }

  .home-goal__footer {
    padding: 8px 12px 12px;
  }

  .ea-primary-button {
    min-width: 0;
    padding: 0 18px;
  }

  .home-goal__suggestions > span {
    width: 100%;
    text-align: left;
  }

  .home-courses__tabs {
    gap: 18px;
  }

  .home-courses__tools {
    gap: 6px;
  }

  .home-courses__tools > button {
    width: 36px;
    height: 36px;
  }

  .home-course-grid {
    grid-template-columns: 1fr;
  }
}
</style>
