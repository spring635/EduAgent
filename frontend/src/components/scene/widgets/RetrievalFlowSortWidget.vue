<script setup lang="ts">
/**
 * Stage 10 互动模板：retrieval_flow_sort（检索流程排序）。
 *
 * 用户把乱序步骤排序，对照绑定 Block 的正确顺序校验；仅展示对/错反馈，
 * 不投影掌握状态。全部渲染走插值转义（无 v-html）。
 */
import { computed, ref } from 'vue'

const props = defineProps<{
  blockTitle: string
  payload: Record<string, unknown>
}>()

const emit = defineEmits<{
  completed: [result: { widget_type: string; block_id: string; correct: boolean; attempts: number }]
}>()

/** 正确顺序（来自 payload 或默认 RAG 流程顺序）。 */
const correctOrder = computed<string[]>(() => {
  const raw = props.payload.correct_order
  if (!Array.isArray(raw)) {
    return ['文档加载', '文本切片', '向量化', '召回', '重排']
  }
  const items = raw
    .filter((item): item is string => typeof item === 'string' && item.trim().length > 0)
    .map((item) => item.trim())
    .slice(0, 12)
  return items.length >= 2 ? items : ['文档加载', '文本切片', '向量化', '召回', '重排']
})

/** 乱序列表：若 payload 提供 shuffled 则用之，否则默认乱序。 */
const shuffled = computed<string[]>(() => {
  const raw = props.payload.shuffled
  if (Array.isArray(raw)) {
    const items = raw
      .filter((item): item is string => typeof item === 'string' && item.trim().length > 0)
      .map((item) => item.trim())
      .slice(0, 12)
    if (items.length === correctOrder.value.length) return items
  }
  return [...correctOrder.value].sort(() => (Math.random() > 0.5 ? 1 : -1))
})

const order = ref<string[]>([])
const attempts = ref(0)
const result = ref<'idle' | 'correct' | 'wrong'>('idle')

function moveItem(from: number, to: number) {
  if (from === to || from < 0 || to < 0 || from >= order.value.length || to >= order.value.length) return
  const next = [...order.value]
  const [item] = next.splice(from, 1)
  next.splice(to, 0, item)
  order.value = next
}

function checkOrder() {
  attempts.value += 1
  const correct = order.value.every((item, index) => item === correctOrder.value[index])
  result.value = correct ? 'correct' : 'wrong'
  if (correct) {
    emit('completed', {
      widget_type: 'retrieval_flow_sort',
      block_id: 'retrieval-flow-sort',
      correct: true,
      attempts: attempts.value,
    })
  }
}

function resetOrder() {
  order.value = [...shuffled.value]
  result.value = 'idle'
}
</script>

<template>
  <section
    class="retrieval-sort"
    data-testid="widget-retrieval-flow-sort"
  >
    <h3 class="retrieval-sort__title">
      {{ blockTitle }} — 检索流程排序
    </h3>
    <p class="retrieval-sort__hint">
      点击"上移/下移"调整顺序，然后校验。
    </p>
    <ol class="retrieval-sort__list">
      <li
        v-for="(item, index) in order"
        :key="`${item}-${index}`"
        class="retrieval-sort__item"
        :class="{
          'retrieval-sort__item--correct': result === 'correct',
          'retrieval-sort__item--wrong': result === 'wrong' && item !== correctOrder[index],
        }"
      >
        <span class="retrieval-sort__pos">{{ index + 1 }}</span>
        <span class="retrieval-sort__text">{{ item }}</span>
        <button
          type="button"
          class="retrieval-sort__move"
          :disabled="index === 0"
          aria-label="上移"
          @click="moveItem(index, index - 1)"
        >
          ↑
        </button>
        <button
          type="button"
          class="retrieval-sort__move"
          :disabled="index === order.length - 1"
          aria-label="下移"
          @click="moveItem(index, index + 1)"
        >
          ↓
        </button>
      </li>
    </ol>
    <p
      v-if="result === 'correct'"
      class="retrieval-sort__feedback retrieval-sort__feedback--ok"
      data-testid="retrieval-sort-ok"
    >
      顺序正确！
    </p>
    <p
      v-else-if="result === 'wrong'"
      class="retrieval-sort__feedback retrieval-sort__feedback--bad"
      data-testid="retrieval-sort-wrong"
    >
      顺序有误，请再试一次。
    </p>
    <div class="retrieval-sort__controls">
      <button
        type="button"
        class="retrieval-sort__button"
        data-testid="retrieval-sort-check"
        @click="checkOrder"
      >
        校验顺序
      </button>
      <button
        type="button"
        class="retrieval-sort__button retrieval-sort__button--ghost"
        @click="resetOrder"
      >
        重置
      </button>
    </div>
  </section>
</template>

<style scoped>
.retrieval-sort__title {
  margin: 0 0 8px;
  font-size: 16px;
  color: #1f2937;
}
.retrieval-sort__hint {
  margin: 0 0 12px;
  font-size: 13px;
  color: #6b7280;
}
.retrieval-sort__list {
  list-style: none;
  margin: 0 0 12px;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.retrieval-sort__item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  background: #f9fafb;
}
.retrieval-sort__item--correct {
  border-color: #d1fae5;
  background: #ecfdf5;
}
.retrieval-sort__item--wrong {
  border-color: #fee2e2;
  background: #fef2f2;
}
.retrieval-sort__pos {
  flex: none;
  width: 20px;
  height: 20px;
  border-radius: 4px;
  background: #e5e7eb;
  color: #374151;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
}
.retrieval-sort__text {
  flex: 1;
  font-size: 14px;
  color: #1f2937;
}
.retrieval-sort__move {
  border: 1px solid #d1d5db;
  background: #fff;
  border-radius: 4px;
  width: 26px;
  height: 26px;
  cursor: pointer;
}
.retrieval-sort__move:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
.retrieval-sort__feedback {
  font-size: 14px;
  margin: 0 0 10px;
}
.retrieval-sort__feedback--ok {
  color: #065f46;
}
.retrieval-sort__feedback--bad {
  color: #991b1b;
}
.retrieval-sort__controls {
  display: flex;
  gap: 8px;
}
.retrieval-sort__button {
  padding: 8px 16px;
  border: none;
  border-radius: 6px;
  background: #2563eb;
  color: #fff;
  font-size: 14px;
  cursor: pointer;
}
.retrieval-sort__button--ghost {
  background: #fff;
  color: #374151;
  border: 1px solid #d1d5db;
}
</style>
