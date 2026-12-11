<script setup lang="ts">
/**
 * Stage 10 Web Player（docs/designs/stage10-scene-action-web-player-schema-v1.md §4/§7）。
 *
 * 职责：
 * - 播放器状态机：NOT_STARTED → PLAYING ⇄ PAUSED → COMPLETED（ERROR/TERMINAL 由异常路径表达）；
 * - 按 Action 时间线逐步播放；Action 执行前做白名单/来源/绑定校验，非白名单不执行并提示；
 * - 暂停/恢复/跳转；刷新后从服务端进度恢复（revision 不匹配 → 不续播，降级静态阅读）；
 * - widget 互动模板（concept_demo / retrieval_flow_sort / citation_check）只消费已有内容；
 * - 未知 Action、失败 Action 显式降级为静态 Block 阅读，不丢主课程。
 *
 * 安全：全部渲染走插值转义（无 v-html）；不执行任意脚本。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useUserStore } from '@/stores/user'

import {
  isActionType,
  isKnowledgeActionPlayable,
  getCourseSceneDetail,
  saveSceneProgress,
  recordSceneEvent,
  type ProgressStatus,
  type SceneDetail,
  type SceneRequestContext,
  type TypedSceneAction,
} from '@/api/scenePlayer'
import ConceptDemoWidget from './widgets/ConceptDemoWidget.vue'
import RetrievalFlowSortWidget from './widgets/RetrievalFlowSortWidget.vue'
import CitationCheckWidget from './widgets/CitationCheckWidget.vue'
import { getCourseContentBlocks, type BlockProjection } from '@/api/typedBlock'
import { TypedBlockRenderer } from '@/components/courseware'

const props = defineProps<{
  courseId: number
  sceneId: string
  scope?: 'formal' | 'demo' | 'test'
}>()

const emit = defineEmits<{
  'progress-changed': [status: ProgressStatus, position: number]
  'action-rejected': [actionId: string, reason: string]
}>()

const SCOPE = computed<'formal' | 'demo' | 'test'>(() => props.scope ?? 'demo')
const userStore = useUserStore()
const userId = computed(() => {
  const info = userStore.userInfo
  if (info && typeof info.id === 'number' && info.id > 0) return info.id
  return 0
})

const detail = ref<SceneDetail | null>(null)
const loadError = ref('')
const playerState = ref<'loading' | 'playing' | 'paused' | 'completed' | 'error'>('loading')
const currentActionIndex = ref(0)
const rejectedActions = ref<{ action_id: string; reason: string }[]>([])
const degradedToStatic = ref(false)
const staticBlocks = ref<BlockProjection[]>([])
const generation = ref(0)
const syncWarning = ref('')

const context = computed<SceneRequestContext>(() => ({
  courseId: props.courseId,
  scope: SCOPE.value,
}))

const actions = computed<TypedSceneAction[]>(() => detail.value?.actions ?? [])
const currentAction = computed<TypedSceneAction | null>(() => (
  actions.value[currentActionIndex.value] ?? null
))

/**
 * `position` is the persisted Action identity within a Scene.  It is not an
 * array index: contracts require uniqueness but deliberately permit gaps.
 */
function currentActionPosition(): number {
  return currentAction.value?.position ?? 0
}

function lastCompletedActionPosition(): number {
  return actions.value[currentActionIndex.value - 1]?.position ?? 0
}

const canResume = computed(() => detail.value?.resume_available === true)

function requestContext() {
  return context.value
}

/** Action 可执行性：白名单 + 来源继承（知识性 Action 必须携带 anchor 或 knowledge_insufficient）。 */
function validateAction(action: TypedSceneAction): string | null {
  if (!isActionType(action.action_type)) {
    return `action_type ${action.action_type} 不在白名单内`
  }
  if (!isKnowledgeActionPlayable(action)) {
    return '知识性 Action 缺少 canonical 来源且未标记知识不足'
  }
  if (action.scene_revision_hash !== (detail.value?.scene.content_revision_hash ?? '')) {
    return 'Action 绑定的 Scene revision 与当前内容不一致（内容已更新，旧 Action 失效）'
  }
  return null
}

