<template>
  <section
    class="learning-report-page"
    aria-labelledby="learning-report-title"
  >
    <div class="report-page__inner">
      <header class="report-heading">
        <div>
          <h1 id="learning-report-title">
            学情报告
          </h1>
          <p>根据真实学习活动，了解你当前的RAG学习状态。</p>
        </div>

        <label class="report-scope">
          <span>时间范围</span>
          <select
            v-model="selectedRange"
            data-testid="report-range"
            :disabled="!usesVisualFixture"
          >
            <option
              v-if="usesVisualFixture"
              value="30"
            >最近30天</option>
            <option value="all">全部数据</option>
          </select>
        </label>

        <ReadAloudControl
          :target="reportContent"
          context="learning-report"
        />
      </header>

      <div
        v-if="loading"
        class="report-request-state"
        aria-live="polite"
      >
        <el-icon class="report-request-state__icon is-loading">
          <Loading />
        </el-icon>
        <span>正在加载学情报告...</span>
      </div>

      <div
        v-else-if="hasRequestError"
        class="report-request-state"
        role="alert"
      >
        <el-icon class="report-request-state__icon">
          <Warning />
        </el-icon>
        <strong>暂时无法加载学情报告</strong>
        <p>请稍后重试，已有学习记录不会受到影响。</p>
        <button
          data-testid="reload-report"
          type="button"
          @click="loadReport"
        >
          重新加载
        </button>
      </div>

      <template v-else>
        <div
          ref="reportContent"
          class="report-body"
        >
        <div class="report-top-grid">
          <section
            class="report-card report-card--overview"
            aria-labelledby="overview-title"
          >
            <header class="report-card__heading">
              <el-icon><DataLine /></el-icon>
              <h2 id="overview-title">
                学习概览
              </h2>
            </header>

            <div
              v-if="hasCompleteEvidence"
              class="overview-metrics"
            >
              <div
                v-for="metric in overviewMetrics"
                :key="metric.label"
                class="overview-metric"
              >
                <span>{{ metric.label }}</span>
                <strong>{{ metric.value }}</strong>
              </div>
            </div>
            <div
              v-else
              class="report-empty report-empty--overview"
            >
              <el-icon class="report-empty__icon">
                <Document />
              </el-icon>
              <strong>还没有足够的数据生成完整学情报告。</strong>
              <p>完成更多课程学习和测评后，这里会逐步形成你的学习分析。</p>
            </div>
          </section>

          <section
            class="report-card report-card--knowledge"
            aria-labelledby="knowledge-title"
          >
            <header class="report-card__heading">
              <el-icon><Reading /></el-icon>
              <h2 id="knowledge-title">
                知识掌握
              </h2>
            </header>

            <div
              v-if="usesVisualFixture"
              class="knowledge-list knowledge-list--fixture"
            >
              <div
                v-for="item in fixtureKnowledgeItems"
                :key="item"
                class="knowledge-row"
              >
                <span>{{ item }}</span>
                <div
                  class="knowledge-skeleton"
                  aria-hidden="true"
                >
                  <i />
                  <b />
                </div>
              </div>
            </div>
            <div
              v-else-if="hasCompleteEvidence && masteryItems.length"
              class="knowledge-list"
            >
              <div
                v-for="item in masteryItems"
                :key="`${item.courseId}-${item.label}`"
                class="knowledge-row knowledge-row--measured"
              >
                <span>{{ item.label }}</span>
                <div class="mastery-value">
                  <div
                    class="mastery-track"
                    aria-hidden="true"
                  >
                    <i :style="{ width: `${item.value}%` }" />
                  </div>
                  <strong>{{ item.value }}%</strong>
                </div>
              </div>
            </div>
            <div
              v-else
              class="knowledge-empty"
            >
              完成课程学习和测评后，将在这里展示真实知识掌握情况。
            </div>
          </section>
        </div>

        <div class="report-bottom-grid">
          <section
            class="report-card report-card--reinforce"
            aria-labelledby="reinforce-title"
          >
            <header class="report-card__heading">
              <el-icon><Aim /></el-icon>
              <h2 id="reinforce-title">
                需要重点加强
              </h2>
            </header>

            <div
              v-if="hasCompleteEvidence && report?.knowledge_gaps.length"
              class="reinforce-list"
            >
              <article
                v-for="gap in report.knowledge_gaps"
                :key="gap.name"
                class="reinforce-item"
              >
                <div>
                  <strong>{{ gap.name }}</strong>
                  <span>{{ getSeverityLabel(gap.severity) }}</span>
                </div>
                <p>{{ gap.suggestion || '建议结合后续练习继续巩固。' }}</p>
              </article>
            </div>
            <div
              v-else
              class="report-empty report-empty--reinforce"
            >
              <el-icon class="report-empty__icon">
                <Tickets />
              </el-icon>
              <strong>还没有足够的数据生成完整学情报告。</strong>
              <p>完成更多课程学习和测评后，这里会逐步为你识别出需要加强的知识点。</p>
            </div>
          </section>

          <section
            class="report-card report-card--trend"
            aria-labelledby="trend-title"
          >
            <header class="report-card__heading">
              <el-icon><DataLine /></el-icon>
              <h2 id="trend-title">
                学习趋势
              </h2>
            </header>

            <div class="trend-chart-wrap">
              <div
                ref="trendChartRef"
                class="trend-chart"
                aria-label="学习趋势图"
              />
              <div
                v-if="!hasCompleteEvidence"
                class="trend-empty"
              >
                <el-icon class="report-empty__icon">
                  <DataLine />
                </el-icon>
                <strong>还没有足够的学习活动数据。</strong>
                <p>持续学习更多课程和完成测评，趋势将逐步呈现。</p>
              </div>
              <div
                v-if="!hasCompleteEvidence"
                class="trend-date-labels"
                aria-hidden="true"
              >
                <span
                  v-for="label in emptyTrendLabels"
                  :key="label"
                >{{ label }}</span>
              </div>
            </div>
          </section>
        </div>

        <section
          v-if="report && !usesVisualFixture"
          class="report-evidence"
          aria-labelledby="report-evidence-title"
        >
          <header class="report-evidence__heading">
            <div>
              <h2 id="report-evidence-title">可信测量摘要</h2>
              <p>未形成正式测量的数据会明确标为“尚未测量”，不会用零值或演示数据替代。</p>
            </div>
          </header>

          <div class="report-evidence__metrics">
            <div><span>已学课程:</span><strong>{{ report.summary.studied_courses }}</strong></div>
            <div><span>平均进度:</span><strong>{{ `${clampPercent(report.summary.average_progress)}%` }}</strong></div>
            <div><span>平均得分:</span><strong>{{ hasTestMeasurement ? `${clampPercent(report.summary.average_score)}%` : '尚未测量' }}</strong></div>
            <div><span>实操完成率:</span><strong>{{ hasPracticeMeasurement ? `${clampPercent(report.summary.practice_completion_rate)}%` : '尚未测量' }}</strong></div>
          </div>

          <section class="report-contract-card" aria-labelledby="mastery-report-title">
            <header class="report-contract-card__header">
              <div>
                <h3 id="mastery-report-title">知识点掌握度（可回放）</h3>
                <p>掌握度只由可回放证据投影得出，不由旧错题状态或演示数据直接改写。</p>
              </div>
              <div class="mastery-scope-switch" role="group" aria-label="掌握度数据范围">
                <button
                  type="button"
                  data-testid="mastery-formal-scope"
                  :class="{ 'is-active': masteryScope === 'formal' }"
                  :aria-pressed="masteryScope === 'formal'"
                  @click="selectMasteryScope('formal')"
                >
                  Formal 正式数据
                </button>
                <button
                  type="button"
                  data-testid="mastery-demo-scope"
                  :class="{ 'is-active': masteryScope === 'demo' }"
                  :aria-pressed="masteryScope === 'demo'"
                  @click="selectMasteryScope('demo')"
                >
                  查看演示数据
                </button>
              </div>
            </header>

            <p v-if="isDemoMastery" class="report-contract-card__demo" role="status">
              当前展示的是 Demo 演示数据，不代表正式学习结论。
            </p>
            <p v-if="masteryError" class="report-contract-card__notice" role="status">
              {{ masteryError }} 不会自动切换到 Demo 数据。
            </p>
            <p v-else-if="masteryLoading" class="report-contract-card__muted" role="status">
              正在加载掌握度投影…
            </p>
            <template v-else-if="mastery">
              <p v-if="masteryCatalogMessage" class="report-contract-card__muted" role="status">
                {{ masteryCatalogMessage }}
              </p>
              <div class="report-mastery-summary" :aria-label="`${mastery.data_scope} 知识点掌握度汇总`">
                <div v-for="entry in masterySummaryEntries" :key="entry.status">
                  <span>{{ masteryStatusLabel(entry.status) }}</span>
                  <strong>{{ entry.count }}</strong>
                </div>
              </div>
              <div v-if="mastery.items.length" class="report-mastery-items">
                <article v-for="item in mastery.items" :key="item.knowledge_key">
                  <header>
                    <strong>{{ item.label }}</strong>
                    <span>{{ masteryStatusLabel(item.status) }}</span>
                  </header>
                  <div>
                    <span>合格证据 {{ item.eligible_observation_count }}/{{ item.required_observation_count }}</span>
                    <span>提交 {{ item.distinct_submission_count }}</span>
                    <span>加权正确率 {{ formatMasteryAccuracy(item.weighted_accuracy) }}</span>
                  </div>
                  <p>{{ item.explanation }}</p>
                  <p v-if="item.remedial_hint">下一步：{{ item.remedial_hint }}</p>
                </article>
              </div>
              <p v-else class="report-contract-card__muted">尚未形成知识点测量</p>
              <p v-if="mastery.weak_points.length" class="report-contract-card__weak-points">
                当前重点复习：{{ mastery.weak_points.join('、') }}
              </p>
            </template>
            <p v-else class="report-contract-card__muted">掌握度暂不可用</p>
          </section>

          <section
            class="report-contract-card"
            data-testid="review-memory-report-summary"
            aria-labelledby="review-memory-title"
          >
            <h3 id="review-memory-title">复习与记忆摘要（只读）</h3>
            <template v-if="reviewMemorySummary">
              <p class="report-contract-card__muted">仅显示当前用户的 Formal 正式投影，不会用演示数据补位。</p>
              <p
                v-if="reviewMemorySummary.review.catalog_status === 'not_materialized'"
                class="report-contract-card__notice"
                role="status"
              >
                正式复习目录尚未物化，因此没有可调度的正式卡片。
              </p>
              <div class="report-review-summary">
                <div><span>逾期</span><strong>{{ reviewMemorySummary.review.summary.overdue }}</strong></div>
                <div><span>到期</span><strong>{{ reviewMemorySummary.review.summary.due }}</strong></div>
                <div><span>待到期</span><strong>{{ reviewMemorySummary.review.summary.upcoming }}</strong></div>
                <div><span>可执行候选</span><strong>{{ reviewMemorySummary.review.candidate_count }}</strong></div>
              </div>
              <div class="report-review-details">
                <span>{{ reviewParameterStatusLabel(reviewMemorySummary.review.parameter_status) }}</span>
                <span>活动记忆 {{ reviewMemorySummary.memory.active_fact_count }}</span>
                <span>冲突 {{ reviewMemorySummary.memory.conflict_count }}</span>
                <span v-for="consent in reviewMemorySummary.memory.consents" :key="consent.purpose">
                  {{ memoryConsentLabel(consent.purpose) }}：{{ consent.active ? '已同意' : '未同意或已撤回' }}
                </span>
              </div>
            </template>
            <p v-else class="report-contract-card__muted">
              当前报告未返回 Stage 8 正式摘要；页面不会请求或展示演示复习、记忆数据。
            </p>
          </section>

          <section v-if="phase4Report" class="report-contract-card" aria-labelledby="strict-report-title">
            <h3 id="strict-report-title">严格学习结论</h3>
            <div class="strict-report-summary">
              <div><span>数据充分性</span><strong>{{ getDataSufficiencyLabel(phase4Report.data_sufficiency) }}</strong></div>
              <div><span>测量状态</span><strong>{{ getMeasurementStatusLabel(phase4Report.measurement_status) }}</strong></div>
              <div><span>难度适配</span><strong>{{ getDifficultyFitLabel(phase4Report.difficulty_fit.status) }}</strong></div>
            </div>
            <div class="strict-report-grid">
              <section>
                <h4>薄弱点</h4>
                <article v-for="item in phase4Report.weak_points" :key="item.knowledge_tag">
                  <strong>{{ item.knowledge_tag }}</strong>
                  <p>{{ item.finding }}</p>
                  <p>{{ item.next_action }}</p>
                </article>
                <p v-if="!phase4Report.weak_points.length" class="report-contract-card__muted">当前没有足够证据形成薄弱点结论。</p>
              </section>
              <section>
                <h4>难度适配</h4>
                <p v-for="item in phase4Report.difficulty_fit.evidence" :key="item">{{ item }}</p>
                <p v-if="!phase4Report.difficulty_fit.evidence.length" class="report-contract-card__muted">尚未形成难度适配证据。</p>
              </section>
              <section>
                <h4>课程结构标签</h4>
                <p>已覆盖：{{ phase4Report.course_tag_coverage.covered_tags.join('、') || '暂无' }}</p>
                <p>未观察：{{ phase4Report.course_tag_coverage.unobserved_tags.join('、') || '暂无' }}</p>
              </section>
              <section>
                <h4>学习内容覆盖</h4>
                <p>已覆盖：{{ phase4Report.learning_content_coverage.covered_tags.join('、') || '暂无' }}</p>
                <p>未观察：{{ phase4Report.learning_content_coverage.unobserved_tags.join('、') || '暂无' }}</p>
              </section>
              <section>
                <h4>下一步行动</h4>
                <ul><li v-for="item in phase4Report.next_actions" :key="item">{{ item }}</li></ul>
              </section>
              <section>
                <h4>尚未测量项</h4>
                <ul><li v-for="item in phase4Report.unmeasured_items" :key="item">{{ item }}</li></ul>
                <p v-if="!phase4Report.unmeasured_items.length" class="report-contract-card__muted">当前没有待补充的测量项。</p>
              </section>
            </div>
          </section>
        </section>
        </div>
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import * as echarts from 'echarts'
import type { EChartsType } from 'echarts'
import {
  Aim,
  DataLine,
  Document,
  Loading,
  Reading,
  Tickets,
  Warning,
} from '@element-plus/icons-vue'
import {
  learningApi,
  type LearningMemoryConsentPurpose,
  type LearningReport,
  type LearningReportDataSufficiency,
  type LearningReportDifficultyFitStatus,
  type LearningReportMeasurementStatus,
  type LearningReportReviewMemorySummary,
  type MasteryDataScope,
  type MasteryReadResponse,
  type MasteryStatus,
  type Phase4LearningReport,
} from '@/api/learning'
import { useUserStore } from '@/stores/user'
import { redirectToLoginWithCurrentRoute } from '@/utils/auth-redirect'
import { resolveVisualFixture } from '@/utils/visual-fixture'
import ReadAloudControl from '@/components/readaloud/ReadAloudControl.vue'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const report = ref<LearningReport | null>(null)
const loading = ref(false)
const hasRequestError = ref(false)
const mastery = ref<MasteryReadResponse | null>(null)
const masteryScope = ref<MasteryDataScope>('formal')
const masteryLoading = ref(false)
const masteryError = ref('')
const trendChartRef = ref<HTMLDivElement>()
let trendChart: EChartsType | null = null
// 朗读目标容器:包裹报告正文(不含页头控件),供 ReadAloudControl 提取文本。
const reportContent = ref<HTMLElement | null>(null)

