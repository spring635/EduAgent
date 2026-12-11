<template>
  <section
    class="learning-records-page"
    aria-labelledby="learning-records-title"
  >
    <div class="learning-records-page__inner">
      <header class="records-heading">
        <div>
          <h1 id="learning-records-title">
            学习记录
          </h1>
          <p>回顾你的课程学习、练习和测评活动。</p>
        </div>

        <div
          class="records-range"
          role="tablist"
          aria-label="学习记录时间范围"
        >
          <button
            v-for="option in RANGE_OPTIONS"
            :key="option.value"
            :data-testid="`record-range-${option.value}`"
            class="records-range__option"
            :class="{ 'records-range__option--active': selectedRange === option.value }"
            type="button"
            role="tab"
            :aria-selected="selectedRange === option.value"
            @click="selectedRange = option.value"
          >
            {{ option.label }}
          </button>
        </div>
      </header>

      <div
        v-if="loading"
        class="records-state"
        role="status"
      >
        <el-icon class="records-state__loading">
          <Loading />
        </el-icon>
        <p>正在加载学习记录…</p>
      </div>

      <div
        v-else-if="errorMessage"
        class="records-state records-state--error"
        role="alert"
      >
        <h2>学习记录加载失败</h2>
        <p>暂时无法获取学习记录，请稍后重试。</p>
        <button
          type="button"
          @click="loadRecords"
        >
          重新加载
        </button>
      </div>

      <div
        v-else-if="groupedEntries.length"
        class="records-timeline"
      >
        <section
          v-for="group in groupedEntries"
          :key="group.key"
          class="timeline-group"
          :aria-labelledby="`timeline-group-${group.key}`"
        >
          <h2 :id="`timeline-group-${group.key}`">
            {{ group.label }}
          </h2>
          <div class="timeline-group__events">
            <article
              v-for="entry in group.entries"
              :key="entry.id"
              class="timeline-entry"
            >
              <span
                class="timeline-entry__dot"
                aria-hidden="true"
              />
              <time
                :datetime="entry.timestamp"
                class="timeline-entry__time"
              >
                {{ entry.timeLabel }}
              </time>
              <span
                class="timeline-entry__icon"
                aria-hidden="true"
              >
                <el-icon><component :is="iconFor(entry.kind)" /></el-icon>
              </span>
              <button
                class="timeline-entry__content"
                :data-testid="`record-link-${entry.recordId}`"
                type="button"
                :aria-label="`${entry.label}，查看课程`"
                @click="openCourse(entry.courseId)"
              >
                <span class="timeline-entry__label">{{ entry.label }}</span>
                <span
                  v-if="entry.score !== null"
                  class="timeline-entry__score"
                >
                  得分 {{ formatScore(entry.score) }}
                </span>
                <el-icon class="timeline-entry__arrow">
                  <ArrowRight />
                </el-icon>
              </button>
            </article>
          </div>
        </section>
      </div>

      <div
        v-else
        class="records-state records-state--empty"
      >
        <el-icon><Calendar /></el-icon>
        <h2>暂无学习记录</h2>
        <p>开始课程学习并保存进度后，这里会显示真实记录。</p>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ArrowRight, Calendar, Document, EditPen, Loading, Reading } from '@element-plus/icons-vue'
import { useRoute, useRouter } from 'vue-router'
import { learningApi, type LearningRecordListItem } from '@/api/learning'
import { useUserStore } from '@/stores/user'
import { redirectToLoginWithCurrentRoute } from '@/utils/auth-redirect'
import { resolveVisualFixture } from '@/utils/visual-fixture'

type RangeValue = '7' | '30' | 'all'
type EntryKind = 'course' | 'practice' | 'test'
type GroupKey = 'today' | 'yesterday' | 'earlier' | 'unknown'

interface TimelineEntry {
  id: string
  recordId: number
  courseId: number
  timestamp: string
  timestampMs: number | null
  timeLabel: string
  label: string
  kind: EntryKind
  score: number | null
}

interface TimelineGroup {
  key: GroupKey
  label: string
  entries: TimelineEntry[]
}

const RANGE_OPTIONS: Array<{ value: RangeValue; label: string }> = [
  { value: '7', label: '最近7天' },
  { value: '30', label: '最近30天' },
  { value: 'all', label: '全部' },
]