/** 上报互动学习事件；失败必须显式披露，不能伪装成已同步。 */
async function reportEvent(
  eventType: string,
  extra?: Partial<Record<string, string | number | boolean | null>>,
) {
  if (!detail.value) return
  if (userId.value < 1) return
  const action = currentAction.value
  try {
    await recordSceneEvent(requestContext(), {
      schema_version: 'scene.event.v1',
      user_id: userId.value,
      course_id: props.courseId,
      scene_id: props.sceneId,
      event_type: eventType,
      // 幂等键 = scene + event_type + revision + persisted action position：同一动作在同一
      // revision 下只记录一次（不掺入 Date.now()，否则后端去重永不生效；
      // 重试/双击由服务端按幂等键去重）。
      idempotency_key: `scene-${props.sceneId}-${eventType}-${detail.value.scene.content_revision_hash ?? ''}-${action?.position ?? 'none'}`,
      scene_revision_hash: detail.value.scene.content_revision_hash ?? '',
      action_id: action?.action_id ?? null,
      action_type: action?.action_type ?? null,
      position: action?.position ?? null,
      block_id: detail.value.scene.blocks[0]?.block_id ?? null,
      execution_mode: detail.value.scene.execution_mode,
      provider_role: detail.value.scene.provider_role,
      data_scope: detail.value.scene.data_scope,
      ...extra,
    })
  } catch (error) {
    syncWarning.value = error instanceof Error
      ? `学习事件未同步：${error.message}`
      : '学习事件未同步；请在网络恢复后重新打开本场景。'
  }
}

function runAction(action: TypedSceneAction): void {
  const reason = validateAction(action)
  if (reason !== null) {
    rejectedActions.value = [...rejectedActions.value, { action_id: action.action_id, reason }]
    emit('action-rejected', action.action_id, reason)
    // 拒绝执行不上报为执行事件（避免伪行为记录）
    advance()
    return
  }
  void reportEvent('scene_action_executed', { action_id: action.action_id, action_type: action.action_type })
  // widget 型 Action 由模板组件展示，等待用户完成；其余 Action 直接推进
  if (action.action_type !== 'widget') {
    advance()
  }
}

function advance() {
  if (currentActionIndex.value < actions.value.length - 1) {
    currentActionIndex.value += 1
    autoSkipInvalid()
    return
  }
  // 存在被拒绝的 Action 时保留在播放状态展示原因，不直接 complete
  if (rejectedActions.value.length > 0) {
    return
  }
  complete()
}

function complete() {
  playerState.value = 'completed'
  const completedPosition = currentActionPosition()
  emit('progress-changed', 'COMPLETED', completedPosition)
  void reportEvent('scene_completed')
  void persistProgress('COMPLETED', completedPosition)
}

function pause() {
  if (playerState.value === 'playing') {
    playerState.value = 'paused'
    const completedPosition = lastCompletedActionPosition()
    emit('progress-changed', 'PAUSED', completedPosition)
    void persistProgress('PAUSED', completedPosition)
  }
}

function resume() {
  if (playerState.value === 'paused' || playerState.value === 'loading') {
    playerState.value = 'playing'
    emit('progress-changed', 'PLAYING', lastCompletedActionPosition())
  }
}

function restart() {
  // 终态进度不可逆；重开必须使用更高代际，且幂等键也必须包含它。
  generation.value += 1
  currentActionIndex.value = 0
  rejectedActions.value = []
  degradedToStatic.value = false
  playerState.value = 'playing'
  emit('progress-changed', 'PLAYING', 0)
  void persistProgress('PLAYING', 0)
}

function gotoAction(index: number) {
  if (index < 0 || index >= actions.value.length) return
  currentActionIndex.value = index
  playerState.value = 'playing'
  emit('progress-changed', 'PLAYING', currentActionPosition())
}

