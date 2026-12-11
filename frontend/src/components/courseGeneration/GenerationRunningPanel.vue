<template>
  <section
    class="generation-running"
    aria-labelledby="generation-running-title"
  >
    <div class="generation-running__inner">
      <router-link
        class="generation-running__back"
        to="/generation/0"
      >
        <el-icon aria-hidden="true">
          <ArrowLeft />
        </el-icon>
        返回课程生成
      </router-link>

      <header class="generation-running__header">
        <div>
          <h1 id="generation-running-title">
            {{ pageTitle }}
          </h1>
          <p class="generation-running__goal">
            <strong>学习目标：</strong>
            <span v-if="goal">{{ goal }}</span>
            <span
              v-else
              class="generation-running__goal-skeleton"
              aria-label="学习目标加载中"
            />
          </p>
        </div>

        <button
          v-if="canCancel"
          type="button"
          class="generation-running__cancel"
          data-testid="cancel-generation"
          :disabled="cancelling"
          @click="emit('cancel')"
        >
          {{ cancelling ? '正在取消…' : '取消生成' }}
        </button>

        <button
          v-else-if="result?.status === 'completed'"
          type="button"
          class="generation-running__open-result"
          data-testid="open-generated-course"
          @click="emit('open-result', result.course_id)"
        >
          查看生成课程
        </button>
      </header>

      <div
        v-if="userAction"
        class="generation-running__notice"
        :data-action="userAction.code"
      >
        <span>{{ userAction.message }}</span>
        <button
          v-if="userAction.retryable"
          type="button"
          @click="emit('retry')"
        >
          重新读取
        </button>
      </div>

      <section class="generation-progress-status" aria-label="实际生成进度">
        <div class="generation-progress-status__copy">
          <div>
            <strong>{{ currentStageTitle }}</strong>
          </div>
          <b data-testid="generation-progress-value">{{ progressPercent }}%</b>
        </div>
        <div
          class="generation-progress-status__track"
          data-testid="generation-progress-bar"
          role="progressbar"
          aria-label="课程生成实际进度"
          :aria-valuenow="progressPercent"
          aria-valuemin="0"
          aria-valuemax="100"
        >
          <i :style="{ width: `${progressPercent}%` }" />
        </div>
      </section>

      <div class="generation-running__grid">
        <section
          class="generation-timeline-card"
          aria-label="课程生成进度"
        >
          <ol>
            <li
              v-for="(stage, index) in displayStages"
              :key="stage.key"
              data-testid="generation-stage"
              :data-state="stage.state"
              :class="`generation-stage--${stage.state}`"
            >
              <span
                class="generation-stage__marker"
                aria-hidden="true"
              >
                <el-icon v-if="stage.state === 'completed'"><Check /></el-icon>
              </span>
              <span
                v-if="index < displayStages.length - 1"
                class="generation-stage__connector"
                :class="{ 'generation-stage__connector--completed': stage.state === 'completed' }"
                aria-hidden="true"
              />
              <div class="generation-stage__content">
                <strong>{{ stage.title }}</strong>
                <p>{{ stage.description }}</p>
              </div>
            </li>
          </ol>

          <div class="generation-collaboration">
            <button
              type="button"
              data-testid="open-collaboration"
              @click="emit('open-collaboration')"
            >
              <el-icon aria-hidden="true">
                <Connection />
              </el-icon>
              查看多智能体协作详情
              <el-icon
                aria-hidden="true"
                class="generation-collaboration__arrow"
              >
                <ArrowRight />
              </el-icon>
            </button>
          </div>
        </section>

        <section
          class="generation-outline-card"
          aria-labelledby="generation-outline-title"
        >
          <h2 id="generation-outline-title">
            课程大纲
          </h2>

          <div
            class="generation-outline-card__list"
            :aria-busy="outlineSkeletonCount > 0"
          >
            <article
              v-for="(title, index) in outlineTitles"
              :key="`${index}-${title}`"
              class="generation-outline-row"
              data-testid="outline-row"
            >
              <span aria-hidden="true"><el-icon><Document /></el-icon></span>
              <strong>{{ title }}</strong>
            </article>

            <article
              v-for="index in outlineSkeletonCount"
              :key="`skeleton-${index}`"
              class="generation-outline-skeleton"
              data-testid="outline-skeleton"
              aria-hidden="true"
            >
              <span class="generation-outline-skeleton__icon" />
              <span class="generation-outline-skeleton__lines">
                <i />
                <i />
              </span>
            </article>
          </div>
        </section>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import {
  ArrowLeft,
  ArrowRight,
  Check,
  Connection,
  Document,
} from '@element-plus/icons-vue'
import type { GenerationUserAction } from '@/composables/useGenerationTask'
import type { GenerationStageCode } from '@/types/generation-source'
import { resolveVisualFixture } from '@/utils/visual-fixture'
import type {
  GenerationAgentSnapshot,
  GenerationResultSnapshot,
  GenerationTaskSnapshot,
} from './generation-panel-types'

