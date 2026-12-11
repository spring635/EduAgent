<template>
  <section class="knowledge-status" :class="`knowledge-status--${answer.knowledge_status}`">
    <div class="knowledge-status__header">
      <strong>知识依据：{{ statusLabel }}</strong>
      <span>{{ answer.fallback_used ? '已使用规则回退' : '未使用回退' }}</span>
    </div>
    <p v-if="answer.missing_points.length">未覆盖要点：{{ answer.missing_points.join('、') }}</p>
    <dl>
      <div><dt>回答来源</dt><dd>{{ answer.source }}</dd></div>
      <div><dt>课程来源</dt><dd>{{ answer.course_source }}</dd></div>
      <div><dt>画像来源</dt><dd>{{ answer.profile_source }}</dd></div>
      <div><dt>执行方式</dt><dd>{{ answer.execution_mode }}</dd></div>
    </dl>
    <p v-if="answer.seed_notice" class="knowledge-status__seed" role="status">{{ answer.seed_notice }}</p>
    <p v-if="answer.error_code" class="knowledge-status__error">错误标识：{{ answer.error_code }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { TutorAnswer } from '@/api/tutor'

const props = defineProps<{ answer: TutorAnswer }>()

const statusLabel = computed(() => ({
  grounded: '已由知识片段支撑',
  partially_grounded: '部分由知识片段支撑',
  knowledge_insufficient: '知识不足',
  unsupported: '当前问题不在支持范围内',
} as Record<string, string>)[props.answer.knowledge_status] ?? props.answer.knowledge_status)
</script>

<style scoped>
.knowledge-status { display: grid; gap: 9px; padding: 12px; border: 1px solid #d9e5f4; border-left: 4px solid #64748b; border-radius: 10px; background: #f8fbff; font-size: 13px; color: #4b5b72; }
.knowledge-status--grounded { border-left-color: #16815e; background: #f0fdf7; }
.knowledge-status--partially_grounded { border-left-color: #b7791f; background: #fffaf0; }
.knowledge-status--knowledge_insufficient, .knowledge-status--unsupported { border-left-color: #c05621; background: #fff7ed; }
.knowledge-status__header { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 6px 14px; color: #1f3659; }
.knowledge-status p { margin: 0; line-height: 1.55; }
.knowledge-status dl { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px 12px; margin: 0; }
.knowledge-status dl div { min-width: 0; }
.knowledge-status dt { color: #74839a; }
.knowledge-status dd { margin: 2px 0 0; overflow-wrap: anywhere; color: #34445c; }
.knowledge-status__seed { padding: 8px; border-radius: 7px; color: #075985; background: #e0f2fe; }
.knowledge-status__error { color: #9b1c1c; }
@media (max-width: 640px) { .knowledge-status dl { grid-template-columns: 1fr; } }
</style>
