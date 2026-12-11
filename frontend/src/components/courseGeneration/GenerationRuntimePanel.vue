<template>
  <section
    v-if="runtime || offline"
    class="runtime-panel"
    :class="{ 'runtime-panel--offline': offline }"
    data-testid="generation-runtime-panel"
    aria-live="polite"
  >
    <div class="runtime-panel__lead">
      <span class="runtime-panel__eyebrow">持久化运行时</span>
      <strong data-testid="runtime-lifecycle">{{ lifecycleLabel }}</strong>
      <span
        class="runtime-panel__signal"
        aria-hidden="true"
      />
    </div>

    <dl
      v-if="runtime"
      class="runtime-panel__metrics"
    >
      <div data-testid="runtime-checkpoint">
        <dt>检查点</dt>
        <dd>{{ checkpointLabel }}</dd>
      </div>
      <div>
        <dt>执行 / 恢复</dt>
        <dd>{{ runtime.attempt_count }} / {{ runtime.recovery_count }}</dd>
      </div>
      <div data-testid="runtime-provider-budget">
        <dt>模型请求预算</dt>
        <dd>{{ budgetLabel(runtime.budget.provider_requests) }}</dd>
      </div>
      <div data-testid="runtime-repair-budget">
        <dt>结构修复预算</dt>
        <dd>{{ budgetLabel(runtime.budget.model_repairs) }}</dd>
      </div>
      <div
        data-testid="runtime-deadline"
        :class="{ 'runtime-panel__metric--alert': deadlineExpired }"
      >
        <dt>固定期限</dt>
        <dd>{{ deadlineLabel }}</dd>
      </div>
      <div>
        <dt>最近心跳</dt>
        <dd>{{ compactTime(runtime.heartbeat_at) }}</dd>
      </div>
    </dl>

    <div class="runtime-panel__tail">
      <ol
        v-if="recentEvents.length"
        class="runtime-panel__events"
        aria-label="最近运行时事件"
      >
        <li
          v-for="event in recentEvents"
          :key="event.event_id"
        >
          <span>#{{ event.event_id }}</span>
          {{ eventLabel(event.event_type) }}
          <small v-if="event.stage_code">{{ event.stage_code }}</small>
        </li>
      </ol>
      <p
        v-else
        class="runtime-panel__empty"
      >
        {{ offline ? '已离线；服务端任务不会因页面断线而丢失。' : '等待首个运行时事件。' }}
      </p>

      <button
        v-if="runtime?.can_resume"
        type="button"
        class="runtime-panel__resume"
        data-testid="resume-generation-task"
        :disabled="resuming || offline"
        @click="$emit('resume')"
      >
        {{ resuming ? '正在重新调度…' : '从检查点重新调度' }}
      </button>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type {
  GenerationRuntimeBudgetCounter,
  GenerationRuntimeEvent,
  GenerationRuntimeEventType,
  GenerationRuntimeSummary,
} from '@/api/generation'

const props = defineProps<{
  runtime?: GenerationRuntimeSummary | null
  events: GenerationRuntimeEvent[]
  offline: boolean
  resuming: boolean
}>()

defineEmits<{ resume: [] }>()

const lifecycleLabel = computed(() => {
  if (props.offline) return '离线暂停刷新'
  const labels: Record<GenerationRuntimeSummary['lifecycle'], string> = {
    queued: '已排队',
    running: '持久执行中',
    recovering: '正在恢复执行',
    terminal: '运行时已终结',
  }
  return props.runtime ? labels[props.runtime.lifecycle] : '等待连接'
})

const checkpointLabel = computed(() => {
  const checkpoint = props.runtime?.checkpoint
  if (!checkpoint) return '尚未形成'
  return `${checkpoint.stage_code} · #${checkpoint.sequence}`
})

const deadlineExpired = computed(() => {
  const deadline = props.runtime?.deadline_at
  if (!deadline) return false
  const timestamp = Date.parse(deadline)
  return Number.isFinite(timestamp) && timestamp <= Date.now()
})

const deadlineLabel = computed(() => {
  const deadline = props.runtime?.deadline_at
  if (!deadline) return '未设置'
  return deadlineExpired.value ? `已到期 · ${compactTime(deadline)}` : compactTime(deadline)
})

