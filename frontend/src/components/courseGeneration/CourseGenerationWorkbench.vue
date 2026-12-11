<template>
  <GenerationRuntimePanel
    v-if="task && (task.runtime || offline)"
    :runtime="task.runtime"
    :events="runtimeEvents"
    :offline="offline"
    :resuming="resuming"
    @resume="emit('resume')"
  />

  <GenerationKnowledgeInsufficientPanel
    v-if="isKnowledgeInsufficient && task?.knowledge_gap"
    :goal="displayGoal"
    :knowledge-gap="task.knowledge_gap"
    @adjust-goal="emit('adjust-goal', $event)"
    @back-to-generation="emit('back-to-generation')"
  />

  <section
    v-else-if="isCompletedWithGaps && task?.knowledge_gap"
    class="completed-with-gaps"
    data-testid="completed-with-gaps-panel"
  >
    <div class="completed-with-gaps__inner">
      <header class="completed-with-gaps__header">
        <span
          class="completed-with-gaps__status-icon"
          aria-hidden="true"
        >
          <el-icon>
            <CircleCheck />
          </el-icon>
        </span>
        <h1 id="completed-with-gaps-title">
          课程已生成，部分内容存在知识缺口
        </h1>
        <p>
          EduAgent 已完成审核并交付符合条件的课程内容，<br>
          部分高风险或依据不足的页面被标记为知识缺口，未纳入正式课程。
        </p>
      </header>

      <section
        class="completed-with-gaps__delivery"
        aria-label="已交付内容"
      >
        <div class="completed-with-gaps__delivery-info">
          <strong>{{ result?.course_title || '已交付课程' }}</strong>
          <span v-if="deliveredPageCount > 0">
            {{ deliveredPageCount }} 页内容已通过审核并交付
          </span>
          <span v-else>
            审核通过的页面已交付
          </span>
        </div>
        <button
          v-if="result?.course_id"
          type="button"
          class="completed-with-gaps__primary"
          data-testid="open-gaps-course"
          @click="emit('open-result', result.course_id)"
        >
          查看生成课程
        </button>
      </section>

      <section
        class="completed-with-gaps__summary"
        aria-label="知识缺口摘要"
      >
        <article>
          <el-icon aria-hidden="true">
            <Document />
          </el-icon>
          <strong>待补充主题</strong>
          <p>{{ missingTopics }}</p>
        </article>
        <article>
          <el-icon aria-hidden="true">
            <InfoFilled />
          </el-icon>
          <strong>检索依据</strong>
          <p>
            {{ task.knowledge_gap.retrieved_evidence_count }} 条已检索证据，
            部分主题证据不足
          </p>
        </article>
      </section>

      <div class="completed-with-gaps__actions">
        <button
          type="button"
          class="completed-with-gaps__secondary"
          data-testid="back-to-generation"
          @click="emit('back-to-generation')"
        >
          返回课程生成
        </button>
      </div>
    </div>
  </section>

  <GenerationClarificationPanel
    v-else-if="isClarificationState"
    :goal="goalInput"
    :questions="clarificationQuestions"
    :submitting="submitting"
    :user-action="userAction"
    :visual-fixture="visualFixture === 'generation-clarification'"
    @clarify="emit('clarify', $event)"
    @back="emit('dismiss-clarification')"
  />

  <GenerationFailurePanel
    v-else-if="isGenerationFailure"
    :goal="displayGoal"
    :submitting="submitting"
    :message="userAction?.message"
    @regenerate="emit('regenerate', $event)"
    @adjust-goal="emit('adjust-goal', $event)"
    @back-to-generation="emit('back-to-generation')"
  />

  <GenerationInitialPanel
    v-else-if="isInitialState"
    :model-value="goalInput"
    :submitting="submitting"
    :user-action="userAction"
    :clarification-questions="clarificationQuestions"
    @update:model-value="goalInput = $event"
    @submit="emit('submit', $event)"
    @clarify="emit('clarify', $event)"
  />

  <GenerationRunningPanel
    v-else-if="task"
    :task="task"
    :agent-progress="agentProgress"
    :result="result"
    :cancelling="cancelling"
    :user-action="userAction"
    :goal="displayGoal"
    @cancel="emit('cancel')"
    @retry="emit('retry')"
    @open-result="emit('open-result', $event)"
    @open-collaboration="emit('open-collaboration')"
  />
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { CircleCheck, Document, InfoFilled } from '@element-plus/icons-vue'
import type { GenerationUserAction } from '@/composables/useGenerationTask'
import { resolveVisualFixture } from '@/utils/visual-fixture'
import GenerationClarificationPanel from './GenerationClarificationPanel.vue'
import GenerationFailurePanel from './GenerationFailurePanel.vue'
import GenerationInitialPanel from './GenerationInitialPanel.vue'
import GenerationKnowledgeInsufficientPanel from './GenerationKnowledgeInsufficientPanel.vue'
import GenerationRunningPanel from './GenerationRunningPanel.vue'
import GenerationRuntimePanel from './GenerationRuntimePanel.vue'
import type { GenerationRuntimeEvent } from '@/api/generation'
import type {
  GenerationAgentSnapshot,
  GenerationResultSnapshot,
  GenerationTaskSnapshot,
} from './generation-panel-types'

