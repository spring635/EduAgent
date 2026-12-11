<template>
  <section class="wrong-book-page" aria-labelledby="wrong-book-title">
    <div class="wrong-book-page__inner">
      <header class="wrong-book-hero">
        <h1 id="wrong-book-title">错题本</h1>
        <p>集中复习尚未完全掌握的知识点。</p>
      </header>

      <div class="wrong-book-filters" role="tablist" aria-label="错题状态筛选">
        <button
          v-for="filter in filterOptions"
          :key="filter.value"
          type="button"
          role="tab"
          class="wrong-book-filter"
          :class="{ 'wrong-book-filter--active': activeFilter === filter.value }"
          :aria-selected="activeFilter === filter.value"
          :data-testid="`wrong-filter-${filter.value}`"
          @click="activeFilter = filter.value"
        >
          {{ filter.label }}
        </button>
      </div>

      <div v-if="loading" class="wrong-book-state" aria-live="polite">
        <Loading class="wrong-book-state__loading" aria-hidden="true" />
        <span>正在加载错题记录…</span>
      </div>

      <div v-else-if="loadError" class="wrong-book-state wrong-book-state--error" role="alert">
        <Warning aria-hidden="true" />
        <strong>错题记录暂时无法加载，请稍后重试。</strong>
        <button type="button" @click="loadWrongAnswers">重新加载</button>
      </div>

      <div v-else-if="courseGroups.length === 0" class="wrong-book-state wrong-book-state--empty">
        <span class="wrong-book-state__icon" aria-hidden="true">
          <CircleCheck />
        </span>
        <strong>{{ emptyStateTitle }}</strong>
        <p>{{ emptyStateDescription }}</p>
      </div>

      <div v-else class="wrong-book-groups">
        <article v-for="group in courseGroups" :key="group.courseId" class="wrong-course-card">
          <button
            type="button"
            class="wrong-course-card__header"
            :aria-expanded="isCourseExpanded(group.courseId)"
            @click="toggleCourse(group.courseId)"
          >
            <span class="wrong-course-card__title">
              <FolderOpened aria-hidden="true" />
              <strong>课程 {{ group.courseId }}</strong>
            </span>
            <span class="wrong-course-card__summary">
              {{ group.items.length }} 道错题
              <span>{{ pendingCount(group.items) }} 道待复习</span>
              <ArrowUp v-if="isCourseExpanded(group.courseId)" aria-hidden="true" />
              <ArrowDown v-else aria-hidden="true" />
            </span>
          </button>

          <div v-if="isCourseExpanded(group.courseId)" class="wrong-test-section">
            <div class="wrong-test-section__header">
              <span class="wrong-test-section__title">
                <Reading aria-hidden="true" />
                <strong>课程测试</strong>
              </span>
              <span>{{ pendingCount(group.items) }} 道待复习</span>
            </div>

            <div class="wrong-items-table-wrap">
              <div class="wrong-items-table" role="table" aria-label="课程错题列表">
                <div class="wrong-items-table__header" role="row">
                  <span aria-hidden="true" />
                  <span role="columnheader">题目摘要</span>
                  <span role="columnheader">你的答案</span>
                  <span role="columnheader">正确答案</span>
                  <span role="columnheader">知识点</span>
                  <span role="columnheader">复习记录</span>
                  <span role="columnheader">操作</span>
                </div>

                <div
                  v-for="(item, index) in group.items"
                  :key="keyOf(item)"
                  class="wrong-item-row"
                  role="row"
                >
                  <span class="wrong-item-row__number">{{ index + 1 }}</span>
                  <p class="wrong-item-row__question">{{ item.question || '题目内容暂缺' }}</p>
                  <p>{{ item.answer || '未作答' }}</p>
                  <p>{{ item.correct_answer || '未提供' }}</p>
                  <p>{{ item.knowledge_tags.join('、') || '未标注' }}</p>
                  <div class="wrong-item-row__review">
                    <span class="wrong-status" :class="`wrong-status--${item.status}`">
                      {{ statusLabel(item.status) }}
                    </span>
                    <textarea
                      v-model="draftNotes[keyOf(item)]"
                      maxlength="5000"
                      :aria-label="`错题 ${item.item_id} 的复盘要点`"
                      placeholder="记录复盘要点（可选）"
                    />
                  </div>
                  <div class="wrong-item-row__actions">
                    <button
                      type="button"
                      class="wrong-action wrong-action--primary"
                      :data-testid="`retry-wrong-${item.course_id}-${item.item_id}`"
                      @click="retryItem(item)"
                    >
                      <RefreshLeft aria-hidden="true" />
                      重新练习
                    </button>
                    <button
                      v-if="item.status !== 'reviewing'"
                      type="button"
                      class="wrong-action"
                      :disabled="savingKey === keyOf(item)"
                      @click="updateItem(item, 'reviewing')"
                    >
                      开始复习
                    </button>
                    <button
                      v-if="item.status !== 'mastered'"
                      type="button"
                      class="wrong-action"
                      :disabled="savingKey === keyOf(item)"
                      @click="updateItem(item, 'mastered')"
                    >
                      <CollectionTag aria-hidden="true" />
                      标记已掌握
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </article>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  ArrowDown,
  ArrowUp,
  CircleCheck,
  CollectionTag,
  FolderOpened,
  Loading,
  Reading,
  RefreshLeft,
  Warning,
} from '@element-plus/icons-vue'
import { getWrongAnswers, updateWrongAnswer, type WrongAnswer } from '@/api/learning'
import { useUserStore } from '@/stores/user'
import { redirectToLoginWithCurrentRoute } from '@/utils/auth-redirect'
import { resolveVisualFixture } from '@/utils/visual-fixture'

