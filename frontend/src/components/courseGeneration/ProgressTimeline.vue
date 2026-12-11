<template>
  <GenerationPanel title="生成进度" :icon="Connection">
    <template #action>
      <div class="inline-flex items-center gap-2 rounded-full border border-blue-100 bg-blue-50/70 px-2 py-1">
        <div class="relative flex h-8 w-8 items-center justify-center">
          <svg class="h-8 w-8 -rotate-90" viewBox="0 0 36 36">
            <circle cx="18" cy="18" r="15" fill="none" stroke="#e8eef8" stroke-width="3" />
            <circle
              cx="18"
              cy="18"
              r="15"
              fill="none"
              stroke="#1268f3"
              stroke-linecap="round"
              stroke-width="3"
              :stroke-dasharray="circumference"
              :stroke-dashoffset="strokeDashoffset"
            />
          </svg>
          <span class="absolute text-[9px] font-black text-blue-600">{{ progress }}%</span>
        </div>
        <el-icon class="text-blue-500" :size="14"><ArrowRight /></el-icon>
      </div>
    </template>

    <div class="relative space-y-7 pl-2">
      <div class="absolute bottom-3 left-[17px] top-3 w-px bg-slate-100" />

      <div v-for="(step, index) in steps" :key="step.id" class="relative flex items-start gap-4">
        <div
          v-if="index < steps.length - 1 && step.status === 'completed'"
          class="absolute left-[9px] top-5 z-10 h-9 w-px bg-blue-500"
        />

        <span class="relative z-20 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-white">
          <span
            v-if="step.status === 'completed'"
            class="inline-flex h-5 w-5 items-center justify-center rounded-full bg-blue-600 text-white ring-4 ring-blue-50"
          >
            <el-icon :size="13"><Check /></el-icon>
          </span>
          <span
            v-else-if="step.status === 'active'"
            class="inline-flex h-5 w-5 items-center justify-center rounded-full border-2 border-blue-600 bg-blue-50 text-blue-600 ring-4 ring-blue-50"
          >
            <el-icon class="animate-spin" :size="12"><Loading /></el-icon>
          </span>
          <span v-else class="inline-flex h-5 w-5 items-center justify-center rounded-full border border-slate-200 bg-white">
            <span class="h-1.5 w-1.5 rounded-full bg-slate-200" />
          </span>
        </span>

        <div class="min-w-0 flex-1">
          <div class="flex items-start justify-between gap-3">
            <div class="min-w-0">
              <p
                class="truncate text-xs font-bold"
                :class="step.status === 'active' ? 'text-blue-600' : step.status === 'completed' ? 'text-[#071947]' : 'text-slate-400'"
              >
                {{ step.name }}
              </p>
              <p v-if="step.status === 'active' && step.desc" class="mt-1 text-[11px] leading-tight text-slate-400">
                {{ step.desc }}
              </p>
            </div>

            <span
              v-if="step.status === 'active'"
              class="shrink-0 rounded-md border border-blue-100 bg-blue-50 px-2 py-0.5 text-[10px] font-black text-blue-600"
            >
              进行中
            </span>
            <span v-else class="shrink-0 text-[11px] font-medium text-slate-400">
              {{ step.status === 'completed' ? `已完成 ${step.time || ''}` : '待开始' }}
            </span>
          </div>
        </div>
      </div>
    </div>

    <div class="mt-7 border-t border-slate-50 pt-5">
      <div class="h-1.5 overflow-hidden rounded-full bg-slate-100">
        <div class="h-full rounded-full bg-blue-600 transition-all duration-700" :style="{ width: `${progress}%` }" />
      </div>
      <p class="mt-3 text-xs font-medium text-slate-400">
        当前阶段：<span class="font-semibold text-slate-500">{{ currentStage || '尚未开始' }}</span>
        · 进度来自后端任务
      </p>
    </div>
  </GenerationPanel>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { ArrowRight, Check, Connection, Loading } from '@element-plus/icons-vue'
import type { ProgressStep } from '@/stores/courseGeneration'
import GenerationPanel from './GenerationPanel.vue'

const props = defineProps<{
  progress: number
  steps: ProgressStep[]
  currentStage?: string
}>()

const circumference = 2 * Math.PI * 15
const strokeDashoffset = computed(() => circumference - (props.progress / 100) * circumference)
</script>