const props = withDefaults(defineProps<{
  task: GenerationTaskSnapshot | null
  agentProgress: GenerationAgentSnapshot[]
  result: GenerationResultSnapshot | null
  submitting: boolean
  polling: boolean
  cancelling: boolean
  resuming?: boolean
  offline?: boolean
  runtimeEvents?: GenerationRuntimeEvent[]
  userAction: GenerationUserAction | null
  clarificationQuestions: string[]
}>(), {
  resuming: false,
  offline: false,
  runtimeEvents: () => [],
})

const emit = defineEmits<{
  submit: [rawInput: string]
  clarify: [answers: Record<string, string>]
  'dismiss-clarification': []
  cancel: []
  retry: []
  resume: []
  'open-result': [courseId: number]
  'open-task': [taskId: number]
  'open-collaboration': []
  regenerate: [goal: string]
  'adjust-goal': [goal: string]
  'back-to-generation': []
}>()

const route = useRoute()
const goalInput = ref('')
const visualFixture = computed(() => resolveVisualFixture(route.query?.__visual))
const isInitialState = computed(() => !props.task && !props.result)
const isClarificationState = computed(() => (
  props.clarificationQuestions.length > 0
  && (isInitialState.value || props.task?.status === 'failed')
))
const isGenerationFailure = computed(() => props.task?.status === 'failed')
const isKnowledgeInsufficient = computed(() => (
  props.task?.knowledge_gap?.blocks_learning === true
))
const isCompletedWithGaps = computed(() => {
  if (props.task?.status !== 'completed') return false
  const gap = props.task?.knowledge_gap
  return !!gap && gap.blocks_learning === false
})

const missingTopics = computed(() => {
  const topics = (props.task?.knowledge_gap?.missing_topics ?? [])
    .map((topic) => topic.trim())
    .filter(Boolean)
  return topics.length ? topics.join('、') : '暂无明确的待补充主题'
})

/** Page-level delivery has no dedicated counters in the current snapshot; fall back to delivered chapters. */
const deliveredPageCount = computed(
  () => props.result?.course?.chapters?.length ?? 0,
)

const displayGoal = computed(() => {
  if (visualFixture.value === 'generation-running') {
    return '我有 Python 后端基础，希望系统掌握从文档处理到检索评估的完整 RAG 开发流程。'
  }
  const taskGoal = props.task?.learning_goal?.trim()
  if (taskGoal) return taskGoal
  if (goalInput.value.trim()) return goalInput.value.trim()
  return props.agentProgress.find((agent) => agent.stage_code === 'target_recognition')
    ?.input_summary?.trim() || ''
})

watch(
  () => route.query.goal,
  (goal) => {
    const value = Array.isArray(goal) ? goal[0] : goal
    if (typeof value === 'string' && value.trim()) goalInput.value = value.trim()
  },
  { immediate: true },
)

watch(
  visualFixture,
  (fixture) => {
    if (fixture === 'generation-clarification') {
      goalInput.value = '我有Python后端基础，希望掌握完整的RAG开发流程。'
    }
    if (fixture === 'generation-knowledge-insufficient') {
      goalInput.value = '我有 Python 后端基础，希望掌握完整的 RAG 工程开发流程。'
    }
  },
  { immediate: true },
)
</script>

