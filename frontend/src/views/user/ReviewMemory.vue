<template>
  <main class="review-memory-page" aria-labelledby="review-memory-title">
    <PageHeader
      title="复习与记忆"
      subtitle="复习时间由后端 FSRS 投影决定；学习记忆只显示经同意、可追溯的派生事实。"
    >
      <template #actions>
        <ActionButton type="ghost" :icon="Refresh" :loading="loading" @click="refreshProjection">
          刷新时点
        </ActionButton>
      </template>
    </PageHeader>

    <section class="scope-ledger" aria-label="数据作用域与运行状态">
      <div class="scope-ledger__lead">
        <span class="scope-ledger__eyebrow">AUDIT VIEW / {{ runtimeLabel }}</span>
        <strong id="review-memory-title">{{ scopeTitle }}</strong>
        <p>{{ scopeDescription }}</p>
      </div>
      <div class="scope-ledger__controls">
        <label class="scope-picker__label" for="review-memory-scope">数据作用域</label>
        <el-radio-group
          id="review-memory-scope"
          v-model="dataScope"
          class="scope-picker"
          aria-label="选择正式或演示数据作用域"
        >
          <el-radio-button label="formal">Formal</el-radio-button>
          <el-radio-button label="demo">Demo</el-radio-button>
        </el-radio-group>
        <StatusTag :label="runtimeLabel" :type="isMockRuntime ? 'warning' : dataScope === 'formal' ? 'info' : 'success'" dot />
      </div>
    </section>

    <div v-if="errorMessage" class="review-memory-alert" role="alert">
      <el-icon><WarningFilled /></el-icon>
      <span>{{ errorMessage }}</span>
      <button type="button" class="review-memory-alert__retry" @click="refreshProjection">重新加载</button>
    </div>
    <p v-if="activityMessage" class="sr-status" role="status" aria-live="polite">{{ activityMessage }}</p>

    <section v-if="loading && !reviewQueue && !memory" class="review-memory-loading" aria-label="正在加载复习与记忆投影">
      <el-skeleton :rows="10" animated />
    </section>

    <template v-else>
      <section class="ledger-stats" aria-label="调度与记忆摘要">
        <article class="ledger-stat ledger-stat--overdue">
          <span>逾期</span><strong>{{ reviewQueue?.summary.overdue ?? 0 }}</strong><small>超过到期 24 小时</small>
        </article>
        <article class="ledger-stat ledger-stat--due">
          <span>到期</span><strong>{{ reviewQueue?.summary.due ?? 0 }}</strong><small>到期后 24 小时内</small>
        </article>
        <article class="ledger-stat ledger-stat--upcoming">
          <span>待到期</span><strong>{{ reviewQueue?.summary.upcoming ?? 0 }}</strong><small>以 UTC 计算</small>
        </article>
        <article class="ledger-stat ledger-stat--memory">
          <span>活动记忆</span><strong>{{ activeFactCount }}</strong><small>L2 / L3 派生事实</small>
        </article>
      </section>

      <section class="review-memory-grid">
        <section class="review-rail" aria-labelledby="review-rail-title">
          <ContentCard class="review-rail__card">
            <template #header>
              <div class="rail-card-title">
                <div>
                  <span class="rail-card-title__kicker">TIME RAIL</span>
                  <h2 id="review-rail-title">复习时间轨</h2>
                </div>
                <StatusTag
                  :label="reviewQueue?.parameter_set.optimization_status ?? '等待参数集'"
                  type="info"
                  size="sm"
                />
              </div>
            </template>

            <div v-if="reviewQueue" class="parameter-strip" aria-label="FSRS 参数信息">
              <span><b>{{ reviewQueue.parameter_set.algorithm_version }}</b></span>
              <span>保留率 {{ percent(reviewQueue.parameter_set.desired_retention) }}</span>
              <span>Fuzz：关闭</span>
              <span>权威时区：{{ reviewQueue.timezone_name }}</span>
            </div>

            <EmptyState
              v-if="reviewQueue && !reviewQueue.items.length"
              compact
              :title="dataScope === 'formal' ? '暂无正式复习卡片' : '暂无演示复习卡片'"
              :description="dataScope === 'formal'
                ? '正式作用域没有合格且来源有效的到期卡片；页面不会回退到演示数据。'
                : '当前演示作用域没有可展示的复习卡片。'"
            />

            <div v-else class="review-timeline">
              <section
                v-for="group in reviewGroups"
                :key="group.key"
                class="review-timeline__group"
                :class="`review-timeline__group--${group.key}`"
                :aria-labelledby="`review-group-${group.key}`"
              >
                <div class="timeline-group-head">
                  <span class="timeline-marker" aria-hidden="true" />
                  <h3 :id="`review-group-${group.key}`">{{ group.label }}</h3>
                  <span>{{ group.items.length }}</span>
                </div>
                <p class="timeline-group-note">{{ group.description }}</p>
                <div v-if="group.items.length" class="timeline-group-list">
                  <button
                    v-for="item in group.items"
                    :key="item.card_id"
                    type="button"
                    class="review-card"
                    :class="{ 'review-card--selected': selectedCardId === item.card_id, 'review-card--blocked': item.state === 'blocked' }"
                    :aria-pressed="selectedCardId === item.card_id"
                    :aria-label="`${item.knowledge_point_label}，${group.label}`"
                    @click="selectCard(item.card_id)"
                  >
                    <span class="review-card__main">
                      <b>{{ item.knowledge_point_label }}</b>
                      <small>课程 #{{ item.course_id }} · {{ item.fsrs_state }}</small>
                    </span>
                    <span class="review-card__metrics">
                      <span v-if="item.retrievability !== null">R {{ percent(item.retrievability) }}</span>
                      <span>{{ formatShanghai(item.next_due_at) }}</span>
                    </span>
                    <StatusTag :label="item.source_status === 'eligible' ? '来源有效' : '来源阻塞'" :type="item.source_status === 'eligible' ? 'success' : 'danger'" size="sm" />
                  </button>
                </div>
                <p v-else class="timeline-empty">此区间没有卡片。</p>
              </section>
            </div>
          </ContentCard>

          <ContentCard v-if="selectedCard" class="review-detail" aria-live="polite">
            <template #header>
              <div class="rail-card-title">
                <div>
                  <span class="rail-card-title__kicker">CARD DETAIL</span>
                  <h2>{{ selectedCard.knowledge_point_label }}</h2>
                </div>
                <StatusTag :label="stateLabel(selectedCard.state)" :type="reviewStateTone(selectedCard.state)" />
              </div>
            </template>

            <div class="card-detail-grid">
              <div><span>D</span><strong>{{ numberOrDash(selectedCard.difficulty) }}</strong></div>
              <div><span>S</span><strong>{{ numberOrDash(selectedCard.stability) }}</strong></div>
              <div><span>R</span><strong>{{ selectedCard.retrievability === null ? '—' : percent(selectedCard.retrievability) }}</strong></div>
              <div><span>下次到期</span><strong>{{ formatShanghai(selectedCard.next_due_at) }}</strong></div>
            </div>
            <p class="source-reason"><el-icon><Connection /></el-icon>{{ sourceReasonLabel(selectedCard.source_reason_code) }}</p>

            <ActionButton
              v-if="selectedCard.source_status === 'eligible' && !activeSession"
              type="primary"
              :icon="Clock"
              :loading="sessionLoading"
              @click="startReview(selectedCard.card_id)"
            >
              开始 30 分钟复习
            </ActionButton>
            <p v-else-if="selectedCard.source_status !== 'eligible'" class="blocked-note">
              此卡片的来源不再有效，已停止调度且不会静默换题。
            </p>

            <section v-if="activeSession" class="session-panel" aria-labelledby="review-session-title">
              <div class="session-panel__head">
                <span class="session-panel__eyebrow">SERVER SESSION</span>
                <strong id="review-session-title">{{ activeSession.prompt.knowledge_point_label }}</strong>
                <span>{{ activeSession.attempt_count }}/2 次作答 · 截止 {{ formatShanghai(activeSession.expires_at) }}</span>
              </div>
              <p class="session-panel__question">{{ activeSession.prompt.question }}</p>
              <el-radio-group
                v-if="activeSession.prompt.options.length"
                v-model="answerValue"
                class="session-options"
                aria-label="复习题目选项"
              >
                <el-radio
                  v-for="(option, index) in activeSession.prompt.options"
                  :key="optionKey(option, index)"
                  :label="optionValue(option, index)"
                  border
                >
                  {{ optionLabel(option, index) }}
                </el-radio>
              </el-radio-group>
              <el-input
                v-else
                v-model="answerValue"
                type="textarea"
                :rows="3"
                maxlength="2000"
                show-word-limit
                aria-label="输入复习答案"
                placeholder="输入答案；客户端不计算正确率。"
              />

              <div v-if="hintText" class="session-hint" role="status">
                <el-icon><Document /></el-icon><span>{{ hintText }}</span>
              </div>
              <div v-if="lastAttempt" class="session-outcome" role="status">
                <StatusTag :label="lastAttempt.rating ?? (lastAttempt.retry_available ? '可重试' : '已记录')" :type="lastAttempt.rating === 'Again' ? 'danger' : lastAttempt.rating === 'Hard' ? 'warning' : 'success'" />
                <span>{{ ratingReasonLabel(lastAttempt.rating_reason_code) }}</span>
                <small v-if="lastAttempt.next_due_at">下次到期：{{ formatShanghai(lastAttempt.next_due_at) }}</small>
              </div>

              <label class="easy-choice">
                <el-checkbox v-model="markEasy" :disabled="activeSession.attempt_count > 0 || activeSession.hint_used">首次无提示正确，选择“轻松”</el-checkbox>
              </label>
              <div class="session-actions">
                <ActionButton type="ghost" :icon="Document" :loading="hintLoading" :disabled="activeSession.hint_used" @click="requestHint">
                  显示安全提示
                </ActionButton>
                <ActionButton type="ghost" :disabled="attemptLoading" @click="submitAttempt(true)">主动放弃</ActionButton>
                <ActionButton type="primary" :icon="Check" :loading="attemptLoading" @click="submitAttempt(false)">提交作答</ActionButton>
              </div>
            </section>
          </ContentCard>
        </section>

        <section class="memory-rail" aria-labelledby="memory-rail-title">
          <ContentCard class="memory-rail__card">
            <template #header>
              <div class="rail-card-title">
                <div>
                  <span class="rail-card-title__kicker">EVIDENCE RAIL</span>
                  <h2 id="memory-rail-title">证据来源轨</h2>
                </div>
                <StatusTag :label="`${memory?.conflicts.length ?? 0} 项冲突`" :type="memory?.conflicts.length ? 'warning' : 'success'" size="sm" />
              </div>
            </template>

            <p class="memory-rule">L1 只作为证据引用；L2 需场景记忆同意，L3 还需跨场景个性化同意且至少有两个独立场景。</p>

            <div class="consent-grid" aria-label="学习记忆同意控制">
              <article v-for="purpose in consentPurposes" :key="purpose.key" class="consent-item">
                <div>
                  <b>{{ purpose.title }}</b>
                  <p>{{ purpose.description }}</p>
                </div>
                <el-switch
                  :model-value="hasActiveConsent(purpose.key)"
                  :loading="consentSaving === purpose.key"
                  :aria-label="`${purpose.title}同意`"
                  @update:model-value="changeConsent(purpose.key, Boolean($event))"
                />
              </article>
            </div>

            <div v-if="confirmForget" class="forget-confirm" role="alert">
              <strong>确认清除派生学习记忆？</strong>
              <p>这会撤回同意并清除 L2/L3 派生事实；原始课程、测评学习记录和法定审计记录不会被删除。</p>
              <div><ActionButton type="ghost" size="sm" @click="confirmForget = false">取消</ActionButton><ActionButton type="danger" size="sm" :loading="forgetting" @click="forgetAll">确认清除</ActionButton></div>
            </div>
            <ActionButton v-else type="ghost" :icon="WarningFilled" @click="confirmForget = true">清除学习记忆</ActionButton>

            <EmptyState
              v-if="memory && !memory.facts.length"
              compact
              :title="dataScope === 'formal' ? '暂无正式学习记忆' : '暂无活动派生记忆'"
              :description="dataScope === 'formal'
                ? '正式作用域未返回可用事实；不会读取或展示演示记忆。'
                : '同意、保留期或来源条件尚未形成可显示的 L2/L3 事实。'"
            />

            <div v-else class="evidence-layers">
              <section v-for="layer in memoryLayers" :key="layer.key" class="evidence-layer" :class="`evidence-layer--${layer.key.toLowerCase()}`">
                <div class="evidence-layer__head">
                  <span>{{ layer.key }}</span><div><h3>{{ layer.title }}</h3><p>{{ layer.description }}</p></div>
                </div>
                <article v-for="fact in factsByLayer[layer.key]" :key="fact.id" class="memory-fact" :class="{ 'memory-fact--conflicted': isFactConflicted(fact.id) }">
                  <div class="memory-fact__head">
                    <div><b>{{ fact.fact_key }}</b><small>{{ fact.scene_kind ?? '跨场景' }} · {{ fact.course_id === null ? '跨课程' : `课程 #${fact.course_id}` }}</small></div>
                    <StatusTag :label="provenanceLabel(fact.provenance_type)" :type="provenanceTone(fact.provenance_type)" size="sm" />
                  </div>
                  <p class="memory-fact__value">{{ valueCodeLabel(fact.value_code) }}</p>
                  <p v-if="isFactConflicted(fact.id)" class="memory-fact__conflict"><el-icon><WarningFilled /></el-icon>同级证据存在冲突，已停止用于推荐。</p>
                  <dl class="memory-fact__dates"><div><dt>观察于</dt><dd>{{ formatShanghai(fact.observed_at) }}</dd></div><div><dt>有效至</dt><dd>{{ formatShanghai(fact.expires_at) }}</dd></div></dl>
                  <ol class="evidence-chain" :aria-label="`${fact.fact_key} 的证据链`">
                    <li v-for="reference in fact.evidence" :key="`${reference.source_kind}-${reference.source_id}-${reference.role}`">
                      <span>{{ evidenceLayerLabel(reference) }}</span><b>{{ evidenceSourceLabel(reference) }}</b><small>{{ reference.role }}</small>
                    </li>
                  </ol>
                  <div class="memory-fact__actions">
                    <ActionButton type="ghost" size="sm" :icon="EditPen" @click="openCorrection(fact)">更正</ActionButton>
                    <ActionButton type="ghost" size="sm" @click="withdrawFact(fact.id)">撤销</ActionButton>
                  </div>
                  <div v-if="correctingFactId === fact.id" class="correction-form">
                    <label :for="`fact-correction-${fact.id}`">更正后的安全语义代码</label>
                    <el-input :id="`fact-correction-${fact.id}`" v-model="correctionValue" maxlength="160" placeholder="例如：prefer_short_review" />
                    <p>更正会创建新的 <code>user_confirmed</code> 事实并保留被替代关系，不覆盖旧证据。</p>
                    <div><ActionButton type="ghost" size="sm" @click="closeCorrection">取消</ActionButton><ActionButton type="primary" size="sm" :loading="factActionLoading" @click="correctFact(fact.id)">提交更正</ActionButton></div>
                  </div>
                </article>
                <p v-if="!factsByLayer[layer.key].length" class="layer-empty">当前层没有活动事实。</p>
              </section>
            </div>

            <div v-if="memory" class="memory-footer">
              <span>过期 {{ memory.expired_fact_count }} 项</span><span>已失效 {{ memory.invalidated_fact_count }} 项</span><span>投影：{{ memory.algorithm_version }}</span>
            </div>
          </ContentCard>
        </section>
      </section>
    </template>
  </main>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Check, Clock, Connection, Document, EditPen, Refresh, WarningFilled } from '@element-plus/icons-vue'
