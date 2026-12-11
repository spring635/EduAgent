<template>
  <div
    data-testid="collaboration-route-controller"
    :data-task-id="String(route.params.taskId ?? '')"
  >
    <section
      v-if="emptyStateAction"
      class="collaboration-empty-state"
      data-testid="collaboration-empty-state"
      role="status"
    >
      <div
        class="collaboration-empty-state__icon"
        aria-hidden="true"
      >
        !
      </div>
      <h1>无法显示协作详情</h1>
      <p>{{ emptyStateAction.message }}</p>
      <div class="collaboration-empty-state__actions">
        <button
          v-if="emptyStateAction.retryable"
          type="button"
          class="collaboration-empty-state__primary"
          @click="retry"
        >
          重新加载
        </button>
        <button
          type="button"
          @click="returnToOverview"
        >
          返回生成概览
        </button>
      </div>
    </section>
    <!-- P0.2 / D1-D2：Early Publish 就绪后提示并保留入口；协作面板始终并存，
         不再用互斥分支整体替换页面内容。完成后提供直达完整课程课件页的出口。 -->
    <div
      v-if="!emptyStateAction && (immersiveEntryVisible || completedCourseVisible)"
      class="collaboration-immersive-bar"
      data-testid="collaboration-immersive-bar"
    >
      <button
        v-if="immersiveEntryVisible"
        type="button"
        class="collaboration-immersive-bar__primary"
        data-testid="enter-immersive-learning"
        @click="enterImmersive"
      >
        进入沉浸式学习（首章第 1 页已可学）
      </button>
      <button
        v-else
        type="button"
        class="collaboration-immersive-bar__primary"
        data-testid="collaboration-open-course-slides"
        @click="openCourseSlides"
      >
        打开完整课程
      </button>
    </div>
    <AgentCollaborationPanel
      v-if="!emptyStateAction"
      :task="displayTask"
      :agent-progress="displayAgentProgress"
      :result="displayResult"
      :user-action="visualFixture ? null : controller.userAction.value"
      :goal="displayGoal"
      @back="returnToOverview"
      @retry="retry"
      @open-result="openResult"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElNotification } from 'element-plus'
import AgentCollaborationPanel from '@/components/courseGeneration/AgentCollaborationPanel.vue'
import type {
  GenerationAgentSnapshot,
  GenerationResultSnapshot,
  GenerationTaskSnapshot,
} from '@/components/courseGeneration/generation-panel-types'
import { useGenerationTask } from '@/composables/useGenerationTask'
import { resolveVisualFixture } from '@/utils/visual-fixture'

const route = useRoute()
const router = useRouter()
const routeTaskId = computed(() => {
  const value = route.params.taskId
  return Array.isArray(value) ? value[0] : value
})
const controller = useGenerationTask({
  routeTaskId,
  navigateToTask: (taskId) => router.replace(`/generation/${taskId}/collaboration`),
})
const visualFixture = computed(() => resolveVisualFixture(route.query.__visual))
const emptyStateAction = computed(() => (
  !visualFixture.value && !controller.task.value && controller.userAction.value
    ? controller.userAction.value
    : null
))

const fixtureGoal = '帮助你掌握 RAG 基础知识，并能在业务场景中应用'
const fixtureTask: GenerationTaskSnapshot = {
  task_id: 42,
  status: 'running',
  current_stage: 'retrieval',
  progress: 45,
}
const fixtureAgentProgress: GenerationAgentSnapshot[] = [
  fixtureAgent('target_recognition', 'success', '目标理解'),
  fixtureAgent('profile_diagnosis', 'success', '学习画像分析'),
  fixtureAgent('retrieval', 'running', '知识检索'),
  fixtureAgent('planning', 'waiting', '课程规划'),
  fixtureAgent('content_generation', 'waiting', '内容生成'),
  fixtureAgent('assessment', 'waiting', '练习与测评'),
  fixtureAgent('review', 'waiting', '质量审核'),
  fixtureAgent('decision', 'waiting', '学习决策'),
]

const loadingTask = computed<GenerationTaskSnapshot>(() => ({
  task_id: parseTaskId(routeTaskId.value),
  status: 'created',
  current_stage: 'target_recognition',
  progress: 0,
}))

const displayTask = computed<GenerationTaskSnapshot>(() => (
  visualFixture.value === 'agent-collaboration'
    ? fixtureTask
    : controller.task.value ?? loadingTask.value
))
const displayAgentProgress = computed<GenerationAgentSnapshot[]>(() => (
  visualFixture.value === 'agent-collaboration'
    ? fixtureAgentProgress
    : controller.progress.value?.agents ?? []
))
const displayResult = computed<GenerationResultSnapshot | null>(() => (
  visualFixture.value === 'agent-collaboration' ? null : controller.result.value
))
const displayGoal = computed(() => {
  if (visualFixture.value === 'agent-collaboration') return fixtureGoal
  return displayAgentProgress.value.find(
    (agent) => agent.stage_code === 'target_recognition',
  )?.input_summary?.trim() || ''
})