<style scoped lang="scss">
.completed-with-gaps {
  min-height: calc(100vh - var(--ea-header-height) - var(--ea-footer-min-height));
  color: var(--ea-text-primary);
  background: #fff;
}

.completed-with-gaps__inner {
  width: min(822px, calc(100% - 40px));
  margin: 0 auto;
  padding: 84px 0 76px;
  text-align: center;
}

.completed-with-gaps__header {
  display: flex;
  align-items: center;
  flex-direction: column;
}

.completed-with-gaps__status-icon {
  display: inline-flex;
  width: 76px;
  height: 76px;
  align-items: center;
  justify-content: center;
  color: var(--ea-success);
  font-size: 38px;
  border: 1.5px solid var(--ea-success);
  border-radius: 50%;
  background: #fff;
}

.completed-with-gaps__header h1 {
  margin: 36px 0 0;
  color: #0b1222;
  font-size: 38px;
  font-weight: 700;
  line-height: 1.25;
  letter-spacing: 0.01em;
}

.completed-with-gaps__header p {
  margin: 20px 0 0;
  color: var(--ea-text-secondary);
  font-size: 16px;
  line-height: 28px;
}

.completed-with-gaps__delivery {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  margin-top: 32px;
  padding: 22px 28px;
  text-align: left;
  border: 1px solid #b8dfc7;
  border-radius: 10px;
  background: #f4fbf7;
}

.completed-with-gaps__delivery-info strong {
  display: block;
  color: #0f5132;
  font-size: 18px;
  font-weight: 600;
}

.completed-with-gaps__delivery-info span {
  display: block;
  margin-top: 6px;
  color: #4b7661;
  font-size: 14px;
  line-height: 22px;
}

.completed-with-gaps__primary {
  min-width: 150px;
  height: 46px;
  padding: 0 20px;
  color: #fff;
  font-size: 14px;
  font-weight: 500;
  border-radius: 6px;
  background: var(--ea-primary);
}

.completed-with-gaps__primary:hover {
  background: var(--ea-primary-hover);
}

.completed-with-gaps__summary {
  margin-top: 18px;
  padding: 0 28px;
  text-align: left;
  border: 1px solid var(--ea-border);
  border-radius: 10px;
  background: #fff;
  box-shadow: var(--ea-shadow-soft);
}

.completed-with-gaps__summary article {
  display: grid;
  min-height: 82px;
  align-items: center;
  grid-template-columns: 30px 180px minmax(0, 1fr);
  gap: 18px;
  border-bottom: 1px solid var(--ea-border-light);
}

.completed-with-gaps__summary article:last-child {
  border-bottom: 0;
}

.completed-with-gaps__summary .el-icon {
  color: #c47f17;
  font-size: 28px;
}

.completed-with-gaps__summary strong {
  color: #111827;
  font-size: 17px;
  font-weight: 600;
}

.completed-with-gaps__summary p {
  margin: 0;
  color: #5f7190;
  font-size: 15px;
  line-height: 24px;
}

.completed-with-gaps__actions {
  display: flex;
  margin-top: 45px;
  align-items: center;
  justify-content: center;
  gap: 28px;
}

.completed-with-gaps__actions button {
  height: 54px;
  padding: 0 28px;
  font-size: 16px;
  font-weight: 500;
  border-radius: 6px;
}

.completed-with-gaps__secondary {
  min-width: 150px;
  color: var(--ea-primary);
  background: transparent;
}

@media (max-width: 760px) {
  .completed-with-gaps__inner {
    padding-top: 48px;
  }

  .completed-with-gaps__header h1 {
    font-size: 30px;
  }

  .completed-with-gaps__header p br {
    display: none;
  }

  .completed-with-gaps__delivery {
    align-items: stretch;
    flex-direction: column;
  }

  .completed-with-gaps__delivery .completed-with-gaps__primary {
    width: 100%;
  }

  .completed-with-gaps__summary article {
    padding: 20px 0;
    grid-template-columns: 28px 1fr;
    gap: 8px 14px;
  }

  .completed-with-gaps__summary p {
    grid-column: 2;
  }
}
</style>