interface DisplayStage {
  key: string
  title: string
  completedDescription: string
  currentDescription: string
  codes: GenerationStageCode[]
}

const props = withDefaults(defineProps<{
  task: GenerationTaskSnapshot
  agentProgress: GenerationAgentSnapshot[]
  result: GenerationResultSnapshot | null
  cancelling: boolean
  userAction?: GenerationUserAction | null
  goal: string
}>(), {
  userAction: null,
})

const emit = defineEmits<{
  cancel: []
  retry: []
  'open-result': [courseId: number]
  'open-collaboration': []
}>()

const route = useRoute()
const visualFixture = resolveVisualFixture(route.query?.__visual)

const baseStages: DisplayStage[] = [
  {
    key: 'goal',
    title: '理解学习目标',
    completedDescription: '已完成学习目标的解析与理解。',
    currentDescription: '正在解析你的学习目标……',
    codes: ['target_recognition'],
  },
  {
    key: 'profile',
    title: '分析画像与规划课程',
    completedDescription: '已完成学习画像分析与课程规划。',
    currentDescription: '正在根据你的学习基础确定课程结构……',
    codes: ['profile_diagnosis'],
  },
  {
    key: 'content',
    title: '检索知识并生成内容',
    completedDescription: '已完成知识检索与课程内容生成。',
    currentDescription: '正在检索知识并生成课程内容……',
    codes: ['retrieval', 'planning', 'content_generation'],
  },
  {
    key: 'assessment',
    title: '练习测评',
    completedDescription: '已完成练习与测评题目生成。',
    currentDescription: '正在生成练习与测评试题……',
    codes: ['assessment'],
  },
  {
    key: 'review',
    title: '质量审核',
    completedDescription: '已完成质量审核。',
    currentDescription: '正在审核课程内容的质量与完整性……',
    codes: ['review'],
  },
  {
    key: 'correction',
    title: '质量修正',
    completedDescription: '已完成质量修正。',
    currentDescription: '正在根据审核反馈执行必要的修正……',
    codes: ['correction'],
  },
  {
    key: 'decision',
    title: '协作决策',
    completedDescription: '已完成课程发布决策。',
    currentDescription: '正在让多智能体协作评估课程发布条件……',
    codes: ['decision'],
  },
  {
    key: 'completed',
    title: '课程发布',
    completedDescription: '已完成课程整理与发布。',
    currentDescription: '',
    codes: ['completed'],
  },
]

const stageDefinitions = computed(() => {
  const rawCodes = props.agentProgress?.map((agent) => String(agent.stage_code || '')).filter(Boolean) ?? []
  const currentCode = String(props.task.current_stage || '').trim()
  const hasCorrection = rawCodes.includes('correction') || currentCode === 'correction'
  const definitions = [...baseStages]
  if (!hasCorrection) {
    // Remove the correction stage from display when it's never triggered
    const corrIdx = definitions.findIndex((s) => s.key === 'correction')
    if (corrIdx >= 0) definitions.splice(corrIdx, 1)
  }
  return definitions
})

const currentStageIndex = computed(() => {
  if (props.task.status === 'completed') return stageDefinitions.value.length
  return stageDefinitions.value.findIndex((stage) => stage.codes.includes(props.task.current_stage))
})

const displayStages = computed(() => stageDefinitions.value.map((stage, index) => {
  let state: 'pending' | 'completed' | 'current' | 'failed' = 'pending'
  if (props.task.status === 'completed' || index < currentStageIndex.value) state = 'completed'
  if (index === currentStageIndex.value) {
    state = ['failed', 'cancelled'].includes(props.task.status) ? 'failed' : 'current'
  }

  const agent = props.agentProgress.find((item) => item.stage_code === props.task.current_stage)
  const description = state === 'completed'
    ? stage.completedDescription
    : state === 'current'
      ? agent?.summary || stage.currentDescription
      : state === 'failed'
        ? '生成在此阶段中断，请根据页面提示处理。'
        : '待开始'

  return { ...stage, state, description }
}))

const fixtureOutline = [
  '第1章 RAG是什么',
  '第2章 文档加载与文本分块',
  '第3章 Embedding与向量检索',
]