const FIXTURE_NOW = new Date('2026-08-10T12:00:00+08:00')
const VISUAL_ENTRIES: TimelineEntry[] = [
  {
    id: 'fixture-course-1', recordId: 101, courseId: 31,
    timestamp: '2026-08-10T09:30:00+08:00', timestampMs: Date.parse('2026-08-10T09:30:00+08:00'),
    timeLabel: '09:30', label: '完成《RAG后端开发实战》第3章学习', kind: 'course', score: null,
  },
  {
    id: 'fixture-practice-1', recordId: 102, courseId: 31,
    timestamp: '2026-08-10T10:15:00+08:00', timestampMs: Date.parse('2026-08-10T10:15:00+08:00'),
    timeLabel: '10:15', label: '提交“向量检索实战”练习', kind: 'practice', score: null,
  },
  {
    id: 'fixture-test-1', recordId: 103, courseId: 31,
    timestamp: '2026-08-09T20:40:00+08:00', timestampMs: Date.parse('2026-08-09T20:40:00+08:00'),
    timeLabel: '20:40', label: '完成第2章阶段测评', kind: 'test', score: 86,
  },
  {
    id: 'fixture-course-2', recordId: 104, courseId: 32,
    timestamp: '2026-08-08T18:20:00+08:00', timestampMs: Date.parse('2026-08-08T18:20:00+08:00'),
    timeLabel: '18:20', label: '完成《RAG零基础入门》第1章学习', kind: 'course', score: null,
  },
  {
    id: 'fixture-practice-2', recordId: 105, courseId: 32,
    timestamp: '2026-08-08T19:05:00+08:00', timestampMs: Date.parse('2026-08-08T19:05:00+08:00'),
    timeLabel: '19:05', label: '提交“文档分块基础练习”', kind: 'practice', score: null,
  },
]

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const records = ref<LearningRecordListItem[]>([])
const loading = ref(false)
const errorMessage = ref('')
const selectedRange = ref<RangeValue>('7')

const visualFixture = computed(() => resolveVisualFixture(route.query?.__visual))
const usesVisualFixture = computed(() => visualFixture.value === 'learning-records')