async function persistProgress(status: ProgressStatus, position: number) {
  if (!detail.value) return
  // 未登录（无 user id）无法保存进度：静默跳过（进度保存在服务端要求认证）
  if (userId.value < 1) return
  try {
    await saveSceneProgress(requestContext(), {
      schema_version: 'player.progress.v1',
      user_id: userId.value,
      course_id: props.courseId,
      scene_id: props.sceneId,
      scene_revision_hash: detail.value.scene.content_revision_hash ?? '',
      status,
      last_action_position: position,
      last_block_id: detail.value.scene.blocks[0]?.block_id ?? null,
      generation: generation.value,
      idempotency_key: `scene-${props.sceneId}-${generation.value}-${status}-${position}-${detail.value.scene.content_revision_hash ?? ''}`,
      execution_mode: detail.value.scene.execution_mode,
      provider_role: detail.value.scene.provider_role,
      data_scope: detail.value.scene.data_scope,
    })
  } catch (error) {
    syncWarning.value = error instanceof Error
      ? `学习进度未同步：${error.message}`
      : '学习进度未同步；请在网络恢复后重新打开本场景。'
  }
}

/** widget 完成回调：记录事件后推进 */
function onWidgetCompleted(result: { widget_type: string; correct?: boolean }) {
  void reportEvent('widget_completed', {
    widget_type: result.widget_type,
    block_id: detail.value?.scene.blocks[0]?.block_id ?? null,
  })
  void reportEvent('widget_attempt', {
    widget_type: result.widget_type,
    block_id: detail.value?.scene.blocks[0]?.block_id ?? null,
    correct: result.correct === true,
    attempts: 1,
  })
  emit('progress-changed', 'PLAYING', currentActionPosition())
  advance()
}

/** 互动失败/异常 → 降级为静态 Block 阅读（主课程不丢；审查 #9 P0 修复：拉取真实 Block 内容） */
async function degradeToStatic() {
  degradedToStatic.value = true
  playerState.value = 'playing'
  staticBlocks.value = []
  if (!detail.value) return
  const refs = detail.value.scene.blocks ?? []
  if (refs.length === 0) return
  try {
    const response = await getCourseContentBlocks(props.courseId, SCOPE.value)
    const wanted = new Set(refs.map((r) => r.block_id))
    staticBlocks.value = (response.blocks ?? []).filter((b) => wanted.has(b.block.block_id))
  } catch {
    // blocks 拉取失败时保留降级提示（静态阅读仍可用）
  }
}

const widgetPayload = computed<Record<string, unknown>>(() => {
  const action = currentAction.value
  if (action?.action_type !== 'widget') return {}
  const payload = action.payload
  return payload.action_type === 'widget' ? payload.widget_payload ?? {} : {}
})

const currentWidgetType = computed(() => {
  const action = currentAction.value
  if (action?.action_type !== 'widget') return null
  const payload = action.payload
  return payload.action_type === 'widget' ? payload.widget_type : null
})

const currentBlockText = computed(() => {
  const action = currentAction.value
  if (!action || action.action_type !== 'widget') return ''
  const payload = action.payload
  return payload.action_type === 'widget' ? '' : ''
})

async function load() {
  playerState.value = 'loading'
  loadError.value = ''
  try {
    detail.value = await getCourseSceneDetail(requestContext(), props.sceneId)
    generation.value = detail.value.resume_generation
    syncWarning.value = ''
    // 续播：revision 匹配时从 last_action_position 恢复
    if (canResume.value && detail.value.last_action_position > 0) {
      const nextActionIndex = actions.value.findIndex(
        (action) => action.position > detail.value!.last_action_position,
      )
      if (nextActionIndex >= 0) {
        currentActionIndex.value = nextActionIndex
      } else {
        // The persisted revision is current but every Action has already been
        // completed.  Do not wrap to array index zero and replay old content.
        playerState.value = 'completed'
        return
      }
    }
    playerState.value = 'playing'
    // 加载后自动校验当前 Action：不可执行（旧 revision/非白名单/无来源）→ 记录并跳过
    autoSkipInvalid()
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '加载场景失败'
    playerState.value = 'error'
  }
}

