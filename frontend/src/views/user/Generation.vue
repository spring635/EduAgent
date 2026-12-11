<template>
  <div
    data-testid="generation-route-controller"
    :data-task-id="String(route.params.taskId ?? '')"
  >
    <GenerationSourceNotice
      v-if="!visualFixture && controller.sourceSummary.value"
      class="generation-source"
      :summary="controller.sourceSummary.value"
    />
    <CourseGenerationWorkbench
      :task="displayTask"
      :agent-progress="displayAgentProgress"
      :result="displayResult"
      :submitting="visualFixture ? false : controller.isSubmitting.value"
      :polling="visualFixture ? false : controller.isPolling.value"
      :cancelling="visualFixture ? false : controller.isCancelling.value"
      :resuming="visualFixture ? false : controller.isResuming.value"
      :offline="visualFixture ? false : controller.isOffline.value"
      :runtime-events="visualFixture ? [] : controller.events.value"
      :user-action="visualFixture ? null : controller.userAction.value"
      :clarification-questions="displayClarificationQuestions"
      @submit="handleSubmit"
      @clarify="handleClarify"
      @dismiss-clarification="controller.dismissClarification"
      @cancel="handleCancel"
      @retry="handleRetry"
      @resume="handleResume"
      @open-result="openResult"
      @open-task="openTask"
      @open-collaboration="openCollaboration"
      @regenerate="handleRegenerate"
      @adjust-goal="adjustGoal"
      @back-to-generation="backToGeneration"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { CourseGenerationWorkbench } from '@/components/courseGeneration'
import type { GenerationAgentSnapshot, GenerationTaskSnapshot } from '@/components/courseGeneration/generation-panel-types'
import { GenerationSourceNotice } from '@/components/common'
import { useGenerationTask } from '@/composables/useGenerationTask'
import { useUserStore } from '@/stores/user'
import { promptLoginRequired } from '@/utils/login-required'
import { resolveVisualFixture } from '@/utils/visual-fixture'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const routeTaskId = computed(() => {
  const value = route.params.taskId
  return Array.isArray(value) ? value[0] : value
})
const controller = useGenerationTask({
  routeTaskId,
  // D1: 提交生成任务后直达多智能体协作页；本路由保留为结果/详情用途。
  navigateToTask: (taskId) => router.replace(`/generation/${taskId}/collaboration`),
})
const visualFixture = computed(() => resolveVisualFixture(route.query.__visual))
const fixtureTask: GenerationTaskSnapshot = {
  task_id: 42,
  status: 'running',
  current_stage: 'profile_diagnosis',
  progress: 35,
}
const fixtureKnowledgeTask: GenerationTaskSnapshot = {
  task_id: 43,
  status: 'completed',
  current_stage: 'retrieval',
  progress: 38,
  learning_goal: '我有 Python 后端基础，希望掌握完整的 RAG 工程开发流程。',
  knowledge_gap: {
    blocks_learning: true,
    searched_topics: ['RAG 基础概念', '文档加载', '向量检索相关资料'],
    supported_topics: ['基础流程说明', '部分入门级资料'],
    missing_topics: ['完整工程实践', '评估方法', '企业级案例'],
    retrieved_evidence_count: 2,
  },
}
const fixtureFailedTask: GenerationTaskSnapshot = {
  task_id: 44,
  status: 'failed',
  current_stage: 'failed',
  progress: 62,
  learning_goal: '我有 Python 后端基础，希望掌握完整的 RAG 工程开发流程。',
}
const fixtureAgentProgress: GenerationAgentSnapshot[] = [
  {
    stage_code: 'target_recognition',
    status: 'success',
    agent_key: 'visual-target-recognition',
    display_name: '目标理解',
    summary: '已完成学习目标的解析与理解。',
    input_summary: '我有 Python 后端基础，希望系统掌握从文档处理到检索评估的完整 RAG 开发流程。',
  },
  {
    stage_code: 'profile_diagnosis',
    status: 'running',
    agent_key: 'visual-profile-diagnosis',
    display_name: '画像分析',
    summary: '正在根据你的学习基础确定课程结构……',
    input_summary: '',
  },
]
const displayTask = computed(() => {
  if (visualFixture.value === 'generation-running') return fixtureTask
  if (visualFixture.value === 'generation-knowledge-insufficient') return fixtureKnowledgeTask
  if (visualFixture.value === 'generation-failed') return fixtureFailedTask
  return controller.task.value
})
const displayAgentProgress = computed(() => (
  visualFixture.value === 'generation-running'
    ? fixtureAgentProgress
    : visualFixture.value === 'generation-knowledge-insufficient' || visualFixture.value === 'generation-failed'
      ? []
    : controller.progress.value?.agents ?? []
))
const displayResult = computed(() => (
  visualFixture.value === 'generation-running'
    || visualFixture.value === 'generation-knowledge-insufficient'
    || visualFixture.value === 'generation-failed'
    ? null
    : controller.result.value
))
const displayClarificationQuestions = computed(() => {
  if (visualFixture.value === 'generation-clarification') {
    return [
      '你希望课程重点偏向哪个方向？',
      '你希望课程包含多少实践内容？',
    ]
  }
  return controller.pendingClarification.value?.questions ?? []
})

let routeInitialized = false
watch(
  [routeTaskId, visualFixture],
  () => {
    if (routeInitialized) controller.stop('route-change')
    routeInitialized = true
    if (visualFixture.value) return
    void controller.restoreFromRoute()
  },
  { immediate: true },
)

function submitPersonalGeneration(rawInput: string) {
  if (visualFixture.value) return
  if (!userStore.ensureValidSession()) {
    void promptLoginRequired(router, route, { message: '生成课程需要登录后才能使用。' })
    return
  }
  void controller.submitGoal({
    rawInput,
    generationOptions: {
      need_courseware: true,
      need_practice_guide: true,
      need_test_items: true,
      need_learning_path: true,
      need_review_report: true,
      generation_mode: 'full',
      course_variant: 'personal',
    },
  }).catch(() => undefined)
}

function handleSubmit(rawInput: string) {
  submitPersonalGeneration(rawInput)
}

function handleRegenerate(goal: string) {
  const normalizedGoal = goal.trim()
  if (!normalizedGoal) {
    adjustGoal('')
    return
  }
  submitPersonalGeneration(normalizedGoal)
}

function handleClarify(answers: Record<string, string>) {
  if (visualFixture.value) return
  void controller.continueAfterClarification(answers)
}

function handleCancel() {
  if (visualFixture.value) return
  void controller.cancel()
}

function handleRetry() {
  if (visualFixture.value) return
  void controller.retry()
}

function handleResume() {
  if (visualFixture.value) return
  void controller.resume()
}

function openResult(courseId: number) {
  void router.push(`/courses/${courseId}`)
}

function openTask(taskId: number) {
  void router.push(`/generation/${taskId}`)
}

function openCollaboration() {
  const taskId = routeTaskId.value
  if (!taskId || taskId === '0') return
  void router.push(`/generation/${taskId}/collaboration`)
}

function adjustGoal(goal: string) {
  const normalizedGoal = goal.trim()
  void router.push({
    path: '/generation/0',
    query: normalizedGoal ? { goal: normalizedGoal } : {},
  })
}

function backToGeneration() {
  void router.push('/generation/0')
}

onBeforeUnmount(() => controller.stop('unmount'))
</script>

<style scoped>
.generation-source { margin-bottom: 18px; }
</style>
