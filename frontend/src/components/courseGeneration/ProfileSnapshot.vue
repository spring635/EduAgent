<template>
  <GenerationPanel title="学习画像摘要" :icon="UserFilled">
    <template #action>
      <button
        type="button"
        class="inline-flex items-center gap-1 text-xs font-semibold text-blue-600 transition hover:text-blue-700"
      >
        查看详情
        <el-icon :size="12"><TopRight /></el-icon>
      </button>
    </template>

    <div class="space-y-4 text-xs">
      <div class="flex items-center justify-between gap-3">
        <span class="font-medium text-slate-400">当前水平</span>
        <span class="rounded-lg border border-blue-100 bg-blue-50 px-3 py-1 font-bold text-blue-600">
          {{ profile.level }}
        </span>
      </div>

      <div class="flex items-center justify-between gap-3">
        <span class="font-medium text-slate-400">偏好方式</span>
        <span class="rounded-lg border border-indigo-100 bg-indigo-50 px-3 py-1 font-bold text-indigo-600">
          {{ profile.style }}
        </span>
      </div>

      <div>
        <span class="mb-2 block font-medium text-slate-400">优势能力</span>
        <div class="flex flex-wrap gap-2">
          <span
            v-for="skill in profile.strengths"
            :key="skill"
            class="rounded-md border border-emerald-100 bg-emerald-50 px-2 py-1 font-semibold text-emerald-700"
          >
            {{ skill }}
          </span>
        </div>
      </div>

      <div>
        <span class="mb-2 block font-medium text-slate-400">需补强点</span>
        <div class="flex flex-wrap gap-2">
          <span
            v-for="weakness in profile.weaknesses"
            :key="weakness"
            class="rounded-md border border-orange-100 bg-orange-50 px-2 py-1 font-semibold text-orange-600"
          >
            {{ weakness }}
          </span>
        </div>
      </div>
    </div>
  </GenerationPanel>
</template>

<script setup lang="ts">
import { TopRight, UserFilled } from '@element-plus/icons-vue'
import type { LearnerProfile } from '@/stores/courseGeneration'
import GenerationPanel from './GenerationPanel.vue'

defineProps<{
  profile: LearnerProfile
}>()
</script>