const recentEvents = computed(() => props.events.slice(-3).reverse())

function budgetLabel(counter: GenerationRuntimeBudgetCounter) {
  return `${counter.used} / ${counter.limit}`
}

function compactTime(value: string | null) {
  if (!value) return '暂无'
  const timestamp = Date.parse(value)
  if (!Number.isFinite(timestamp)) return '时间不可用'
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(timestamp)
}

function eventLabel(eventType: GenerationRuntimeEventType) {
  const labels: Record<string, string> = {
    task_created: '任务已持久化',
    task_claimed: 'Worker 已认领',
    lease_transferred: '租约已转移',
    stage_started: '阶段开始',
    checkpoint_saved: '检查点已保存',
    budget_exhausted: '预算已用尽',
    task_resumed: '任务已重新调度',
    task_completed: '任务已完成',
    task_failed: '任务已失败',
    task_cancelled: '任务已取消',
  }
  return labels[eventType] ?? eventType
}
</script>

<style scoped>
.runtime-panel {
  display: grid;
  grid-template-columns: minmax(155px, 0.7fr) minmax(420px, 2fr) minmax(250px, 1fr);
  align-items: center;
  gap: 18px;
  margin-bottom: 16px;
  border: 1px solid #b7d4f6;
  border-radius: 16px;
  background:
    linear-gradient(110deg, rgba(236, 253, 250, 0.88), rgba(239, 246, 255, 0.96)),
    #fff;
  padding: 13px 16px;
  box-shadow: 0 10px 26px rgba(15, 67, 122, 0.07);
}

.runtime-panel--offline {
  border-color: #f2c36d;
  background: #fff8e7;
}

.runtime-panel__lead {
  position: relative;
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
  padding-left: 15px;
}

.runtime-panel__eyebrow {
  color: #5a6c85;
  font-size: 10px;
  font-weight: 900;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.runtime-panel__lead strong {
  overflow: hidden;
  color: #073d56;
  font-size: 14px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.runtime-panel__signal {
  position: absolute;
  top: 7px;
  left: 0;
  width: 7px;
  height: 22px;
  border-radius: 999px;
  background: #14b8a6;
  box-shadow: 0 0 0 4px rgba(20, 184, 166, 0.12);
}

.runtime-panel--offline .runtime-panel__signal {
  background: #d97706;
  box-shadow: 0 0 0 4px rgba(217, 119, 6, 0.12);
}

.runtime-panel__metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 9px 14px;
  margin: 0;
}

.runtime-panel__metrics div {
  min-width: 0;
}

.runtime-panel__metrics dt {
  color: #718096;
  font-size: 10px;
  font-weight: 800;
}

.runtime-panel__metrics dd {
  overflow: hidden;
  margin: 2px 0 0;
  color: #193b63;
  font-size: 12px;
  font-weight: 800;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.runtime-panel__metric--alert dd {
  color: #b45309;
}

.runtime-panel__tail {
  display: flex;
  min-width: 0;
  align-items: flex-end;
  justify-content: space-between;
  gap: 10px;
}

.runtime-panel__events {
  min-width: 0;
  margin: 0;
  padding: 0;
  color: #36546f;
  font-size: 10px;
  list-style: none;
}

.runtime-panel__events li {
  overflow: hidden;
  margin-top: 2px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.runtime-panel__events span {
  color: #0f766e;
  font-weight: 900;
}

.runtime-panel__events small {
  color: #718096;
}

.runtime-panel__empty {
  margin: 0;
  color: #6d5a31;
  font-size: 11px;
  line-height: 1.4;
}

.runtime-panel__resume {
  flex: 0 0 auto;
  border: 1px solid #0f766e;
  border-radius: 10px;
  background: #0f766e;
  padding: 8px 10px;
  color: #fff;
  font-size: 11px;
  font-weight: 900;
  cursor: pointer;
}

.runtime-panel__resume:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

@media (max-width: 1180px) {
  .runtime-panel {
    grid-template-columns: 180px minmax(0, 1fr);
  }

  .runtime-panel__tail {
    grid-column: 1 / -1;
    align-items: center;
  }
}

@media (max-width: 720px) {
  .runtime-panel {
    grid-template-columns: 1fr;
  }

  .runtime-panel__metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .runtime-panel__tail {
    grid-column: auto;
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