const visualFixture = computed(() => resolveVisualFixture(route.query?.__visual))
const usesVisualFixture = computed(() => visualFixture.value === 'learning-report-empty')
const selectedRange = ref(usesVisualFixture.value ? '30' : 'all')

const fixtureKnowledgeItems = [
  'RAG基础概念',
  '文档处理',
  'Embedding',
  '向量检索',
  'Prompt构建',
  '效果评估',
]

const hasAssessmentEvidence = computed(() => {
  const sources = report.value?.data_sources ?? []
  return sources.includes('test_submission') || sources.includes('practice_submission')
})

const hasCompleteEvidence = computed(() => {
  const sources = report.value?.data_sources ?? []
  return Boolean(
    report.value
      && report.value.summary.studied_courses > 0
      && sources.includes('learning_record')
      && hasAssessmentEvidence.value,
  )
})

const phase4Report = computed<Phase4LearningReport | null>(() => {
  const value = report.value
  return value && 'contract_version' in value && value.contract_version === 'phase4.rag.v1'
    ? value
    : null
})
const reviewMemorySummary = computed<LearningReportReviewMemorySummary | null>(
  () => report.value?.review_memory_summary ?? null,
)
const hasTestMeasurement = computed(() => phase4Report.value
  ? phase4Report.value.supporting_data.test_submissions > 0
  : report.value?.data_sources.includes('test_submission') ?? false,
)
const hasPracticeMeasurement = computed(() => phase4Report.value
  ? phase4Report.value.supporting_data.practice_submissions > 0
  : report.value?.data_sources.includes('practice_submission') ?? false,
)
const isDemoMastery = computed(() => mastery.value?.data_scope === 'demo')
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