function parseTimestamp(value: string) {
  if (!value) return null
  const normalized = /^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00` : value
  const parsed = Date.parse(normalized)
  return Number.isFinite(parsed) ? parsed : null
}

function formatTime(value: string, timestampMs: number | null) {
  if (!timestampMs || !/[T ]\d{2}:\d{2}/.test(value)) return '时间未提供'
  return new Intl.DateTimeFormat('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).format(new Date(timestampMs))
}

function eventKind(record: LearningRecordListItem): EntryKind {
  if (record.testScore !== null) return 'test'
  if (record.practiceStatus !== 'not_started') return 'practice'
  return 'course'
}

function publicRecordLabel(record: LearningRecordListItem, kind: EntryKind) {
  if (kind === 'test') return `完成《${record.courseTitle}》阶段测评`
  if (kind === 'practice') {
    return record.practiceStatus === 'completed'
      ? `完成《${record.courseTitle}》实操`
      : `记录《${record.courseTitle}》实操进度`
  }
  if (record.completionStatus === 'completed') return `完成《${record.courseTitle}》课程学习`
  return `更新《${record.courseTitle}》学习进度`
}

function toTimelineEntry(record: LearningRecordListItem): TimelineEntry {
  const timestamp = record.updatedTimestamp || record.createdTimestamp || record.updatedAt || record.createdAt
  const timestampMs = parseTimestamp(timestamp)
  const kind = eventKind(record)
  return {
    id: `record-${record.id}`,
    recordId: record.id,
    courseId: record.courseId,
    timestamp,
    timestampMs,
    timeLabel: formatTime(timestamp, timestampMs),
    label: publicRecordLabel(record, kind),
    kind,
    score: record.testScore,
  }
}

const timelineEntries = computed(() => (
  usesVisualFixture.value ? VISUAL_ENTRIES : records.value.map(toTimelineEntry)
))

function localDayStart(value: Date) {
  return new Date(value.getFullYear(), value.getMonth(), value.getDate()).getTime()
}

function relativeDay(entry: TimelineEntry, now: Date) {
  if (entry.timestampMs === null) return null
  const entryDate = new Date(entry.timestampMs)
  return Math.round((localDayStart(now) - localDayStart(entryDate)) / 86_400_000)
}

const visibleEntries = computed(() => {
  const now = usesVisualFixture.value ? FIXTURE_NOW : new Date()
  const maxDay = selectedRange.value === '7' ? 6 : selectedRange.value === '30' ? 29 : null

  return timelineEntries.value
    .filter((entry) => {
      if (maxDay === null || entry.timestampMs === null) return true
      const day = relativeDay(entry, now)
      return day !== null && day >= 0 && day <= maxDay
    })
    .sort((left, right) => {
      if (left.timestampMs === null && right.timestampMs === null) return 0
      if (left.timestampMs === null) return 1
      if (right.timestampMs === null) return -1
      const leftDay = localDayStart(new Date(left.timestampMs))
      const rightDay = localDayStart(new Date(right.timestampMs))
      return leftDay === rightDay
        ? left.timestampMs - right.timestampMs
        : rightDay - leftDay
    })
})

const GROUP_META: Record<GroupKey, { label: string; order: number }> = {
  today: { label: '今天', order: 0 },
  yesterday: { label: '昨天', order: 1 },
  earlier: { label: '更早', order: 2 },
  unknown: { label: '日期未提供', order: 3 },
}

const groupedEntries = computed<TimelineGroup[]>(() => {
  const now = usesVisualFixture.value ? FIXTURE_NOW : new Date()
  const groups = new Map<GroupKey, TimelineEntry[]>()

  visibleEntries.value.forEach((entry) => {
    const day = relativeDay(entry, now)
    const key: GroupKey = day === null
      ? 'unknown'
      : day === 0
        ? 'today'
        : day === 1
          ? 'yesterday'
          : 'earlier'
    groups.set(key, [...(groups.get(key) || []), entry])
  })

  return [...groups.entries()]
    .sort(([left], [right]) => GROUP_META[left].order - GROUP_META[right].order)
    .map(([key, entries]) => ({ key, label: GROUP_META[key].label, entries }))
})

function iconFor(kind: EntryKind) {
  if (kind === 'test') return Document
  if (kind === 'practice') return EditPen
  return Reading
}

function formatScore(value: number) {
  return Number.isInteger(value) ? String(value) : value.toFixed(1)
}

async function loadRecords() {
  if (usesVisualFixture.value) return
  if (!userStore.ensureValidSession()) {
    records.value = []
    redirectToLoginWithCurrentRoute(router, route)
    return
  }

  loading.value = true
  errorMessage.value = ''
  try {
    const result = await learningApi.getLearningRecords({ page: 1, page_size: 100 })
    records.value = result.items
  } catch {
    records.value = []
    errorMessage.value = '学习记录加载失败'
  } finally {
    loading.value = false
  }
}

function openCourse(courseId: number) {
  if (courseId > 0) void router.push(`/courses/${courseId}`)
}

onMounted(() => {
  void loadRecords()
})
</script>

<style scoped lang="scss">
.learning-records-page {
  min-height: calc(100vh - var(--ea-header-height));
  color: var(--ea-text-primary);
  background: #fff;
}

.learning-records-page__inner {
  width: min(var(--ea-user-page-max-width), calc(100% - 48px));
  min-height: calc(100vh - var(--ea-header-height));
  margin: 0 auto;
  padding: 69px 0 58px 32px;
}

.records-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.records-heading h1 {
  margin: 0;
  color: #111827;
  font-size: 38px;
  font-weight: 700;
  line-height: 1.28;
  letter-spacing: -0.8px;
}

.records-heading p {
  margin: 16px 0 0;
  color: #64748b;
  font-size: 16px;
  line-height: 1.6;
}

.records-range {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  width: 315px;
  height: 52px;
  padding: 5px;
  border: 1px solid #dfe5ed;
  border-radius: 8px;
  background: #fff;
  transform: translateY(11px);
}

.records-range__option {
  color: #667085;
  font-family: inherit;
  font-size: 16px;
  font-weight: 500;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  cursor: pointer;
}

.records-range__option--active {
  color: #075cf6;
  border-color: #e0e8f5;
  background: #fff;
  box-shadow: 0 1px 5px rgba(15, 23, 42, 0.05);
}

.records-range__option:focus-visible,
.timeline-entry__content:focus-visible,
.records-state button:focus-visible {
  outline: 3px solid rgba(7, 92, 246, 0.22);
  outline-offset: 2px;
}

.records-timeline {
  margin-top: 46px;
}

.timeline-group + .timeline-group {
  margin-top: 31px;
}

.timeline-group h2 {
  margin: 0;
  color: #111827;
  font-size: 21px;
  font-weight: 650;
  line-height: 30px;
}

.timeline-group__events {
  position: relative;
  margin-top: 13px;
  padding-left: 65px;
}

.timeline-group__events::before {
  position: absolute;
  top: 0;
  bottom: -10px;
  left: 11px;
  width: 1px;
  background: #dfe4ec;
  content: '';
}

.timeline-entry {
  position: relative;
  display: grid;
  min-height: 88px;
  grid-template-columns: 52px 52px minmax(0, 1fr);
  align-items: center;
  column-gap: 24px;
  border-bottom: 1px solid #e2e7ee;
}

.timeline-entry:last-child {
  border-bottom-color: transparent;
}

.timeline-entry__dot {
  position: absolute;
  top: 50%;
  left: -60px;
  width: 14px;
  height: 14px;
  border: 1.5px solid #b9c4d5;
  border-radius: 50%;
  background: #fff;
  transform: translateY(-50%);
}

.timeline-entry__time {
  color: #63708a;
  font-size: 19px;
  line-height: 1;
}

.timeline-entry__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 52px;
  height: 52px;
  color: #075cf6;
  font-size: 27px;
  border: 1px solid #dfe5ed;
  border-radius: 10px;
  background: #fff;
}

.timeline-entry__content {
  display: grid;
  min-width: 0;
  height: 100%;
  grid-template-columns: auto 1fr auto;
  align-items: center;
  gap: 18px;
  padding: 0 10px 0 4px;
  color: #111827;
  font-family: inherit;
  text-align: left;
  background: transparent;
  cursor: pointer;
}

.timeline-entry__label {
  overflow: hidden;
  font-size: 17px;
  font-weight: 500;
  line-height: 1.55;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.timeline-entry__score {
  justify-self: start;
  padding: 4px 12px;
  color: #075cf6;
  font-size: 16px;
  line-height: 1.4;
  border: 1px solid #cfe0ff;
  border-radius: 8px;
  background: #f4f8ff;
}

.timeline-entry__arrow {
  justify-self: end;
  color: #536176;
  font-size: 18px;
}

.records-state {
  display: flex;
  min-height: 520px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  color: #64748b;
  text-align: center;
}

.records-state > .el-icon {
  color: #8a98ad;
  font-size: 36px;
}

.records-state h2,
.records-state p {
  margin: 0;
}

.records-state h2 {
  color: #1f2937;
  font-size: 19px;
}

.records-state p {
  font-size: 15px;
}

.records-state button {
  min-width: 128px;
  height: 42px;
  margin-top: 8px;
  color: #fff;
  font-family: inherit;
  font-size: 14px;
  border-radius: 7px;
  background: #075cf6;
  cursor: pointer;
}

.records-state__loading {
  animation: records-spin 0.9s linear infinite;
}

@keyframes records-spin {
  to { transform: rotate(360deg); }
}

@media (max-width: 900px) {
  .learning-records-page__inner {
    width: min(100% - 36px, 720px);
    padding: 36px 0 48px;
  }

  .records-heading {
    align-items: flex-start;
    flex-direction: column;
    gap: 24px;
  }

  .records-range {
    width: 100%;
    transform: none;
  }

  .records-timeline {
    margin-top: 36px;
  }

  .timeline-group__events {
    padding-left: 42px;
  }

  .timeline-group__events::before {
    left: 7px;
  }

  .timeline-entry {
    grid-template-columns: 50px minmax(0, 1fr);
    column-gap: 14px;
  }

  .timeline-entry__dot {
    left: -41px;
  }

  .timeline-entry__time {
    position: absolute;
    top: 8px;
    left: 64px;
    z-index: 1;
    font-size: 13px;
  }

  .timeline-entry__icon {
    width: 50px;
    height: 50px;
  }

  .timeline-entry__content {
    min-height: 82px;
    grid-template-columns: minmax(0, 1fr) auto;
    padding-top: 17px;
  }

  .timeline-entry__score {
    display: none;
  }
}

@media (max-width: 520px) {
  .learning-records-page__inner {
    width: calc(100% - 28px);
  }

  .records-heading h1 {
    font-size: 32px;
  }

  .timeline-entry__label {
    font-size: 15px;
    white-space: normal;
  }
}
</style>
