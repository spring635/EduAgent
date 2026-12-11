<script setup lang="ts">
/**
 * Stage 10 互动模板：concept_demo（概念演示）。
 *
 * 只消费 widget_payload 与绑定 Block 的结构化内容，不新增知识事实；
 * 全部渲染走插值转义（无 v-html）。
 */
import { computed, ref } from 'vue'

const props = defineProps<{
  blockTitle: string
  payload: Record<string, unknown>
}>()

const emit = defineEmits<{
  completed: [result: { widget_type: string; block_id: string; step_count: number }]
}>()

const steps = computed<string[]>(() => {
  const raw = props.payload.steps
  if (!Array.isArray(raw)) return []
  return raw
    .filter((item): item is string => typeof item === 'string' && item.trim().length > 0)
    .map((item) => item.trim())
    .slice(0, 12)
})

const current = ref(0)
const done = ref(false)

function nextStep() {
  if (current.value < steps.value.length - 1) {
    current.value += 1
    return
  }
  done.value = true
  emit('completed', {
    widget_type: 'concept_demo',
    block_id: 'concept-demo',
    step_count: steps.value.length,
  })
}
</script>

<template>
  <section
    class="concept-demo"
    data-testid="widget-concept-demo"
  >
    <h3 class="concept-demo__title">
      {{ blockTitle }} — 概念演示
    </h3>
    <p
      v-if="steps.length === 0"
      class="concept-demo__empty"
    >
      该模板没有可演示的步骤内容。
    </p>
    <template v-else>
      <ol class="concept-demo__steps">
        <li
          v-for="(step, index) in steps"
          :key="index"
          class="concept-demo__step"
          :class="{ 'concept-demo__step--active': index === current, 'concept-demo__step--done': index < current }"
        >
          <span class="concept-demo__step-index">{{ index + 1 }}</span>
          <span class="concept-demo__step-text">{{ step }}</span>
        </li>
      </ol>
      <div class="concept-demo__controls">
        <button
          type="button"
          class="concept-demo__button"
          data-testid="concept-demo-next"
          :disabled="done"
          @click="nextStep"
        >
          {{ done ? '已完成' : current < steps.length - 1 ? '下一步' : '完成演示' }}
        </button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.concept-demo__title {
  margin: 0 0 12px;
  font-size: 16px;
  color: #1f2937;
}
.concept-demo__steps {
  list-style: none;
  margin: 0 0 16px;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.concept-demo__step {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  background: #f9fafb;
  color: #6b7280;
  transition: background 0.2s;
}
.concept-demo__step--active {
  border-color: #2563eb;
  background: #eff6ff;
  color: #1e3a8a;
}
.concept-demo__step--done {
  border-color: #d1fae5;
  background: #ecfdf5;
  color: #065f46;
}
.concept-demo__step-index {
  flex: none;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: #e5e7eb;
  color: #374151;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 600;
}
.concept-demo__step--active .concept-demo__step-index {
  background: #2563eb;
  color: #fff;
}
.concept-demo__empty {
  color: #6b7280;
  font-size: 14px;
}
.concept-demo__button {
  padding: 8px 18px;
  border: none;
  border-radius: 6px;
  background: #2563eb;
  color: #fff;
  font-size: 14px;
  cursor: pointer;
}
.concept-demo__button:disabled {
  background: #9ca3af;
  cursor: not-allowed;
}
</style>