type WrongFilter = 'all' | WrongAnswer['status']
interface WrongCourseGroup { courseId: number; items: WrongAnswer[] }

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const visualFixture = computed(() => resolveVisualFixture(route.query?.__visual))

const filterOptions: Array<{ value: WrongFilter; label: string }> = [
  { value: 'all', label: '全部' },
  { value: 'unreviewed', label: '未复习' },
  { value: 'reviewing', label: '复习中' },
  { value: 'mastered', label: '已掌握' },
]
const activeFilter = ref<WrongFilter>('all')
const loading = ref(false)
const loadError = ref(false)
const items = ref<WrongAnswer[]>([])
const expandedCourseIds = ref<number[]>([])
const savingKey = ref('')
const draftNotes = ref<Record<string, string>>({})

const filteredItems = computed(() => activeFilter.value === 'all'
  ? items.value
  : items.value.filter((item) => item.status === activeFilter.value))
const courseGroups = computed<WrongCourseGroup[]>(() => {
  const groups = new Map<number, WrongCourseGroup>()
  for (const item of filteredItems.value) {
    const existing = groups.get(item.course_id)
    if (existing) existing.items.push(item)
    else groups.set(item.course_id, { courseId: item.course_id, items: [item] })
  }
  return Array.from(groups.values())
})
const emptyStateTitle = computed(() => {
  if (!items.value.length) return '暂时没有错题'
  if (activeFilter.value === 'mastered') return '还没有已掌握的错题'
  return '当前筛选条件下没有错题'
})
const emptyStateDescription = computed(() => items.value.length
  ? '切换筛选条件可以查看其他错题记录。'
  : '完成课程测试后，答错的题目会自动汇总到这里。')

onMounted(() => void loadWrongAnswers())

async function loadWrongAnswers() {
  if (visualFixture.value === 'wrong-book') {
    applyItems(referenceWrongAnswers())
    return
  }
  if (!userStore.ensureValidSession()) {
    redirectToLoginWithCurrentRoute(router, route)
    return
  }
  loading.value = true
  loadError.value = false
  try {
    const result = await getWrongAnswers({ page: 1, page_size: 100 })
    applyItems(result.items)
  } catch {
    applyItems([])
    loadError.value = true
  } finally {
    loading.value = false
  }
}

function applyItems(nextItems: WrongAnswer[]) {
  items.value = nextItems
  draftNotes.value = Object.fromEntries(nextItems.map((item) => [keyOf(item), item.user_note ?? '']))
  const firstCourseId = nextItems[0]?.course_id
  expandedCourseIds.value = firstCourseId === undefined ? [] : [firstCourseId]
}