// P0.2：运行中且 Early Publish 课程已就绪 → 沉浸入口点亮；完成态 → 直达课件。
const immersiveEntryVisible = computed(
  () =>
    !visualFixture.value
    && displayTask.value.status === 'running'
    && typeof displayTask.value.early_publish_course_id === 'number'
    && displayTask.value.early_publish_course_id > 0,
)
const completedCourseVisible = computed(() => {
  if (visualFixture.value) return false
  const courseId = controller.result.value?.course_id
  return displayTask.value.status === 'completed' && typeof courseId === 'number' && courseId > 0
})
// Early Publish 优先，完成态兜底取 result.course_id；两者目标一致：完整课程课件页。
const earlyPublishCourseId = computed(() => {
  const runningId = displayTask.value.early_publish_course_id
  if (typeof runningId === 'number' && runningId > 0) return runningId
  const resultId = controller.result.value?.course_id
  return typeof resultId === 'number' && resultId > 0 ? resultId : 0
})

// Early Publish 就绪 → 保留协作面板的同时弹一次可点击通知，提醒进入学习。
const notifiedEarlyPublishCourseIds = new Set<number>()
watch(
  immersiveEntryVisible,
  (visible) => {
    if (!visible) return
    const courseId = earlyPublishCourseId.value
    if (!courseId || notifiedEarlyPublishCourseIds.has(courseId)) return
    notifiedEarlyPublishCourseIds.add(courseId)
    ElNotification({
      title: '首章已生成',
      message: '课程首章已可学习，后续章节仍在生成中。点击进入沉浸式学习。',
      type: 'success',
      duration: 0,
      onClick: () => {
        void router.push(`/courses/${courseId}/slides`)
      },
    })
  },
  { immediate: true },
)

function enterImmersive() {
  const courseId = earlyPublishCourseId.value
  if (!courseId) return
  void router.push(`/courses/${courseId}/slides`)
}

function openCourseSlides() {
  const courseId = earlyPublishCourseId.value
  if (!courseId) return
  void router.push(`/courses/${courseId}/slides`)
}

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

function returnToOverview() {
  void router.push(`/generation/${parseTaskId(routeTaskId.value)}`)
}

function retry() {
  if (visualFixture.value) return
  void controller.retryPolling()
}

function openResult(courseId: number) {
  void router.push(`/courses/${courseId}`)
}

function parseTaskId(value: string | undefined) {
  const parsed = Number(value)
  return Number.isInteger(parsed) && parsed > 0 ? parsed : 0
}

function fixtureAgent(
  stageCode: GenerationAgentSnapshot['stage_code'],
  status: GenerationAgentSnapshot['status'],
  displayName: string,
): GenerationAgentSnapshot {
  return {
    stage_code: stageCode,
    status,
    agent_key: `visual-${stageCode}`,
    agent_name: displayName,
    display_name: displayName,
  }
}

onBeforeUnmount(() => controller.stop('unmount'))
</script>

<style scoped>
.collaboration-immersive-bar {
  max-width: 1180px;
  margin: 0 auto;
  padding: 0 24px 14px;
}
.collaboration-immersive-bar__primary {
  width: 100%;
  height: 46px;
  color: #fff;
  font-size: 15px;
  cursor: pointer;
  border: none;
  border-radius: var(--ea-radius-control, 10px);
  background: var(--ea-primary);
}

.collaboration-empty-state {
  display: flex;
  min-height: calc(100vh - var(--ea-header-height) - var(--ea-footer-min-height));
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 48px 24px;
  color: var(--ea-text-secondary);
  text-align: center;
  background: #fff;
}

.collaboration-empty-state__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 72px;
  height: 72px;
  color: var(--ea-primary);
  font-size: 34px;
  border: 2px solid #bfd3ff;
  border-radius: 50%;
}

.collaboration-empty-state h1 {
  margin: 24px 0 0;
  color: var(--ea-text-primary);
  font-size: 32px;
}

.collaboration-empty-state p {
  max-width: 560px;
  margin: 12px 0 0;
  line-height: 1.7;
}

.collaboration-empty-state__actions {
  display: flex;
  gap: 12px;
  margin-top: 28px;
}

.collaboration-empty-state__actions button {
  min-width: 132px;
  height: 44px;
  padding: 0 18px;
  color: var(--ea-primary);
  border: 1px solid var(--ea-primary);
  border-radius: var(--ea-radius-control);
  background: #fff;
}

.collaboration-empty-state__actions .collaboration-empty-state__primary {
  color: #fff;
  background: var(--ea-primary);
}
</style>