const overviewMetrics = computed(() => {
  if (!report.value || !hasCompleteEvidence.value) return []

  const hasTestEvidence = report.value.data_sources.includes('test_submission')
  return [
    { label: '已学课程', value: String(report.value.summary.studied_courses) },
    { label: '平均进度', value: `${clampPercent(report.value.summary.average_progress)}%` },
    { label: '平均得分', value: hasTestEvidence ? `${clampPercent(report.value.summary.average_score)}%` : '尚未测量' },
    { label: '学习时长', value: formatMinutes(report.value.summary.total_learning_minutes) },
  ]
})

const masteryItems = computed(() => (
  (report.value?.difficulty_curve ?? []).map((point) => ({
    label: point.stage,
    courseId: point.course_id,
    value: clampPercent(point.learner_ability),
  }))
))

const emptyTrendLabels = computed(() => (
  usesVisualFixture.value
    ? ['05-01', '05-06', '05-11', '05-16', '05-21', '05-26', '05-31']
    : buildRecentDateLabels()
))

onMounted(async () => {
  window.addEventListener('resize', resizeChart)

  if (usesVisualFixture.value) {
    await nextTick()
    renderTrendChart()
    return
  }

  await loadReport()
})

onUnmounted(() => {
  window.removeEventListener('resize', resizeChart)
  trendChart?.dispose()
  trendChart = null
})