async function updateItem(item: WrongAnswer, status: WrongAnswer['status']) {
  const key = keyOf(item)
  savingKey.value = key
  try {
    const updated = await updateWrongAnswer(item.submission_id, item.item_id, {
      status,
      user_note: draftNotes.value[key]?.trim() || null,
      expected_updated_at: item.updated_at,
    })
    items.value = items.value.map((current) => keyOf(current) === key ? updated : current)
    draftNotes.value[key] = updated.user_note ?? ''
    ElMessage.success('错题状态已保存')
  } catch {
    ElMessage.error('错题状态更新失败，请刷新后重试。')
    await loadWrongAnswers()
  } finally {
    savingKey.value = ''
  }
}

function keyOf(item: WrongAnswer) { return `${item.submission_id}:${item.item_id}` }
function isCourseExpanded(courseId: number) { return expandedCourseIds.value.includes(courseId) }
function toggleCourse(courseId: number) {
  expandedCourseIds.value = isCourseExpanded(courseId)
    ? expandedCourseIds.value.filter((id) => id !== courseId)
    : [...expandedCourseIds.value, courseId]
}
function pendingCount(groupItems: WrongAnswer[]) { return groupItems.filter((item) => item.status !== 'mastered').length }
function statusLabel(status: WrongAnswer['status']) {
  return ({ unreviewed: '未复习', reviewing: '复习中', mastered: '已掌握' } as const)[status]
}
function retryItem(item: WrongAnswer) { void router.push(`/courses/${item.course_id}/test`) }

function referenceWrongAnswers(): WrongAnswer[] {
  const base: WrongAnswer = {
    submission_id: 9001,
    course_id: 101,
    item_id: '1',
    question: '在使用 OpenAI text-embedding-3-large 时，向量维度是多少？',
    answer: '1024',
    correct_answer: '3072',
    knowledge_tags: ['嵌入模型与向量维度'],
    status: 'unreviewed',
    user_note: '混淆了不同模型的输出维度。',
    last_reviewed_at: null,
    updated_at: '2026-08-09T10:15:00+08:00',
    submitted_at: '2026-08-09T10:15:00+08:00',
  }
  return [
    base,
    { ...base, item_id: '2', question: '哪种距离度量通常用于衡量语义相似度？', answer: '欧氏距离', correct_answer: '余弦相似度', knowledge_tags: ['向量相似度度量'] },
    { ...base, item_id: '3', question: 'FAISS IndexFlatIP 适用于哪种相似度计算？', answer: '欧氏距离', correct_answer: '内积', knowledge_tags: ['FAISS 索引类型'] },
  ]
}
</script>