import { ActionButton, ContentCard, EmptyState, PageHeader, StatusTag } from '@/components/common'
import { isMockEnabled } from '@/api/mock-switch'
import {
  learningApi,
  type LearningMemoryConsentPurpose,
  type LearningMemoryFact,
  type LearningMemoryLayer,
  type LearningMemoryProvenanceType,
  type LearningMemoryReadResponse,
  type ReviewAttemptResult,
  type ReviewMemoryDataScope,
  type ReviewQueueResponse,
  type ReviewQueueStatus,
  type ReviewSession,
} from '@/api/learning'
import type { StatusType } from '@/types/common'

const dataScope = ref<ReviewMemoryDataScope>('formal')
const asOf = ref(new Date().toISOString())
const reviewQueue = ref<ReviewQueueResponse | null>(null)
const memory = ref<LearningMemoryReadResponse | null>(null)
const loading = ref(false)
const errorMessage = ref('')
const activityMessage = ref('')
const selectedCardId = ref<number | null>(null)
const activeSession = ref<ReviewSession | null>(null)
const lastAttempt = ref<ReviewAttemptResult | null>(null)
const answerValue = ref('')
const markEasy = ref(false)
const hintText = ref('')
const sessionLoading = ref(false)
const hintLoading = ref(false)
const attemptLoading = ref(false)
const consentSaving = ref<LearningMemoryConsentPurpose | null>(null)
const correctingFactId = ref<number | null>(null)
const correctionValue = ref('')
const factActionLoading = ref(false)
const confirmForget = ref(false)
const forgetting = ref(false)