const outlineTitles = computed(() => {
  if (visualFixture === 'generation-running') return fixtureOutline
  return props.result?.course?.chapters
    ?.map((chapter) => chapter.title?.trim())
    .filter((title): title is string => Boolean(title))
    .slice(0, 7) ?? []
})

const outlineSkeletonCount = computed(() => (
  props.task.status === 'completed' ? 0 : Math.max(0, 7 - outlineTitles.value.length)
))

const canCancel = computed(() => ['created', 'running'].includes(props.task.status))
const progressPercent = computed(() => Math.min(100, Math.max(0, Math.round(props.task.progress || 0))))
const currentStageTitle = computed(() => (
  displayStages.value.find((stage) => stage.state === 'current')?.title
  || (props.task.status === 'completed' ? '课程已经生成完成' : '正在同步当前阶段')
))
const pageTitle = computed(() => (
  props.task.status === 'completed' ? '课程生成完成' : '正在为你生成课程'
))

</script>

<style scoped lang="scss">
.generation-running {
  min-height: calc(100vh - var(--ea-header-height) - var(--ea-footer-min-height));
  color: var(--ea-text-primary);
  background: #fff;
}

.generation-running__inner {
  width: min(var(--ea-generation-running-max-width), calc(100% - 40px));
  margin: 0 auto;
  padding-top: 39px;
}

.generation-running__back {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--ea-text-secondary);
  font-size: 15px;
  line-height: 20px;
}

.generation-running__back:hover {
  color: var(--ea-primary);
}

.generation-running__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
  margin-top: 19px;
}

.generation-running__header h1 {
  margin: 0;
  color: var(--ea-text-primary);
  font-size: 43px;
  font-weight: 700;
  line-height: 60px;
  letter-spacing: 0;
}

.generation-running__goal {
  display: flex;
  align-items: center;
  min-height: 24px;
  margin: 9px 0 0;
  color: var(--ea-text-secondary);
  font-size: 16px;
  line-height: 24px;
}

.generation-running__goal strong {
  color: var(--ea-text-secondary);
  font-weight: 500;
}

.generation-running__goal-skeleton {
  display: inline-block;
  width: 360px;
  height: 13px;
  border-radius: 5px;
  background: var(--ea-skeleton);
}

.generation-running__cancel,
.generation-running__open-result {
  min-width: 102px;
  height: 42px;
  margin-top: 13px;
  padding: 0 18px;
  color: var(--ea-text-secondary);
  font-size: 13px;
  border: 1px solid var(--ea-border-strong);
  border-radius: var(--ea-radius-control);
  background: #fff;
}

.generation-running__cancel:hover:not(:disabled) {
  color: var(--ea-primary);
  border-color: #b8cdfa;
}

.generation-running__cancel:disabled {
  cursor: not-allowed;
  opacity: 0.58;
}

.generation-running__open-result {
  color: #fff;
  border-color: var(--ea-primary);
  background: var(--ea-primary);
}

.generation-running__notice {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 40px;
  margin-top: 12px;
  padding: 8px 12px;
  color: #7c4a03;
  font-size: 12px;
  border: 1px solid #f6c96b;
  border-radius: var(--ea-radius-control);
  background: #fff8e7;
}

.generation-running__notice button {
  color: var(--ea-primary);
  font-weight: 600;
}

.generation-progress-status {
  margin-top: 18px;
  padding: 16px 18px;
  border: 1px solid #dce6fa;
  border-radius: var(--ea-radius-md);
  background: linear-gradient(110deg, #f6f9ff, #fff);
}

.generation-progress-status__copy {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 18px;
}

.generation-progress-status__copy div {
  min-width: 0;
}

.generation-progress-status__copy span,
.generation-progress-status__copy strong {
  display: block;
}

.generation-progress-status__copy span {
  color: var(--ea-text-tertiary);
  font-size: 11px;
}

.generation-progress-status__copy strong {
  margin-top: 3px;
  color: #24324a;
  font-size: 14px;
}

.generation-progress-status__copy b {
  color: var(--ea-primary);
  font-size: 22px;
  font-weight: 700;
}

.generation-progress-status__track {
  height: 7px;
  margin-top: 12px;
  overflow: hidden;
  border-radius: 999px;
  background: #e5ebf5;
}

.generation-progress-status__track i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, #0754fe, #4a85ff);
  transition: width 0.32s ease;
}

.generation-running__grid {
  display: grid;
  grid-template-columns: 0.84fr 1fr;
  gap: 24px;
  margin-top: 25px;
}