/** 若当前 Action 校验失败：记录拒绝并跳过（不执行，静态阅读继续）。 */
function autoSkipInvalid() {
  const action = currentAction.value
  if (!action) return
  const reason = validateAction(action)
  if (reason !== null) {
    rejectedActions.value = [...rejectedActions.value, { action_id: action.action_id, reason }]
    emit('action-rejected', action.action_id, reason)
    advance()
  }
}

watch(() => [props.courseId, props.sceneId], () => {
  void load()
})

onMounted(() => {
  void load()
})

defineExpose({
  pause,
  resume,
  restart,
  gotoAction,
  degradeToStatic,
  state: playerState,
})
</script>

<template>
  <section
    class="scene-player"
    data-testid="scene-player"
    aria-label="场景播放器"
  >
    <header class="scene-player__header">
      <div class="scene-player__identity">
        <h2 class="scene-player__title">
          {{ detail?.scene.title ?? '场景' }}
        </h2>
        <span
          v-if="detail"
          class="scene-player__source"
          :class="`scene-player__source--${detail.scene.execution_mode}`"
          data-testid="scene-player-source"
        >
          {{ detail.scene.execution_mode }}
        </span>
        <span
          v-if="detail?.scene.legacy"
          class="scene-player__legacy"
        >旧课件投影</span>
      </div>
      <div class="scene-player__counter">
        {{ actions.length > 0 ? currentActionIndex + 1 : 0 }} / {{ actions.length }}
      </div>
    </header>

    <p
      v-if="syncWarning"
      class="scene-player__sync-warning"
      role="status"
      data-testid="scene-player-sync-warning"
    >
      {{ syncWarning }}
    </p>

    <div
      v-if="loadError"
      class="scene-player__error"
      role="alert"
      data-testid="scene-player-error"
    >
      <p>{{ loadError }}</p>
    </div>

    <div
      v-else-if="playerState === 'completed'"
      class="scene-player__completed"
      data-testid="scene-player-completed"
    >
      <p>本场景播放完成。</p>
      <button
        type="button"
        class="scene-player__button"
        @click="restart"
      >
        重新播放
      </button>
    </div>

    <div
      v-else-if="playerState === 'error'"
      class="scene-player__error"
      role="alert"
      data-testid="scene-player-error"
    >
      <p>{{ loadError }}</p>
    </div>

    <div
      v-else
      class="scene-player__stage"
    >
      <!-- 静态降级视图：未知/失败 Action 或未续播时展示当前 Block 静态内容 -->
      <div
        v-if="degradedToStatic"
        class="scene-player__static"
        data-testid="scene-player-static"
      >
        <p class="scene-player__static-tip">
          互动动作不可用，已降级为静态阅读（内容不受影响）。
        </p>
        <!-- 审查 #9（P0）修复：静态降级渲染真实 Typed Block 内容 -->
        <div v-if="staticBlocks.length > 0" class="scene-player__static-blocks">
          <TypedBlockRenderer
            v-for="block in staticBlocks"
            :key="block.block.block_id"
            :projection="block"
          />
        </div>
        <button
          type="button"
          class="scene-player__button"
          @click="degradedToStatic = false"
        >
          继续尝试互动
        </button>
      </div>

      <template v-else-if="currentAction">
        <!-- speech / highlight / step / ask / check：展示动作内容（插值转义） -->
        <div
          v-if="currentAction.action_type === 'speech'"
          class="scene-player__action"
          data-testid="scene-player-speech"
        >
          <p class="scene-player__action-text">
            {{ currentAction.payload.action_type === 'speech' ? currentAction.payload.text : '' }}
          </p>
          <p
            v-if="currentAction.knowledge_insufficient"
            class="scene-player__insufficient"
          >
            知识不足：该讲解无来源支撑（仅作提示）
          </p>
        </div>

        <div
          v-else-if="currentAction.action_type === 'step'"
          class="scene-player__action"
          data-testid="scene-player-step"
        >
          <p class="scene-player__action-text">
            步骤 {{ currentAction.payload.action_type === 'step' ? currentAction.payload.step_no : '' }}
            / {{ currentAction.payload.action_type === 'step' ? currentAction.payload.total_steps : '' }}
          </p>
        </div>

        <div
          v-else-if="currentAction.action_type === 'ask'"
          class="scene-player__action"
          data-testid="scene-player-ask"
        >
          <p class="scene-player__action-text">
            {{ currentAction.payload.action_type === 'ask' ? currentAction.payload.question : '' }}
          </p>
          <ul
            v-if="currentAction.payload.action_type === 'ask'"
            class="scene-player__options"
          >
            <li
              v-for="(option, index) in currentAction.payload.options ?? []"
              :key="index"
              class="scene-player__option"
            >
              {{ option }}
            </li>
          </ul>
        </div>

        <div
          v-else-if="currentAction.action_type === 'check'"
          class="scene-player__action"
          data-testid="scene-player-check"
        >
          <p class="scene-player__action-text">
            检查：{{ currentAction.payload.action_type === 'check' ? currentAction.payload.check_target : '' }}
          </p>
        </div>

        <div
          v-else-if="currentAction.action_type === 'highlight'"
          class="scene-player__action"
          data-testid="scene-player-highlight"
        >
          <p class="scene-player__action-text">
            高亮：{{ currentAction.payload.action_type === 'highlight' ? currentAction.payload.highlight_key : '' }}
          </p>
        </div>

        <div
          v-else-if="currentAction.action_type === 'branch'"
          class="scene-player__action"
          data-testid="scene-player-branch"
        >
          <p class="scene-player__action-text">
            请选择分支：
          </p>
          <ul
            v-if="currentAction.payload.action_type === 'branch'"
            class="scene-player__options"
          >
            <li
              v-for="(branch, index) in currentAction.payload.branches"
              :key="index"
              class="scene-player__option"
            >
              {{ branch.label }}（{{ branch.target_kind }}: {{ branch.target_id }}）
            </li>
          </ul>
        </div>

        <!-- widget 互动模板 -->
        <ConceptDemoWidget
          v-else-if="currentWidgetType === 'concept_demo'"
          :block-title="detail?.scene.title ?? ''"
          :payload="widgetPayload"
          @completed="onWidgetCompleted"
        />
        <RetrievalFlowSortWidget
          v-else-if="currentWidgetType === 'retrieval_flow_sort'"
          :block-title="detail?.scene.title ?? ''"
          :payload="widgetPayload"
          @completed="onWidgetCompleted"
        />
        <CitationCheckWidget
          v-else-if="currentWidgetType === 'citation_check'"
          :block-title="detail?.scene.title ?? ''"
          :block-text="currentBlockText"
          :has-source-anchor="Boolean(currentAction?.canonical_source_anchor)"
          :knowledge-insufficient="currentAction?.knowledge_insufficient === true"
          @completed="onWidgetCompleted"
        />

        <p
          v-else
          class="scene-player__unknown"
        >
          该动作类型不受支持，已跳过。
        </p>

        <div class="scene-player__controls">
          <button
            v-if="currentAction.action_type !== 'widget' && currentAction"
            type="button"
            class="scene-player__button"
            data-testid="scene-player-next"
            @click="runAction(currentAction)"
          >
            下一步
          </button>
          <button
            v-if="currentAction.action_type === 'whiteboard'"
            type="button"
            class="scene-player__button scene-player__button--ghost"
            @click="degradeToStatic"
          >
            降级为静态阅读
          </button>
        </div>
      </template>

      <p
        v-else
        class="scene-player__unknown"
      >
        该场景没有可播放的动作，请静态阅读。
      </p>

      <div
        v-if="rejectedActions.length > 0"
        class="scene-player__rejected"
        data-testid="scene-player-rejected"
      >
        <p class="scene-player__rejected-title">
          已跳过 {{ rejectedActions.length }} 个不受支持的动作：
        </p>
        <ul class="scene-player__rejected-list">
          <li
            v-for="item in rejectedActions"
            :key="item.action_id"
          >
            {{ item.action_id }}：{{ item.reason }}
          </li>
        </ul>
      </div>
    </div>

    <footer class="scene-player__footer">
      <button
        type="button"
        class="scene-player__button scene-player__button--ghost"
        data-testid="scene-player-pause"
        :disabled="playerState !== 'playing'"
        @click="pause"
      >
        暂停
      </button>
      <button
        type="button"
        class="scene-player__button scene-player__button--ghost"
        data-testid="scene-player-resume"
        :disabled="playerState !== 'paused'"
        @click="resume"
      >
        恢复
      </button>
    </footer>
  </section>