const isMockRuntime = computed(() => isMockEnabled('learning'))
const runtimeLabel = computed(() => isMockRuntime.value ? `Mock · ${dataScope.value === 'formal' ? 'Formal' : 'Demo'}` : dataScope.value === 'formal' ? 'Formal' : 'Demo')
const scopeTitle = computed(() => dataScope.value === 'formal' ? '正式学习证据视图' : '演示学习证据视图')
const scopeDescription = computed(() => dataScope.value === 'formal'
  ? '只读取当前用户的正式投影。若没有正式数据，保持为空，不以演示结果补位。'
  : '演示数据是隔离的固定样例，仅用于说明调度与证据链的展示方式。')
const selectedCard = computed(() => reviewQueue.value?.items.find((item) => item.card_id === selectedCardId.value) ?? null)
const activeFactCount = computed(() => memory.value?.facts.length ?? 0)
const conflictFactIds = computed(() => new Set(memory.value?.conflicts.flatMap((conflict) => [conflict.left_fact_id, conflict.right_fact_id]) ?? []))

const reviewGroups = computed(() => {
  const items = reviewQueue.value?.items ?? []
  return [
    { key: 'overdue' as const, label: '逾期', description: '超过到期 24 小时，优先处理。', items: items.filter((item) => item.state === 'overdue') },
    { key: 'due' as const, label: '到期', description: '到期后 24 小时内，适合现在复习。', items: items.filter((item) => item.state === 'due') },
    { key: 'upcoming' as const, label: '待到期', description: '尚未到期，提前浏览不会改变调度。', items: items.filter((item) => item.state === 'upcoming') },
    { key: 'blocked' as const, label: '来源阻塞', description: '来源漂移或资格失效，系统不会静默换题。', items: items.filter((item) => item.state === 'blocked') },
  ]
})