.generation-timeline-card,
.generation-outline-card {
  height: 596px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-md);
  background: #fff;
}

.generation-timeline-card {
  position: relative;
  padding: 45px 36px 0;
}

.generation-timeline-card ol {
  margin: 0;
  padding: 0;
}

.generation-timeline-card li {
  position: relative;
  min-height: 78px;
  padding-left: 59px;
  list-style: none;
}

.generation-stage__marker {
  position: absolute;
  top: 0;
  left: 0;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  color: #fff;
  font-size: 18px;
  border: 2px solid var(--ea-border-strong);
  border-radius: 50%;
  background: #fff;
}

.generation-stage--completed .generation-stage__marker {
  border-color: var(--ea-success);
  background: var(--ea-success);
}

.generation-stage--current .generation-stage__marker {
  border-color: var(--ea-primary);
  background: var(--ea-primary);
  box-shadow: 0 0 0 4px var(--ea-primary-soft);
}

.generation-stage--failed .generation-stage__marker {
  border-color: var(--ea-danger);
  background: var(--ea-danger);
}

.generation-stage__connector {
  position: absolute;
  top: 38px;
  left: 14px;
  width: 2px;
  height: 34px;
  border-left: 2px dashed #d0d7e2;
}

.generation-stage__connector--completed {
  border-left: 2px solid #86efac;
}

.generation-stage__content strong {
  display: block;
  color: #111827;
  font-size: 16px;
  font-weight: 600;
  line-height: 26px;
}

.generation-stage__content p {
  margin-top: 4px;
  color: var(--ea-text-secondary);
  font-size: 12px;
  line-height: 20px;
}

.generation-stage--current .generation-stage__content p {
  color: var(--ea-text-secondary);
}

.generation-stage--pending .generation-stage__content strong,
.generation-stage--pending .generation-stage__content p {
  color: var(--ea-text-secondary);
}

.generation-collaboration {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  min-height: 46px;
  padding: 0 28px;
  border-top: 1px solid var(--ea-border-light);
  background: #fff;
}

.generation-collaboration > button {
  display: flex;
  align-items: center;
  width: 100%;
  min-height: 45px;
  gap: 9px;
  color: #72809a;
  font-size: 12px;
  text-align: left;
}

.generation-collaboration__arrow {
  margin-left: auto;
}

.generation-outline-card {
  padding: 22px;
}

.generation-outline-card h2 {
  margin: 0;
  color: #111827;
  font-size: 16px;
  font-weight: 600;
  line-height: 26px;
}

.generation-outline-card__list {
  display: grid;
  gap: 9px;
  margin-top: 22px;
}

.generation-outline-row,
.generation-outline-skeleton {
  display: grid;
  grid-template-columns: 32px minmax(0, 1fr);
  align-items: center;
  height: 53px;
  gap: 12px;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-control);
  background: #fff;
}

.generation-outline-row {
  padding: 0 15px;
}

.generation-outline-row > span {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  color: var(--ea-primary);
  font-size: 18px;
  border-radius: 6px;
  background: var(--ea-primary-soft);
}

.generation-outline-row strong {
  overflow: hidden;
  color: #334155;
  font-size: 13px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.generation-outline-skeleton {
  padding: 0 13px;
}

.generation-outline-skeleton__icon {
  width: 32px;
  height: 32px;
  border-radius: 6px;
  background: var(--ea-skeleton);
}

.generation-outline-skeleton__lines {
  display: grid;
  gap: 8px;
}

.generation-outline-skeleton__lines i {
  display: block;
  width: 34%;
  height: 7px;
  border-radius: 5px;
  background: #e9edf2;
}

.generation-outline-skeleton__lines i:last-child {
  width: 50%;
}

@media (max-width: 1000px) {
  .generation-running__inner {
    width: calc(100% - 32px);
    padding-bottom: 32px;
  }

  .generation-running__header h1 {
    font-size: 38px;
  }

  .generation-running__grid {
    grid-template-columns: 1fr;
  }

  .generation-timeline-card,
  .generation-outline-card {
    height: auto;
    min-height: 548px;
  }
}

@media (max-width: 560px) {
  .generation-running__header h1 {
    font-size: 31px;
    line-height: 1.3;
  }

  .generation-running__header {
    align-items: flex-start;
    flex-direction: column;
  }

  .generation-running__cancel,
  .generation-running__open-result {
    margin-top: 0;
  }

  .generation-running__goal {
    align-items: flex-start;
    flex-wrap: wrap;
  }

  .generation-timeline-card {
    padding-right: 22px;
    padding-left: 22px;
  }
}
</style>