async function loadReport() {
  if (!userStore.ensureValidSession()) {
    redirectToLoginWithCurrentRoute(router, route)
    return
  }

  loading.value = true
  hasRequestError.value = false
  const masteryPromise = loadMastery()
  try {
    report.value = await learningApi.getLearningReport()
  } catch {
    report.value = null
    hasRequestError.value = true
  } finally {
    await masteryPromise
    loading.value = false
  }

  await nextTick()
  if (!hasRequestError.value) renderTrendChart()
}

async function selectMasteryScope(scope: MasteryDataScope) {
  if (masteryScope.value === scope && mastery.value?.data_scope === scope) return
  masteryScope.value = scope
  await loadMastery()
}

async function loadMastery() {
  if (typeof learningApi.getLearningMastery !== 'function') return
  masteryLoading.value = true
  masteryError.value = ''
  mastery.value = null
  try {
    mastery.value = await learningApi.getLearningMastery({ data_scope: masteryScope.value })
  } catch (error) {
    masteryError.value = error instanceof Error
      ? `知识点掌握度暂不可用：${error.message}`
      : '知识点掌握度暂不可用；不会自动切换到 Demo 数据。'
  } finally {
    masteryLoading.value = false
  }
}

function renderTrendChart() {
  if (!trendChartRef.value) return

  const isMeasured = hasCompleteEvidence.value && masteryItems.value.length > 0
  if (!usesVisualFixture.value && !isMeasured) {
    trendChart?.dispose()
    trendChart = null
    return
  }

  trendChart = trendChart || echarts.init(trendChartRef.value)
  const xAxisLabels = isMeasured
    ? masteryItems.value.map((item) => item.label)
    : emptyTrendLabels.value

  trendChart.setOption({
    animation: false,
    color: ['#0868ff'],
    grid: { left: 40, right: 35, top: 10, bottom: 31, containLabel: false },
    tooltip: isMeasured ? { trigger: 'axis' } : { show: false },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: xAxisLabels,
      axisTick: { show: false },
      axisLine: { lineStyle: { color: '#bac5d4' } },
      axisLabel: {
        show: isMeasured,
        color: '#75839a',
        fontSize: 12,
        margin: 13,
        interval: 0,
      },
    },
    yAxis: {
      type: 'value',
      min: 0,
      max: isMeasured ? 100 : 1,
      interval: isMeasured ? 20 : 0.2,
      axisTick: { show: false },
      axisLine: { show: false },
      axisLabel: { color: '#75839a', fontSize: 12, margin: 14 },
      splitLine: { lineStyle: { color: '#e5eaf1', type: 'dashed' } },
    },
    series: [{
      type: 'line',
      smooth: true,
      symbolSize: 7,
      showSymbol: isMeasured,
      data: isMeasured ? masteryItems.value.map((item) => item.value) : [],
      lineStyle: { width: 2 },
      areaStyle: isMeasured ? { color: 'rgba(8, 104, 255, 0.08)' } : undefined,
    }],
  }, true)
}