const consentPurposes: Array<{ key: LearningMemoryConsentPurpose; title: string; description: string }> = [
  { key: 'scene_learning_memory', title: '场景学习记忆', description: '允许按课程、测评、复习或反馈场景生成 L2 派生事实。' },
  { key: 'cross_scene_personalization', title: '跨场景个性化', description: '允许在两个独立有效场景闭合后生成 L3 事实。' },
]
const memoryLayers: Array<{ key: LearningMemoryLayer; title: string; description: string }> = [
  { key: 'L2', title: '场景事实', description: '课程、测评、复习或反馈的最小派生事实。' },
  { key: 'L3', title: '跨场景事实', description: '至少两个独立且无冲突的 L2 场景共同支持。' },
]
const factsByLayer = computed<Record<LearningMemoryLayer, LearningMemoryFact[]>>(() => ({
  L2: (memory.value?.facts ?? []).filter((fact) => fact.layer === 'L2'),
  L3: (memory.value?.facts ?? []).filter((fact) => fact.layer === 'L3'),
}))

watch(dataScope, () => {
  selectedCardId.value = null
  activeSession.value = null
  lastAttempt.value = null
  hintText.value = ''
  void refreshProjection()
})

onMounted(() => void refreshProjection())

async function refreshProjection() {
  loading.value = true
  errorMessage.value = ''
  asOf.value = new Date().toISOString()
  try {
    const [queue, memoryRead] = await Promise.all([
      learningApi.getReviewQueue({ data_scope: dataScope.value, as_of: asOf.value }),
      learningApi.getLearningMemory({ data_scope: dataScope.value, as_of: asOf.value }),
    ])
    reviewQueue.value = queue
    memory.value = memoryRead
    if (!queue.items.some((item) => item.card_id === selectedCardId.value)) {
      selectedCardId.value = queue.items[0]?.card_id ?? null
    }
  } catch (error) {
    reviewQueue.value = null
    memory.value = null
    errorMessage.value = error instanceof Error ? error.message : '复习与记忆投影加载失败，请稍后重试。'
  } finally {
    loading.value = false
  }
}

function selectCard(cardId: number) {
  selectedCardId.value = cardId
  lastAttempt.value = null
  hintText.value = ''
}

async function startReview(cardId: number) {
  sessionLoading.value = true
  activityMessage.value = ''
  try {
    const session = await learningApi.createReviewSession(cardId, { client_request_id: requestKey('review-session') })
    activeSession.value = session
    answerValue.value = ''
    markEasy.value = false
    hintText.value = ''
    lastAttempt.value = null
    activityMessage.value = '服务器已创建或恢复复习会话。'
  } catch (error) {
    activityMessage.value = error instanceof Error ? error.message : '无法创建复习会话。'
  } finally {
    sessionLoading.value = false
  }
}

async function requestHint() {
  if (!activeSession.value) return
  hintLoading.value = true
  try {
    const result = await learningApi.requestReviewHint(activeSession.value.session_id)
    hintText.value = result.explanation ?? '该题没有可展示的安全解释。'
    activeSession.value = { ...activeSession.value, hint_used: true }
    markEasy.value = false
    activityMessage.value = `已记录提示使用；还可作答 ${result.remaining_attempts} 次。`
  } catch (error) {
    activityMessage.value = error instanceof Error ? error.message : '提示加载失败。'
  } finally {
    hintLoading.value = false
  }
}

