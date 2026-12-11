<template>
  <div class="recommendations-page">
    <PageHeader title="动态推荐" subtitle="推荐由已记录的学习证据生成；接受、忽略、稍后处理和撤销都会由服务端记录。">
      <template #actions><ActionButton type="ghost" :icon="Refresh" @click="loadRecommendations">刷新</ActionButton></template>
    </PageHeader>
    <ContentCard v-if="errorMessage && !loading"><EmptyState compact title="推荐加载失败" :description="errorMessage"><template #action><ActionButton @click="loadRecommendations">重新加载</ActionButton></template></EmptyState></ContentCard>
    <div v-else class="recommendations-layout">
      <section class="recommendations-list">
        <el-skeleton v-if="loading" :rows="9" animated />
        <EmptyState v-else-if="!recommendations.length" title="暂无经验证的动态推荐" description="系统不会用本地示例替代真实推荐。完成学习、测评或经证据支持的互动后再回来查看。" />
        <RecommendationCard v-for="recommendation in recommendations" :key="recommendation.id" :recommendation="recommendation" :busy="actionId === recommendation.id" @action="applyAction(recommendation, $event)" @click="selectRecommendation(recommendation.id)" />
      </section>
      <aside><ContentCard title="动作历史"><RecommendationHistory :events="events" :loading="eventsLoading" /></ContentCard></aside>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { ActionButton, ContentCard, EmptyState, PageHeader } from '@/components/common'
import { RecommendationCard, RecommendationHistory } from '@/components/recommendation'
import { actOnTask7Recommendation, getTask7DecisionEvents, getTask7Recommendations, type Task7DecisionEvent, type Task7Recommendation, type Task7RecommendationAction } from '@/api/learning'

const route = useRoute()
const recommendations = ref<Task7Recommendation[]>([])
const events = ref<Task7DecisionEvent[]>([])
const loading = ref(false)
const eventsLoading = ref(false)
const errorMessage = ref('')
const actionId = ref<number | null>(null)
const selectedId = ref<number | null>(null)

onMounted(() => void loadRecommendations())

async function loadRecommendations() {
  loading.value = true
  errorMessage.value = ''
  try {
    const data = await getTask7Recommendations({ page: 1, page_size: 50 })
    recommendations.value = data.items
    const queryId = Number(route.query.recommendation_id)
    const initialId = data.items.some((item) => item.id === queryId) ? queryId : data.items[0]?.id
    if (initialId) await selectRecommendation(initialId)
    else events.value = []
  } catch (error) {
    recommendations.value = []
    events.value = []
    errorMessage.value = error instanceof Error ? error.message : '推荐加载失败，请稍后重试。'
  } finally { loading.value = false }
}

async function selectRecommendation(recommendationId: number) {
  selectedId.value = recommendationId
  eventsLoading.value = true
  try {
    const data = await getTask7DecisionEvents({ recommendation_id: recommendationId, page: 1, page_size: 100 })
    if (selectedId.value === recommendationId) events.value = data.items
  } catch (error) {
    if (selectedId.value === recommendationId) ElMessage.error(error instanceof Error ? error.message : '推荐历史加载失败。')
  } finally { if (selectedId.value === recommendationId) eventsLoading.value = false }
}

async function applyAction(recommendation: Task7Recommendation, action: Task7RecommendationAction['action']) {
  actionId.value = recommendation.id
  try {
    const common = { client_request_id: requestId(), expected_version: recommendation.version }
    const payload: Task7RecommendationAction = action === 'later'
      ? { action, ...common, snoozed_until: new Date(Date.now() + 7 * 86_400_000).toISOString() }
      : { action, ...common }
    const result = await actOnTask7Recommendation(recommendation.id, payload)
    recommendations.value = recommendations.value.map((item) => item.id === result.recommendation.id ? result.recommendation : item)
    await selectRecommendation(result.recommendation.id)
    ElMessage.success(result.replayed ? '已恢复此前的操作结果' : '推荐状态已更新')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '推荐操作失败；已刷新最新状态。')
    await loadRecommendations()
  } finally { actionId.value = null }
}

function requestId() { return globalThis.crypto?.randomUUID?.() ?? `recommendation-${Date.now()}-${Math.random().toString(36).slice(2)}` }
</script>

<style scoped>
.recommendations-page { min-height: calc(100vh - 72px); padding: 28px clamp(20px, 4vw, 64px) 48px; background: var(--user-page-gradient); }.recommendations-layout { display: grid; grid-template-columns: minmax(0, 1fr) minmax(240px, .34fr); gap: 18px; }.recommendations-list { display: grid; gap: 14px; } @media (max-width: 920px) { .recommendations-layout { grid-template-columns: 1fr; } }
</style>