</template>

<style scoped>
.scene-player {
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  background: #fff;
  overflow: hidden;
}
.scene-player__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 18px;
  border-bottom: 1px solid #e5e7eb;
  background: #f9fafb;
}
.scene-player__identity {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.scene-player__title {
  margin: 0;
  font-size: 17px;
  color: #1f2937;
}
.scene-player__source {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 999px;
  background: #e5e7eb;
  color: #374151;
}
.scene-player__source--seed {
  background: #fef3c7;
  color: #92400e;
}
.scene-player__source--unknown {
  background: #f3f4f6;
  color: #6b7280;
}
.scene-player__legacy {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 999px;
  background: #e0e7ff;
  color: #3730a3;
}
.scene-player__counter {
  font-size: 13px;
  color: #6b7280;
}
.scene-player__stage {
  padding: 18px;
  min-height: 160px;
}
.scene-player__action {
  margin-bottom: 14px;
}
.scene-player__action-text {
  margin: 0;
  font-size: 15px;
  color: #1f2937;
  line-height: 1.7;
}
.scene-player__insufficient {
  margin: 8px 0 0;
  font-size: 13px;
  color: #92400e;
}
.scene-player__options {
  margin: 10px 0 0;
  padding-left: 20px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.scene-player__option {
  font-size: 14px;
  color: #374151;
}
.scene-player__unknown {
  font-size: 14px;
  color: #6b7280;
}
.scene-player__controls {
  display: flex;
  gap: 8px;
  margin-top: 14px;
}
.scene-player__button {
  padding: 8px 16px;
  border: none;
  border-radius: 6px;
  background: #2563eb;
  color: #fff;
  font-size: 14px;
  cursor: pointer;
}
.scene-player__button--ghost {
  background: #fff;
  color: #374151;
  border: 1px solid #d1d5db;
}
.scene-player__button:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.scene-player__footer {
  display: flex;
  gap: 8px;
  padding: 12px 18px;
  border-top: 1px solid #e5e7eb;
}
.scene-player__static {
  padding: 14px;
  border: 1px dashed #d1d5db;
  border-radius: 8px;
  background: #f9fafb;
  margin-bottom: 14px;
}
.scene-player__static-tip {
  margin: 0 0 10px;
  font-size: 14px;
  color: #374151;
}
.scene-player__static-blocks {
  margin: 10px 0 14px;
}
.scene-player__static-block {
  padding: 12px 14px;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  background: #ffffff;
  margin-bottom: 10px;
}
.scene-player__static-block-title {
  margin: 0 0 6px;
  font-size: 14px;
  font-weight: 600;
  color: #111827;
}
.scene-player__static-block-body {
  margin: 0;
  font-size: 13px;
  line-height: 1.7;
  color: #374151;
  white-space: pre-wrap;
}
.scene-player__rejected {
  margin-top: 16px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #fffbeb;
  border: 1px solid #fde68a;
}
.scene-player__rejected-title {
  margin: 0 0 6px;
  font-size: 13px;
  font-weight: 600;
  color: #92400e;
}
.scene-player__rejected-list {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
  color: #92400e;
}
.scene-player__error {
  padding: 18px;
  color: #991b1b;
}
.scene-player__sync-warning {
  margin: 12px 18px 0;
  padding: 10px 12px;
  border: 1px solid #f59e0b;
  border-radius: 8px;
  background: #fffbeb;
  color: #92400e;
  font-size: 13px;
}
.scene-player__completed {
  padding: 24px;
  text-align: center;
}
.scene-player__completed p {
  margin: 0 0 14px;
  font-size: 15px;
  color: #065f46;
}
</style>