async function submitAttempt(giveUp: boolean) {
  const session = activeSession.value
  if (!session) return
  if (!giveUp && !answerValue.value.trim()) {
    activityMessage.value = '请先选择或输入答案；正确率只由服务器判定。'
    return
  }
  attemptLoading.value = true
  try {
    const result = await learningApi.submitReviewAttempt(session.session_id, {
      answer: giveUp ? undefined : answerValue.value.trim(),
      give_up: giveUp,
      easy: giveUp ? false : markEasy.value,
      client_request_id: requestKey('review-attempt'),
    })
    lastAttempt.value = result
    activeSession.value = { ...session, status: result.status, attempt_count: result.attempt_count }
    if (result.retry_available) {
      answerValue.value = ''
      markEasy.value = false
      activityMessage.value = '服务器已记录本次作答；还可重试一次。'
    } else {
      activeSession.value = null
      answerValue.value = ''
      markEasy.value = false
      activityMessage.value = '服务器已完成评分与调度；正在刷新派生队列。'
      await refreshProjection()
    }
  } catch (error) {
    activityMessage.value = error instanceof Error ? error.message : '复习作答提交失败。'
  } finally {
    attemptLoading.value = false
  }
}

function hasActiveConsent(purpose: LearningMemoryConsentPurpose) {
  return memory.value?.consents.find((consent) => consent.purpose === purpose)?.active ?? false
}

async function changeConsent(purpose: LearningMemoryConsentPurpose, grant: boolean) {
  consentSaving.value = purpose
  try {
    const result = await learningApi.updateLearningMemoryConsent(purpose, dataScope.value, {
      action: grant ? 'grant' : 'withdraw',
      client_request_id: requestKey('memory-consent'),
    })
    activityMessage.value = result.active ? '同意已记录，正在重建派生视图。' : '同意已撤回，事实已退出活动视图与推荐。'
    await refreshProjection()
  } catch (error) {
    activityMessage.value = error instanceof Error ? error.message : '同意设置失败。'
  } finally {
    consentSaving.value = null
  }
}

function openCorrection(fact: LearningMemoryFact) {
  correctingFactId.value = fact.id
  correctionValue.value = fact.value_code
}

function closeCorrection() {
  correctingFactId.value = null
  correctionValue.value = ''
}

async function correctFact(factId: number) {
  if (!correctionValue.value.trim()) {
    activityMessage.value = '请填写安全语义代码后再更正。'
    return
  }
  factActionLoading.value = true
  try {
    await learningApi.actOnLearningMemoryFact(factId, {
      action: 'correct',
      value: correctionValue.value.trim(),
      client_request_id: requestKey('memory-correct'),
    })
    closeCorrection()
    activityMessage.value = '已创建 user_confirmed 更正事实，原事实保留替代关系。'
    await refreshProjection()
  } catch (error) {
    activityMessage.value = error instanceof Error ? error.message : '学习记忆更正失败。'
  } finally {
    factActionLoading.value = false
  }
}

async function withdrawFact(factId: number) {
  factActionLoading.value = true
  try {
    await learningApi.actOnLearningMemoryFact(factId, {
      action: 'withdraw',
      client_request_id: requestKey('memory-withdraw'),
    })
    activityMessage.value = '事实已撤销，并已从活动投影中移除。'
    await refreshProjection()
  } catch (error) {
    activityMessage.value = error instanceof Error ? error.message : '学习记忆撤销失败。'
  } finally {
    factActionLoading.value = false
  }
}

async function forgetAll() {
  forgetting.value = true
  try {
    const result = await learningApi.forgetLearningMemory(dataScope.value, {
      action: 'forget_all',
      client_request_id: requestKey('memory-forget'),
    })
    confirmForget.value = false
    activityMessage.value = result.original_learning_records_deleted
      ? '清除操作失败：不应删除原始学习记录。'
      : '已清除 L2/L3 派生学习记忆并撤回同意；原始学习记录未被删除。'
    await refreshProjection()
  } catch (error) {
    activityMessage.value = error instanceof Error ? error.message : '清除学习记忆失败。'
  } finally {
    forgetting.value = false
  }
}

