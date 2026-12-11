<template>
  <GenerationPanel title="最近生成记录">
    <div class="space-y-2.5">
      <button
        v-for="course in courses"
        :key="course.id"
        type="button"
        class="flex w-full items-center justify-between gap-3 rounded-xl border p-3 text-left transition"
        :class="course.id === currentCourseId ? 'border-blue-200 bg-blue-50/45 ring-1 ring-blue-50' : 'border-slate-100 bg-white hover:bg-slate-50/70'"
        @click="$emit('select', course.id)"
      >
        <span class="min-w-0">
          <strong
            class="block truncate text-xs font-extrabold"
            :class="course.id === currentCourseId ? 'text-blue-700' : 'text-[#071947]'"
          >
            {{ course.name }}
          </strong>
          <span class="mt-2 inline-flex items-center gap-1.5 text-[10px] text-slate-400">
            <el-icon :size="12"><Clock /></el-icon>
            {{ course.recentTime }}
          </span>
        </span>
        <span
          class="shrink-0 rounded-md border px-2 py-0.5 text-[10px] font-black"
          :class="statusClass(course.status)"
        >
          {{ statusLabel(course.status) }}
        </span>
      </button>
    </div>
  </GenerationPanel>
</template>

<script setup lang="ts">
import { Clock } from '@element-plus/icons-vue'
import type { CourseGenerationRecord, CourseStatus } from '@/stores/courseGeneration'
import GenerationPanel from './GenerationPanel.vue'

defineProps<{
  courses: CourseGenerationRecord[]
  currentCourseId: string
}>()

defineEmits<{
  select: [courseId: string]
}>()

function statusLabel(status: CourseStatus) {
  if (status === 'completed') return '已完成'
  if (status === 'failed') return '失败'
  if (status === 'cancelled') return '已取消'
  if (status === 'pending') return '待开始'
  return '进行中'
}

function statusClass(status: CourseStatus) {
  if (status === 'completed') return 'border-emerald-100 bg-emerald-50 text-emerald-600'
  if (status === 'failed') return 'border-red-100 bg-red-50 text-red-600'
  if (status === 'cancelled') return 'border-slate-200 bg-slate-50 text-slate-500'
  if (status === 'pending') return 'border-amber-100 bg-amber-50 text-amber-600'
  return 'border-blue-100 bg-blue-50 text-blue-600'
}
</script>