function resizeChart() {
  trendChart?.resize()
}

function clampPercent(value: number) {
  return Math.max(0, Math.min(100, Math.round(Number(value) || 0)))
}

function formatMinutes(minutes: number) {
  const value = Math.max(0, Number(minutes) || 0)
  if (value < 60) return `${value} 分钟`
  const hours = value / 60
  return `${Number.isInteger(hours) ? hours : hours.toFixed(1)} 小时`
}

function getSeverityLabel(severity: string) {
  if (severity === 'high') return '优先加强'
  if (severity === 'medium') return '继续巩固'
  return '保持关注'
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

function formatMasteryAccuracy(value: number | null) {
  if (value === null) return '尚未测量'
  const percentage = value <= 1 ? value * 100 : value
  return `${Number(percentage.toFixed(1))}%`
}

function reviewParameterStatusLabel(value: LearningReportReviewMemorySummary['review']['parameter_status']) {
  return value === 'default_unoptimized' ? 'FSRS 默认未优化参数' : value
}

function memoryConsentLabel(value: LearningMemoryConsentPurpose) {
  return value === 'scene_learning_memory' ? '场景学习记忆' : '跨场景个性化'
}

function getDataSufficiencyLabel(value: LearningReportDataSufficiency) {
  return ({ sufficient: '充分', partial: '部分充分', insufficient: '不足' } as Record<LearningReportDataSufficiency, string>)[value]
}

function getMeasurementStatusLabel(value: LearningReportMeasurementStatus) {
  return ({ measured: '已测量', partially_measured: '部分测量', not_measured: '尚未测量' } as Record<LearningReportMeasurementStatus, string>)[value]
}

function getDifficultyFitLabel(value: LearningReportDifficultyFitStatus) {
  return ({ too_easy: '偏易', matched: '匹配', too_hard: '偏难', not_measured: '尚未测量' } as Record<LearningReportDifficultyFitStatus, string>)[value]
}

function buildRecentDateLabels() {
  const formatter = new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit' })
  return Array.from({ length: 6 }, (_, index) => {
    const date = new Date()
    date.setDate(date.getDate() - (5 - index) * 6)
    return formatter.format(date).replace('/', '-')
  })
}
</script>

<style scoped lang="scss">
.learning-report-page {
  min-height: calc(100vh - var(--app-header-height, 68px));
  color: var(--ea-text-primary);
  background: #fff;
}

.report-page__inner {
  width: min(var(--ea-user-page-max-width), calc(100% - 48px));
  margin: 0 auto;
  padding: 44px 0 57px;
}

.report-heading {
  display: flex;
  min-height: 111px;
  align-items: flex-start;
  justify-content: space-between;
  gap: 32px;
}

.report-heading h1 {
  margin: 0;
  color: #071224;
  font-size: 38px;
  font-weight: 700;
  letter-spacing: -0.5px;
  line-height: 1.28;
}

.report-heading p {
  margin: 5px 0 0;
  color: #71809a;
  font-size: 16px;
  line-height: 1.6;
}

.report-scope {
  display: flex;
  align-items: center;
  gap: 18px;
  margin-top: 33px;
  color: #334057;
  font-size: 14px;
  white-space: nowrap;
}

.report-scope select {
  width: 153px;
  height: 40px;
  padding: 0 14px;
  color: #253249;
  font: inherit;
  border: 1px solid #d8e0ea;
  border-radius: 7px;
  outline: none;
  background: #fff;
}

.report-scope select:disabled {
  color: #536178;
  cursor: default;
  opacity: 1;
  background: #f8fafc;
}

.report-top-grid,
.report-bottom-grid {
  display: grid;
}

.report-top-grid {
  grid-template-columns: 654px minmax(0, 1fr);
  gap: 47px;
}

.report-bottom-grid {
  grid-template-columns: 510px minmax(0, 1fr);
  gap: 36px;
  margin-top: 31px;
}

.report-card {
  min-width: 0;
  border: 1px solid #dfe5ed;
  border-radius: 12px;
  background: #fff;
}

.report-top-grid .report-card {
  height: 328px;
}

.report-bottom-grid .report-card {
  height: 353px;
}

.report-card__heading {
  display: flex;
  height: 27px;
  align-items: center;
  gap: 10px;
}

.report-card__heading .el-icon {
  color: #0868ff;
  font-size: 21px;
}

.report-card__heading h2 {
  margin: 0;
  color: #101a2b;
  font-size: 17px;
  font-weight: 650;
  line-height: 1.5;
}

.report-card--overview,
.report-card--knowledge,
.report-card--reinforce,
.report-card--trend {
  padding: 20px 16px;
}

.report-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  border: 1px solid #dfe5ed;
  border-radius: 11px;
}

