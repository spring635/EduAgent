<script setup lang="ts">
/**
 * Stage 10 互动模板：citation_check（引用核验）。
 *
 * 展示 Block 内容与来源状态，用户判断"内容是否被来源支撑"；
 * 展示 knowledge_insufficient 状态；结果仅记录为学习事件，不投影掌握。
 * 全部渲染走插值转义（无 v-html）。
 */
import { computed, ref } from 'vue'

const props = defineProps<{
  blockTitle: string
  blockText: string
  hasSourceAnchor: boolean
  knowledgeInsufficient: boolean
  sourceSummary?: string
}>()

const emit = defineEmits<{
  completed: [result: { widget_type: string; block_id: string; verdict: boolean; correct: boolean }]
}>()

const verdict = ref<boolean | null>(null)

const expected = computed(() => props.hasSourceAnchor && !props.knowledgeInsufficient)

function submit(choice: boolean) {
  verdict.value = choice
  emit('completed', {
    widget_type: 'citation_check',
    block_id: 'citation-check',
    verdict: choice,
    correct: choice === expected.value,
  })
}
</script>

<template>
  <section
    class="citation-check"
    data-testid="widget-citation-check"
  >
    <h3 class="citation-check__title">
      {{ blockTitle }} — 引用核验
    </h3>
    <div class="citation-check__content">
      <p class="citation-check__text">
        {{ blockText }}
      </p>
      <p
        class="citation-check__source"
        :class="{
          'citation-check__source--ok': hasSourceAnchor,
          'citation-check__source--gap': knowledgeInsufficient,
        }"
        data-testid="citation-check-source"
      >
        {{ knowledgeInsufficient ? '知识不足：该内容无来源支撑' : hasSourceAnchor ? '已绑定 canonical 来源' : '未绑定来源' }}
      </p>
      <p
        v-if="sourceSummary"
        class="citation-check__summary"
      >
        {{ sourceSummary }}
      </p>
    </div>
    <p class="citation-check__prompt">
      判断：这段内容是否被下方来源支撑？
    </p>
    <div class="citation-check__controls">
      <button
        type="button"
        class="citation-check__button"
        data-testid="citation-check-supported"
        @click="submit(true)"
      >
        有来源支撑
      </button>
      <button
        type="button"
        class="citation-check__button citation-check__button--ghost"
        data-testid="citation-check-unsupported"
        @click="submit(false)"
      >
        无来源支撑
      </button>
    </div>
    <p
      v-if="verdict !== null"
      class="citation-check__feedback"
      :class="verdict === expected ? 'citation-check__feedback--ok' : 'citation-check__feedback--bad'"
      data-testid="citation-check-feedback"
    >
      {{ verdict === expected ? '判断正确' : '判断有误（请对照来源状态）' }}
    </p>
  </section>
</template>

<style scoped>
.citation-check__title {
  margin: 0 0 10px;
  font-size: 16px;
  color: #1f2937;
}
.citation-check__content {
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  padding: 12px;
  background: #f9fafb;
  margin-bottom: 12px;
}
.citation-check__text {
  margin: 0 0 8px;
  font-size: 14px;
  color: #1f2937;
  line-height: 1.6;
}
.citation-check__source {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 600;
}
.citation-check__source--ok {
  color: #065f46;
}
.citation-check__source--gap {
  color: #92400e;
}
.citation-check__summary {
  margin: 0;
  font-size: 13px;
  color: #6b7280;
}
.citation-check__prompt {
  margin: 0 0 10px;
  font-size: 14px;
  color: #374151;
}
.citation-check__controls {
  display: flex;
  gap: 8px;
  margin-bottom: 10px;
}
.citation-check__button {
  padding: 8px 16px;
  border: none;
  border-radius: 6px;
  background: #2563eb;
  color: #fff;
  font-size: 14px;
  cursor: pointer;
}
.citation-check__button--ghost {
  background: #fff;
  color: #374151;
  border: 1px solid #d1d5db;
}
.citation-check__feedback {
  margin: 0;
  font-size: 14px;
}
.citation-check__feedback--ok {
  color: #065f46;
}
.citation-check__feedback--bad {
  color: #991b1b;
}
</style>
