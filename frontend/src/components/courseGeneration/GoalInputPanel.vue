<template>
  <GenerationPanel>
    <div class="flex flex-col gap-4">
      <div class="flex items-center justify-between gap-3">
        <h3 class="text-[18px] font-extrabold text-[#071947]">告诉我你想学什么</h3>
        <button
          type="button"
          class="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-xl bg-blue-600 px-4 text-xs font-bold text-white shadow-[0_10px_20px_rgba(18,104,243,0.22)] transition hover:bg-blue-700 active:scale-95 disabled:cursor-not-allowed disabled:bg-blue-400"
          :disabled="generating"
          @click="$emit('generate')"
        >
          <el-icon v-if="generating" class="animate-spin" :size="14"><Loading /></el-icon>
          <el-icon v-else :size="14"><MagicStick /></el-icon>
          {{ generating ? '协同生成中...' : '开始生成' }}
        </button>
      </div>

      <div class="relative">
        <textarea
          :value="modelValue"
          :disabled="generating"
          maxlength="200"
          rows="3"
          class="h-[78px] w-full resize-none rounded-xl border border-slate-200 bg-slate-50/50 px-4 py-3 pr-16 text-xs leading-relaxed text-slate-700 outline-none transition placeholder:text-slate-400 hover:bg-slate-50 focus:border-blue-500 focus:bg-white focus:ring-1 focus:ring-blue-500/30 disabled:cursor-not-allowed disabled:bg-slate-100"
          placeholder="例如：我想学习 RAG 应用开发，包含从零搭建知识库到问答系统的完整实战"
          @input="$emit('update:modelValue', ($event.target as HTMLTextAreaElement).value)"
        />
        <span class="absolute bottom-3 right-4 select-none text-[10px] font-mono text-slate-400">
          {{ modelValue.length }} / 200
        </span>
      </div>

      <div v-if="clarificationQuestions.length" class="rounded-xl border border-amber-200 bg-amber-50/70 p-3">
        <p class="text-xs font-bold text-amber-800">{{ actionMessage || '请补充生成所需信息' }}</p>
        <label
          v-for="question in clarificationQuestions"
          :key="question"
          class="mt-3 block text-xs font-semibold text-slate-600"
        >
          <span>{{ question }}</span>
          <input
            v-model="clarificationAnswers[question]"
            :disabled="generating"
            class="mt-1.5 w-full rounded-lg border border-amber-200 bg-white px-3 py-2 text-xs outline-none focus:border-blue-500"
          />
        </label>
        <button
          type="button"
          class="mt-3 rounded-lg bg-blue-600 px-3 py-2 text-xs font-bold text-white disabled:bg-slate-300"
          :disabled="generating || !clarificationComplete"
          @click="$emit('clarify', { ...clarificationAnswers })"
        >
          确认信息并创建任务
        </button>
      </div>

      <div class="flex flex-wrap items-center gap-2 text-xs">
        <span class="shrink-0 font-semibold text-slate-400">智能推荐：</span>
        <button
          v-for="item in recommendations"
          :key="item.label"
          type="button"
          class="max-w-[170px] truncate rounded-lg border border-slate-100 bg-slate-50 px-3 py-1.5 font-medium text-slate-600 transition hover:border-blue-100 hover:bg-blue-50 hover:text-blue-600 disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="generating"
          @click="$emit('useRecommendation', item)"
        >
          {{ item.label }}
        </button>

        <button
          type="button"
          class="ml-auto inline-flex shrink-0 items-center gap-1 rounded-lg px-2 py-1.5 font-semibold text-slate-400 transition hover:text-blue-600 disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="generating"
          @click="$emit('refreshRecommendations')"
        >
          <el-icon :size="13"><Refresh /></el-icon>
          换一换
        </button>
      </div>
    </div>
  </GenerationPanel>
</template>

<script setup lang="ts">
import { computed, reactive, watch } from 'vue'
import { Loading, MagicStick, Refresh } from '@element-plus/icons-vue'
import type { RecommendationItem } from '@/stores/courseGeneration'
import GenerationPanel from './GenerationPanel.vue'

const props = defineProps<{
  modelValue: string
  generating: boolean
  recommendations: RecommendationItem[]
  clarificationQuestions: string[]
  actionMessage?: string
}>()

defineEmits<{
  'update:modelValue': [value: string]
  generate: []
  useRecommendation: [item: RecommendationItem]
  refreshRecommendations: []
  clarify: [answers: Record<string, string>]
}>()

const clarificationAnswers = reactive<Record<string, string>>({})
const clarificationComplete = computed(() =>
  props.clarificationQuestions.every((question) => clarificationAnswers[question]?.trim()),
)

watch(
  () => props.clarificationQuestions,
  (questions) => {
    for (const key of Object.keys(clarificationAnswers)) delete clarificationAnswers[key]
    for (const question of questions) clarificationAnswers[question] = ''
  },
  { immediate: true },
)
</script>