.report-empty--overview {
  height: 241px;
  margin-top: 20px;
}

.report-empty--reinforce {
  height: 264px;
  margin-top: 20px;
}

.report-empty--overview,
.report-empty--reinforce {
  justify-content: flex-start;
  padding-top: 45px;
}

.report-empty__icon {
  display: inline-flex;
  width: 56px;
  height: 56px;
  margin-bottom: 13px;
  align-items: center;
  justify-content: center;
  color: #91a0b6;
  font-size: 28px;
  border: 1px solid #d9e1eb;
  border-radius: 50%;
}

.report-empty strong,
.trend-empty strong {
  color: #263248;
  font-size: 15px;
  font-weight: 600;
  line-height: 1.6;
}

.report-empty p,
.trend-empty p {
  margin: 5px 0 0;
  color: #8a97aa;
  font-size: 13px;
  line-height: 1.6;
}

.knowledge-list {
  margin-top: 9px;
}

.knowledge-row {
  display: flex;
  height: 44px;
  align-items: center;
  justify-content: space-between;
  gap: 28px;
  color: #263248;
  font-size: 14px;
  border-bottom: 1px solid #e6ebf1;
}

.knowledge-row:last-child {
  border-bottom: 0;
}

.knowledge-skeleton {
  display: flex;
  width: 150px;
  align-items: center;
  justify-content: flex-end;
  gap: 13px;
}

