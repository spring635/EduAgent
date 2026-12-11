<template>
  <GenerationPanel title="课程大纲预览" :meta="`共 ${outline.length} 个模块 ›`">
    <div v-if="outline.length" class="max-h-[392px] space-y-2.5 overflow-y-auto pr-1">
      <button
        v-for="item in outline"
        :key="item.id"
        type="button"
        class="w-full rounded-xl border p-3 text-left transition"
        :class="item.id === activeId ? 'border-blue-300 bg-blue-50/50 shadow-sm ring-1 ring-blue-50' : 'border-slate-100 bg-white hover:bg-slate-50/60'"
        @click="activeId = item.id"
      >
        <div class="flex items-start gap-3">
          <span
            class="shrink-0 pt-0.5 font-mono text-xs font-black"
            :class="item.id === activeId ? 'text-blue-600' : 'text-slate-400'"
          >
            {{ item.indexStr }}
          </span>
          <div class="min-w-0 flex-1">
            <h4
              class="truncate text-xs font-extrabold leading-tight"
              :class="item.id === activeId ? 'text-blue-700' : 'text-[#071947]'"
            >
              {{ item.title }}
            </h4>
            <p class="mt-1 text-[10px] leading-relaxed text-slate-400">{{ item.desc }}</p>

            <div v-if="item.id === activeId" class="mt-3 space-y-2.5 border-t border-blue-100/60 pt-3">
              <div class="flex items-center justify-between">
                <span class="inline-flex items-center gap-1 text-[10px] font-bold text-blue-800">
                  <el-icon :size="12"><Reading /></el-icon>
                  核心知识点
                </span>
                <span class="rounded-md bg-blue-100/70 px-2 py-0.5 font-mono text-[9px] font-black text-blue-700">
                  4 课时
                </span>
              </div>
              <ul class="space-y-1 text-[10px] leading-normal text-slate-500">
                <li v-for="target in activeDetails(item.title)" :key="target" class="truncate">
                  · {{ target }}
                </li>
              </ul>
            </div>
          </div>
        </div>
      </button>
    </div>

    <div v-else class="rounded-xl border border-dashed border-slate-200 bg-slate-50/70 px-5 py-10 text-center">
      <el-icon class="mx-auto text-slate-300" :size="32"><Reading /></el-icon>
      <p class="mt-3 text-xs leading-relaxed text-slate-400">暂无规划数据。开始生成后，大纲会实时写入这里。</p>
    </div>
  </GenerationPanel>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { Reading } from '@element-plus/icons-vue'
import type { CourseModule } from '@/stores/courseGeneration'
import GenerationPanel from './GenerationPanel.vue'

const props = defineProps<{
  outline: CourseModule[]
}>()

const activeId = ref(props.outline[0]?.id || '')

watch(
  () => props.outline,
  (outline) => {
    if (!outline.some((item) => item.id === activeId.value)) {
      activeId.value = outline[0]?.id || ''
    }
  },
)

function activeDetails(title: string) {
  return [
    `掌握「${title}」的核心概念与技术边界`,
    '完成配套代码设计与工程化调试实践',
    '识别开发过程中的典型问题与优化策略',
  ]
}
</script>