function requestKey(prefix: string) {
  const suffix = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2)}`
  return `${prefix}-${suffix}`
}

function formatShanghai(value: string | null) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.valueOf())) return value
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', dateStyle: 'medium', timeStyle: 'short', hour12: false,
  }).format(date)
}

function percent(value: number) { return `${Math.round(value * 100)}%` }
function numberOrDash(value: number | null) { return value === null ? '—' : value.toFixed(2) }
function stateLabel(state: ReviewQueueStatus) { return ({ overdue: '逾期', due: '到期', upcoming: '待到期', blocked: '来源阻塞' })[state] }
function reviewStateTone(state: ReviewQueueStatus): StatusType { return state === 'overdue' ? 'danger' : state === 'due' ? 'warning' : state === 'blocked' ? 'danger' : 'info' }
function sourceReasonLabel(code: string) {
  const labels: Record<string, string> = {
    eligible_current: '题目映射、审核状态与来源合同均仍有效。',
    source_missing: '原始题目、映射或知识点已不存在，卡片已阻塞。',
    source_scope_mismatch: '题目、映射或知识点的数据作用域不一致，卡片已阻塞。',
    source_contract_drift: '题目、参考答案或判分合同已漂移，卡片已阻塞且不会静默换题。',
    grading_not_deterministic: '题目无法确定性判分，不能进入复习调度。',
    mapping_review_required: '知识点映射尚未通过审核，卡片已阻塞。',
    source_lineage_ineligible: '来源链不满足当前资格要求，卡片已阻塞。',
    formal_gate_blocked: '正式证据门禁尚未满足，卡片已阻塞。',
  }
  labels.knowledge_point_retired = '知识点已退役，复习卡已停止调度。'
  return labels[code] ?? `来源状态：${code}`
}
function ratingReasonLabel(code: string) {
  const labels: Record<string, string> = {
    retry_available: '本次作答错误，可在有效会话内再试一次。',
    terminal_incorrect_or_give_up: '最终错误或主动放弃，按 Again 进入短期复习。',
    correct_with_hint_or_retry: '使用提示或发生重试后正确，按 Hard 调度。',
    first_correct_without_hint: '首次无提示正确，按 Good 调度。',
    first_correct_without_hint_easy_selected: '首次无提示正确且明确选择“轻松”，按 Easy 调度。',
  }
  return labels[code] ?? `评分原因：${code}`
}
// The backend scores choice questions against the option text/value when the
// stored answer is its label.  Submit that canonical answer value, never the
// incidental array index or a client-only option id.
function optionValue(option: Record<string, unknown>, index: number) { return String(option.text ?? option.value ?? option.label ?? option.id ?? option.key ?? index) }
function optionKey(option: Record<string, unknown>, index: number) { return `${optionValue(option, index)}-${index}` }
function optionLabel(option: Record<string, unknown>, index: number) { return String(option.label ?? option.text ?? option.content ?? option.value ?? `选项 ${index + 1}`) }
function isFactConflicted(factId: number) { return conflictFactIds.value.has(factId) }
function provenanceLabel(type: LearningMemoryProvenanceType) { return ({ observed: '已观察', rule_derived: '规则派生', llm_inferred: 'LLM 推断', user_confirmed: '用户确认' })[type] }
function provenanceTone(type: LearningMemoryProvenanceType): StatusType { return type === 'user_confirmed' ? 'success' : type === 'llm_inferred' ? 'warning' : type === 'rule_derived' ? 'info' : 'default' }
function valueCodeLabel(code: string) { return ({ needs_spaced_review: '需要间隔复习', needs_source_attribution_review: '需要复盘来源引用展示', prefer_traceable_review: '优先安排可溯源复盘', short_sessions: '偏好短时复习' })[code] ?? code.split('_').join(' ') }
function evidenceLayerLabel(reference: LearningMemoryFact['evidence'][number]) { return reference.layer ?? 'L1' }
function evidenceSourceLabel(reference: LearningMemoryFact['evidence'][number]) { return ({ learning_event: '学习事件', learning_event_truth: '已审核学习证据', memory_fact: '上层派生事实' })[reference.source_kind] + ` #${reference.source_id}` }
</script>