.knowledge-skeleton i {
  width: 118px;
  height: 9px;
  border-radius: 6px;
  background: #f0f2f6;
}

.knowledge-skeleton b {
  width: 11px;
  height: 11px;
  border-radius: 50%;
  background: #f0f2f6;
}

.mastery-value {
  display: flex;
  width: min(240px, 48%);
  align-items: center;
  gap: 12px;
}

.mastery-value strong {
  width: 42px;
  color: #526079;
  font-size: 13px;
  text-align: right;
}

.mastery-track {
  height: 7px;
  flex: 1;
  overflow: hidden;
  border-radius: 5px;
  background: #edf1f6;
}

.mastery-track i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: #0868ff;
}

.knowledge-empty {
  display: flex;
  height: 245px;
  align-items: center;
  justify-content: center;
  padding: 24px;
  color: #8a97aa;
  font-size: 14px;
  text-align: center;
}

.overview-metrics {
  display: grid;
  height: 241px;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  margin-top: 19px;
}

.overview-metric {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fbfcfe;
}

.overview-metric span {
  color: #78859a;
  font-size: 13px;
}

.overview-metric strong {
  margin-top: 8px;
  color: #0b55d5;
  font-size: 25px;
  line-height: 1.2;
}

.reinforce-list {
  height: 264px;
  margin-top: 20px;
  overflow-y: auto;
}

.reinforce-item {
  padding: 13px 12px;
  border-bottom: 1px solid #e6ebf1;
}

.reinforce-item:first-child {
  padding-top: 5px;
}

.reinforce-item > div {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.reinforce-item strong {
  color: #19253a;
  font-size: 14px;
}

.reinforce-item span {
  padding: 2px 8px;
  color: #0b61e7;
  font-size: 12px;
  border-radius: 10px;
  background: #edf5ff;
}

.reinforce-item p {
  margin: 6px 0 0;
  color: #75839a;
  font-size: 13px;
  line-height: 1.6;
}

.trend-chart-wrap {
  position: relative;
  height: 274px;
  margin: 16px 0 0;
}

.trend-chart {
  width: 100%;
  height: 100%;
}

.trend-empty {
  position: absolute;
  inset: 38px 36px 34px 50px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  transform: translateY(-13px);
  pointer-events: none;
}

.trend-empty .report-empty__icon {
  margin-bottom: 11px;
}

.trend-date-labels {
  position: absolute;
  right: 23px;
  bottom: -1px;
  left: 53px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: #75839a;
  font-size: 12px;
  line-height: 18px;
  pointer-events: none;
}

.report-request-state {
  display: flex;
  min-height: 681px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: #66758d;
  text-align: center;
  border: 1px solid #dfe5ed;
  border-radius: 12px;
}

.report-request-state__icon {
  margin-bottom: 14px;
  color: #0868ff;
  font-size: 36px;
}

.report-request-state strong {
  color: #182439;
  font-size: 18px;
}

.report-request-state p {
  margin: 8px 0 20px;
  font-size: 14px;
}

.report-request-state button {
  min-width: 116px;
  height: 42px;
  color: #fff;
  font-size: 14px;
  border: 0;
  border-radius: 6px;
  cursor: pointer;
  background: #0868ff;
}

.report-evidence {
  margin-top: 24px;
  padding: 24px;
  border: 1px solid #dfe5ed;
  border-radius: 12px;
  background: #fff;
}

.report-evidence__heading h2,
.report-contract-card h3,
.strict-report-grid h4 {
  margin: 0;
  color: #182439;
  font-weight: 600;
}

.report-evidence__heading h2 { font-size: 20px; }
.report-contract-card h3 { font-size: 17px; }
.strict-report-grid h4 { font-size: 15px; }

.report-evidence__heading p,
.report-contract-card__header p,
.report-contract-card__muted {
  margin: 6px 0 0;
  color: #71809a;
  font-size: 13px;
  line-height: 1.65;
}

.report-evidence__metrics,
.report-mastery-summary,
.report-review-summary,
.strict-report-summary {
  display: grid;
  gap: 10px;
}

.report-evidence__metrics {
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin-top: 18px;
}

.report-evidence__metrics > div,
.report-mastery-summary > div,
.report-review-summary > div,
.strict-report-summary > div {
  display: grid;
  gap: 7px;
  padding: 13px;
  border: 1px solid #e1e7ef;
  border-radius: 8px;
  background: #f8fafc;
}

.report-evidence__metrics span,
.report-mastery-summary span,
.report-review-summary span,
.strict-report-summary span {
  color: #71809a;
  font-size: 12px;
}

.report-evidence__metrics strong,
.report-mastery-summary strong,
.report-review-summary strong,
.strict-report-summary strong {
  color: #182439;
  font-size: 18px;
}

.report-contract-card {
  margin-top: 18px;
  padding: 18px;
  border: 1px solid #e1e7ef;
  border-radius: 9px;
}

.report-contract-card__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 20px;
}