<style scoped lang="scss">
.wrong-book-page { min-height: calc(100vh - var(--ea-header-height) - var(--ea-footer-min-height)); color: var(--ea-text-primary); background: #fff; }
.wrong-book-page__inner { width: min(var(--ea-user-page-max-width), calc(100% - 80px)); margin: 0 auto; padding: 33px 0 54px; }
.wrong-book-hero h1 { margin: 0; color: #071224; font-size: 36px; line-height: 1.35; }
.wrong-book-hero p { margin: 5px 0 0; color: var(--ea-text-secondary); font-size: 16px; }
.wrong-book-filters { display: inline-flex; margin-top: 28px; border: 1px solid var(--ea-border); border-radius: 8px; background: #fff; }
.wrong-book-filter { min-width: 92px; height: 40px; color: var(--ea-text-secondary); border-radius: 7px; }
.wrong-book-filter--active { color: var(--ea-primary); border: 1px solid var(--ea-primary); background: #fff; }
.wrong-book-groups { display: grid; gap: 10px; margin-top: 18px; }
.wrong-course-card { overflow: hidden; border: 1px solid var(--ea-border); border-radius: 10px; background: #fff; }
.wrong-course-card__header,
.wrong-test-section__header { display: flex; width: 100%; align-items: center; justify-content: space-between; gap: 20px; color: #111827; text-align: left; background: #fff; }
.wrong-course-card__header { min-height: 69px; padding: 0 27px; }
.wrong-course-card__title,
.wrong-test-section__title,
.wrong-course-card__summary { display: inline-flex; align-items: center; gap: 13px; }
.wrong-course-card__title svg { width: 25px; color: #111827; }
.wrong-course-card__summary { color: var(--ea-text-secondary); font-size: 13px; }
.wrong-course-card__summary > span { color: #60708a; }
.wrong-course-card__summary > svg { width: 16px; }
.wrong-test-section { margin: 0 11px 11px; overflow: hidden; border: 1px solid var(--ea-border); border-radius: 9px; }
.wrong-test-section__header { min-height: 64px; padding: 0 26px; border-bottom: 1px solid var(--ea-border); }
.wrong-test-section__header > span:last-child { color: var(--ea-text-secondary); font-size: 13px; }
.wrong-test-section__title svg { width: 24px; color: var(--ea-primary); }
.wrong-items-table-wrap { overflow-x: auto; padding: 0 10px 10px; }
.wrong-items-table { min-width: 1320px; }
.wrong-items-table__header,
.wrong-item-row { display: grid; grid-template-columns: 38px minmax(250px, 1.7fr) minmax(130px, 1fr) minmax(160px, 1.1fr) minmax(145px, 1fr) minmax(185px, 1.2fr) 220px; align-items: center; gap: 16px; }
.wrong-items-table__header { height: 50px; color: var(--ea-text-secondary); font-size: 13px; }
.wrong-item-row { min-height: 90px; padding: 10px 12px; border: 1px solid var(--ea-border); border-radius: 8px; }
.wrong-item-row + .wrong-item-row { margin-top: 8px; }
.wrong-item-row p { margin: 0; color: #536178; font-size: 13px; line-height: 1.55; }
.wrong-item-row__question { color: #26364e !important; }
.wrong-item-row__number { display: inline-flex; width: 29px; height: 29px; align-items: center; justify-content: center; color: var(--ea-primary); border-radius: 6px; background: var(--ea-primary-soft); }
.wrong-item-row__review { display: grid; gap: 7px; }
.wrong-item-row__review textarea { width: 100%; min-height: 42px; padding: 7px; color: #536178; font: inherit; font-size: 12px; resize: vertical; border: 1px solid var(--ea-border); border-radius: 6px; }
.wrong-status { width: max-content; padding: 3px 8px; font-size: 11px; border-radius: 10px; }
.wrong-status--unreviewed { color: #64748b; background: #f1f5f9; }
.wrong-status--reviewing { color: #b45309; background: #fff7ed; }
.wrong-status--mastered { color: #047857; background: #ecfdf5; }
.wrong-item-row__actions { display: flex; flex-wrap: wrap; gap: 7px; }
.wrong-action { display: inline-flex; min-height: 34px; align-items: center; gap: 6px; padding: 0 10px; color: #334155; font-size: 12px; border: 1px solid var(--ea-border); border-radius: 6px; background: #fff; }
.wrong-action svg { width: 15px; }
.wrong-action--primary { color: var(--ea-primary); border-color: var(--ea-primary); }
.wrong-action:disabled { cursor: wait; opacity: 0.55; }
.wrong-book-state { display: flex; min-height: 430px; flex-direction: column; align-items: center; justify-content: center; gap: 12px; color: var(--ea-text-secondary); text-align: center; }
.wrong-book-state > svg { width: 36px; color: var(--ea-primary); }
.wrong-book-state__loading { animation: wrong-book-spin 1s linear infinite; }
.wrong-book-state--error button { height: 38px; padding: 0 16px; color: #fff; border-radius: 6px; background: var(--ea-primary); }
.wrong-book-state__icon { display: inline-flex; width: 60px; height: 60px; align-items: center; justify-content: center; color: #10b981; border-radius: 50%; background: #ecfdf5; }
.wrong-book-state__icon svg { width: 30px; }
.wrong-book-state--empty p { margin: 0; }
@keyframes wrong-book-spin { to { transform: rotate(360deg); } }
@media (max-width: 760px) { .wrong-book-page__inner { width: calc(100% - 32px); } .wrong-book-filters { display: grid; grid-template-columns: repeat(2, 1fr); width: 100%; } .wrong-book-filter { width: 100%; } .wrong-course-card__header { align-items: flex-start; flex-direction: column; padding: 18px; } }
</style>