<style scoped lang="scss">
.review-memory-page { min-height: calc(100vh - 72px); padding: 28px clamp(20px, 4vw, 64px) 56px; background: var(--user-page-gradient); color: var(--text-primary); }
.scope-ledger { position: relative; display: flex; align-items: stretch; justify-content: space-between; gap: 24px; margin: 0 0 20px; padding: 21px 24px; overflow: hidden; border: 1px solid rgba(8, 55, 105, .18); border-radius: 18px; background: linear-gradient(110deg, #0a2544, #0b4163); box-shadow: 0 18px 36px rgba(12, 54, 91, .16); color: #eff9ff; }
.scope-ledger::after { position: absolute; inset: 0; pointer-events: none; background-image: linear-gradient(90deg, rgba(180, 230, 243, .09) 1px, transparent 1px), linear-gradient(rgba(180, 230, 243, .07) 1px, transparent 1px); background-size: 28px 28px; content: ''; mask-image: linear-gradient(to left, black, transparent 72%); }
.scope-ledger__lead, .scope-ledger__controls { position: relative; z-index: 1; }
.scope-ledger__lead { display: grid; gap: 4px; max-width: 660px; }
.scope-ledger__eyebrow, .rail-card-title__kicker, .session-panel__eyebrow { color: #84d6df; font-size: 11px; font-weight: 800; letter-spacing: .13em; }
.scope-ledger__lead strong { font-size: clamp(19px, 2.2vw, 27px); letter-spacing: -.02em; }
.scope-ledger__lead p { margin: 0; color: #d2e5ed; font-size: 14px; line-height: 1.65; }
.scope-ledger__controls { display: flex; flex-wrap: wrap; align-content: center; align-items: center; justify-content: flex-end; gap: 10px; min-width: 270px; }
.scope-picker__label { width: 100%; color: #b8d5df; font-size: 12px; text-align: right; }
.scope-picker :deep(.el-radio-button__inner) { min-width: 76px; border-color: rgba(183, 230, 239, .35); background: rgba(255,255,255,.08); color: #ebf8fb; box-shadow: none; }
.scope-picker :deep(.el-radio-button__original-radio:checked + .el-radio-button__inner) { border-color: #7ee3df; background: #d8faf4; color: #0b4751; box-shadow: -1px 0 0 0 #7ee3df; }
.review-memory-alert { display: flex; align-items: center; gap: 9px; margin-bottom: 18px; padding: 12px 16px; border: 1px solid #fecaca; border-radius: 12px; background: #fff6f6; color: #991b1b; font-size: 14px; }
.review-memory-alert__retry { margin-left: auto; border: 0; background: none; color: inherit; cursor: pointer; font-weight: 700; text-decoration: underline; }
.sr-status { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; }
.review-memory-loading { padding: 28px; border: 1px solid var(--border-light); border-radius: var(--radius-lg); background: #fff; }
.ledger-stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; margin-bottom: 18px; }
.ledger-stat { position: relative; display: grid; gap: 3px; min-height: 106px; padding: 17px 18px; overflow: hidden; border: 1px solid #dce8ef; border-radius: 14px; background: rgba(255, 255, 255, .92); box-shadow: 0 8px 18px rgba(44, 88, 117, .06); }
.ledger-stat::before { position: absolute; top: 0; left: 0; width: 4px; height: 100%; content: ''; }
.ledger-stat span { color: #5b6a76; font-size: 13px; font-weight: 700; }.ledger-stat strong { color: #0e2f45; font-size: 30px; line-height: 1.1; }.ledger-stat small { color: #74818b; font-size: 12px; }
.ledger-stat--overdue::before { background: #d85a4a; }.ledger-stat--due::before { background: #d99a36; }.ledger-stat--upcoming::before { background: #3780aa; }.ledger-stat--memory::before { background: #17827a; }
.review-memory-grid { display: grid; grid-template-columns: minmax(0, 1.1fr) minmax(330px, .9fr); gap: 18px; align-items: start; }
.review-rail, .memory-rail { display: grid; gap: 18px; }.rail-card-title { display: flex; align-items: flex-start; justify-content: space-between; gap: 14px; }.rail-card-title h2 { margin: 2px 0 0; color: #0b273d; font-size: 20px; }.parameter-strip { display: flex; flex-wrap: wrap; gap: 7px 14px; margin: -2px 0 18px; padding: 10px 0; border-top: 1px dashed #c6d9e4; border-bottom: 1px dashed #c6d9e4; color: #496172; font-size: 12px; }.parameter-strip b { color: #123c58; }
.review-timeline { display: grid; gap: 18px; }.review-timeline__group { position: relative; padding-left: 25px; }.review-timeline__group:not(:last-child)::before { position: absolute; top: 25px; bottom: -22px; left: 6px; width: 1px; background: #c3d7e2; content: ''; }.timeline-group-head { display: flex; align-items: center; gap: 8px; }.timeline-group-head h3 { margin: 0; color: #15394f; font-size: 15px; }.timeline-group-head > span:last-child { min-width: 20px; padding: 2px 7px; border-radius: var(--radius-pill); background: #e7f1f6; color: #315568; font-size: 12px; text-align: center; }.timeline-marker { position: absolute; left: 0; width: 13px; height: 13px; border: 3px solid #c8dfea; border-radius: 50%; background: #fff; }.review-timeline__group--overdue .timeline-marker { border-color: #d85a4a; }.review-timeline__group--due .timeline-marker { border-color: #d99a36; }.review-timeline__group--upcoming .timeline-marker { border-color: #3780aa; }.review-timeline__group--blocked .timeline-marker { border-color: #8b5d63; }.timeline-group-note, .timeline-empty { margin: 4px 0 10px; color: #72818b; font-size: 12px; line-height: 1.5; }.timeline-group-list { display: grid; gap: 8px; }
.review-card { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center; gap: 10px; width: 100%; padding: 11px 12px; border: 1px solid #dce8ee; border-radius: 11px; background: #fff; color: inherit; cursor: pointer; text-align: left; transition: border-color .2s ease, transform .2s ease, box-shadow .2s ease; }.review-card:hover { border-color: #74a2bb; box-shadow: 0 8px 14px rgba(36, 94, 125, .1); transform: translateY(-1px); }.review-card--selected { border-color: #176b8e; box-shadow: inset 3px 0 #1c8991, 0 8px 14px rgba(36, 94, 125, .1); }.review-card--blocked { background: #fffafa; cursor: not-allowed; }.review-card__main { display: grid; min-width: 0; gap: 2px; }.review-card__main b { overflow: hidden; color: #123247; font-size: 14px; text-overflow: ellipsis; white-space: nowrap; }.review-card__main small, .review-card__metrics { color: #71818c; font-size: 11px; }.review-card__metrics { display: grid; gap: 2px; text-align: right; white-space: nowrap; }
.review-detail :deep(.content-card-body) { display: grid; gap: 15px; }.card-detail-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }.card-detail-grid div { display: grid; gap: 2px; padding: 9px; border-radius: 9px; background: #f0f7fa; }.card-detail-grid span { color: #66808d; font-size: 11px; }.card-detail-grid strong { overflow: hidden; color: #12364b; font-size: 13px; text-overflow: ellipsis; white-space: nowrap; }.source-reason, .blocked-note { display: flex; align-items: flex-start; gap: 6px; margin: 0; color: #5e717d; font-size: 13px; line-height: 1.55; }.blocked-note { color: #9c3535; }
.session-panel { display: grid; gap: 13px; padding: 16px; border: 1px solid #b9d9dd; border-radius: 12px; background: linear-gradient(135deg, #f4fbfb, #f8fcff); }.session-panel__head { display: grid; gap: 2px; }.session-panel__head strong { color: #143d53; }.session-panel__head > span:last-child { color: #657983; font-size: 12px; }.session-panel__question { margin: 0; color: #163b51; font-weight: 600; line-height: 1.65; }.session-options { display: grid; gap: 8px; }.session-options :deep(.el-radio) { display: flex; align-items: flex-start; height: auto; min-height: 42px; margin: 0; padding: 10px; white-space: normal; }.session-options :deep(.el-radio__label) { color: #355264; line-height: 1.45; white-space: normal; }.session-hint, .session-outcome { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 9px 11px; border-radius: 8px; background: #fff9dd; color: #765b13; font-size: 13px; line-height: 1.5; }.session-outcome { background: #edf7fb; color: #315a70; }.session-outcome small { width: 100%; color: #607885; }.easy-choice { color: #566e7b; font-size: 12px; }.session-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.memory-rule { margin: -2px 0 15px; padding-left: 10px; border-left: 3px solid #31928d; color: #52707a; font-size: 13px; line-height: 1.65; }.consent-grid { display: grid; gap: 9px; margin-bottom: 12px; }.consent-item { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 12px; border: 1px solid #d5e6e4; border-radius: 10px; background: #f8fcfc; }.consent-item b { color: #18444b; font-size: 13px; }.consent-item p { margin: 3px 0 0; color: #668087; font-size: 12px; line-height: 1.5; }.forget-confirm { display: grid; gap: 7px; margin: 13px 0; padding: 13px; border: 1px solid #edc5c0; border-radius: 10px; background: #fff8f6; color: #773b33; }.forget-confirm p { margin: 0; font-size: 12px; line-height: 1.6; }.forget-confirm > div { display: flex; justify-content: flex-end; gap: 8px; }
.evidence-layers { display: grid; gap: 18px; margin-top: 18px; }.evidence-layer { padding: 0 0 0 17px; border-left: 2px solid #85b7bd; }.evidence-layer--l3 { border-color: #886cb8; }.evidence-layer__head { display: flex; gap: 10px; margin-bottom: 10px; }.evidence-layer__head > span { display: grid; width: 27px; height: 27px; place-items: center; border-radius: 50%; background: #dcf0ee; color: #14615f; font-size: 12px; font-weight: 800; }.evidence-layer--l3 .evidence-layer__head > span { background: #eee8fb; color: #604290; }.evidence-layer h3 { margin: 0; color: #183f51; font-size: 15px; }.evidence-layer p { margin: 3px 0 0; color: #70818c; font-size: 12px; line-height: 1.5; }.memory-fact { display: grid; gap: 9px; margin-top: 10px; padding: 13px; border: 1px solid #d9e7e9; border-radius: 11px; background: #fff; }.memory-fact--conflicted { border-color: #e5b873; background: #fffdf8; }.memory-fact__head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; }.memory-fact__head div { display: grid; gap: 2px; min-width: 0; }.memory-fact__head b { overflow: hidden; color: #23465a; font-size: 13px; text-overflow: ellipsis; white-space: nowrap; }.memory-fact__head small { color: #71838d; font-size: 11px; }.memory-fact__value { margin: 0 !important; color: #164f5e !important; font-size: 14px !important; font-weight: 700; }.memory-fact__conflict { display: flex; align-items: center; gap: 6px; color: #9a6215 !important; }.memory-fact__dates { display: flex; flex-wrap: wrap; gap: 8px 18px; margin: 0; }.memory-fact__dates div { display: grid; gap: 2px; }.memory-fact__dates dt { color: #748690; font-size: 11px; }.memory-fact__dates dd { margin: 0; color: #415d69; font-size: 12px; }.evidence-chain { display: grid; gap: 6px; margin: 0; padding: 0; list-style: none; }.evidence-chain li { display: grid; grid-template-columns: 24px minmax(0, 1fr) auto; align-items: center; gap: 7px; padding: 7px 8px; border-radius: 7px; background: #f3f8fa; }.evidence-chain span { display: grid; place-items: center; height: 20px; border-radius: 4px; background: #dbecee; color: #23646d; font-size: 10px; font-weight: 800; }.evidence-chain b { overflow: hidden; color: #365766; font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }.evidence-chain small { color: #788a93; font-size: 10px; }.memory-fact__actions { display: flex; gap: 8px; }.correction-form { display: grid; gap: 7px; padding: 11px; border: 1px dashed #7fa5af; border-radius: 8px; background: #f9fcfc; }.correction-form label { color: #375966; font-size: 12px; font-weight: 700; }.correction-form p { margin: 0 !important; color: #72858e !important; font-size: 11px !important; }.correction-form code { color: #27616c; }.correction-form > div { display: flex; justify-content: flex-end; gap: 8px; }.layer-empty { margin: 8px 0 0 !important; color: #82939b !important; font-style: italic; }.memory-footer { display: flex; flex-wrap: wrap; gap: 6px 15px; margin-top: 16px; padding-top: 10px; border-top: 1px dashed #cce0e2; color: #758791; font-size: 11px; }
.review-card:focus-visible, .review-memory-alert__retry:focus-visible { outline: 3px solid #55b9c1; outline-offset: 2px; }.scope-picker :deep(.el-radio-button__inner:focus-visible), .consent-item :deep(.el-switch__core:focus-visible) { outline: 3px solid #82d9dd; outline-offset: 2px; }
@media (max-width: 1080px) { .review-memory-grid { grid-template-columns: 1fr; }.memory-rail { grid-row: auto; }.scope-ledger { flex-direction: column; }.scope-ledger__controls { justify-content: flex-start; min-width: 0; }.scope-picker__label { text-align: left; } }
@media (max-width: 760px) { .review-memory-page { padding: 20px 14px 38px; }.ledger-stats { grid-template-columns: 1fr 1fr; }.review-card { grid-template-columns: 1fr auto; }.review-card > .status-tag { grid-column: 1 / -1; justify-self: start; }.card-detail-grid { grid-template-columns: 1fr 1fr; }.scope-ledger { padding: 18px; }.evidence-chain li { grid-template-columns: 24px 1fr; }.evidence-chain small { grid-column: 2; } }
@media (max-width: 440px) { .ledger-stats { grid-template-columns: 1fr; }.scope-picker { width: 100%; display: flex; }.scope-picker :deep(.el-radio-button) { flex: 1; }.scope-picker :deep(.el-radio-button__inner) { width: 100%; }.session-actions :deep(.action-button) { flex: 1 1 128px; }.memory-fact__head { flex-direction: column; }.review-card__metrics { grid-column: 1; text-align: left; }.review-card > .status-tag { grid-column: 2; grid-row: 1 / span 2; justify-self: end; } }
@media (prefers-reduced-motion: reduce) { *, *::before, *::after { scroll-behavior: auto !important; transition-duration: .01ms !important; animation-duration: .01ms !important; animation-iteration-count: 1 !important; } }
</style>