.mastery-scope-switch {
  display: inline-flex;
  flex-shrink: 0;
  padding: 3px;
  border: 1px solid #dce4ee;
  border-radius: 7px;
  background: #f8fafc;
}

.mastery-scope-switch button {
  padding: 7px 11px;
  color: #5f6f87;
  font-size: 12px;
  border-radius: 5px;
}

.mastery-scope-switch button.is-active {
  color: #0868ff;
  background: #fff;
  box-shadow: 0 1px 4px rgba(20, 50, 90, 0.08);
}

.report-contract-card__notice,
.report-contract-card__demo {
  margin: 14px 0 0;
  padding: 10px 12px;
  color: #9a3412;
  font-size: 13px;
  line-height: 1.6;
  border: 1px solid #fed7aa;
  border-radius: 7px;
  background: #fff7ed;
}

.report-contract-card__demo {
  color: #075985;
  border-color: #bae6fd;
  background: #f0f9ff;
}

.report-mastery-summary {
  grid-template-columns: repeat(5, minmax(0, 1fr));
  margin-top: 14px;
}

.report-mastery-items {
  display: grid;
  gap: 10px;
  margin-top: 14px;
}

.report-mastery-items article {
  padding: 13px;
  border: 1px solid #e1e7ef;
  border-radius: 8px;
  background: #fbfdff;
}

.report-mastery-items article header,
.report-mastery-items article > div,
.report-review-details {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 16px;
}

.report-mastery-items article header { justify-content: space-between; }
.report-mastery-items article header span { color: #0868ff; font-size: 12px; }
.report-mastery-items article > div { margin-top: 9px; color: #71809a; font-size: 12px; }
.report-mastery-items article p { margin: 8px 0 0; color: #536178; font-size: 13px; line-height: 1.6; }

.report-contract-card__weak-points {
  margin: 14px 0 0;
  color: #9a3412;
  font-size: 13px;
}

.report-review-summary {
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin-top: 14px;
}

.report-review-details {
  margin-top: 13px;
  color: #536178;
  font-size: 12px;
}

.report-review-details span {
  padding: 5px 8px;
  border-radius: 5px;
  background: #f1f5f9;
}

.strict-report-summary {
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin-top: 14px;
}

.strict-report-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-top: 14px;
}

.strict-report-grid > section {
  padding: 14px;
  border: 1px solid #e1e7ef;
  border-radius: 8px;
  background: #fbfdff;
}

.strict-report-grid article,
.strict-report-grid p,
.strict-report-grid ul {
  margin: 9px 0 0;
  color: #536178;
  font-size: 13px;
  line-height: 1.65;
}

.strict-report-grid ul { padding-left: 20px; }

@media (max-width: 1240px) {
  .report-top-grid {
    grid-template-columns: minmax(0, 0.9fr) minmax(0, 1.1fr);
    gap: 24px;
  }

  .report-bottom-grid {
    grid-template-columns: minmax(0, 0.65fr) minmax(0, 1.35fr);
    gap: 24px;
  }
}

@media (max-width: 900px) {
  .report-page__inner {
    width: min(100% - 32px, 680px);
    padding: 30px 0 40px;
  }

  .report-heading {
    min-height: auto;
    flex-direction: column;
    gap: 16px;
    margin-bottom: 26px;
  }

  .report-scope {
    align-self: stretch;
    justify-content: space-between;
    margin-top: 0;
  }

  .report-top-grid,
  .report-bottom-grid,
  .report-evidence__metrics,
  .report-mastery-summary,
  .report-review-summary,
  .strict-report-summary,
  .strict-report-grid {
    grid-template-columns: 1fr;
    gap: 20px;
  }

  .report-contract-card__header {
    flex-direction: column;
  }

  .report-bottom-grid {
    margin-top: 20px;
  }

  .report-top-grid .report-card,
  .report-bottom-grid .report-card {
    height: auto;
    min-height: 328px;
  }

  .report-card--trend {
    min-height: 353px !important;
  }
}

@media (max-width: 540px) {
  .report-heading h1 {
    font-size: 32px;
  }

  .overview-metrics {
    grid-template-columns: 1fr;
    height: auto;
  }

  .overview-metric {
    min-height: 92px;
  }

  .knowledge-row {
    gap: 12px;
  }

  .knowledge-skeleton {
    width: 110px;
  }

  .knowledge-skeleton i {
    width: 82px;
  }

  .trend-chart-wrap {
    margin-right: 0;
    margin-left: 0;
  }
}
</style>
