<template>
  <GenerationPanel title="生成资源预览" :meta="resources.length ? `已返回 ${resources.length} 项` : '尚未返回资源'">
    <div v-if="resources.length" class="grid grid-cols-1 gap-3 sm:grid-cols-2">
      <button
        v-for="resource in resources"
        :key="resource.id"
        type="button"
        class="group flex min-w-0 items-center gap-3 rounded-xl border border-slate-50 bg-slate-50/45 p-3 text-left transition hover:border-slate-100 hover:bg-white hover:shadow-sm"
        @click="activeResource = resource"
      >
        <span class="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl" :class="resourceToneClass(resource.tone)">
          <el-icon :size="21"><component :is="resourceIcon(resource.type)" /></el-icon>
        </span>
        <span class="min-w-0">
          <strong class="block truncate text-xs font-extrabold text-[#071947] transition group-hover:text-blue-600">
            {{ resource.name }}
          </strong>
          <span class="mt-1 block truncate text-[10px] text-slate-400">{{ resource.countStr }}</span>
        </span>
      </button>
    </div>

    <div v-else class="rounded-xl border border-dashed border-slate-200 bg-slate-50/70 px-5 py-8 text-center">
      <el-icon class="mx-auto text-slate-300" :size="30"><Files /></el-icon>
      <p class="mt-2 text-xs text-slate-400">资源包生成后会展示在这里。</p>
    </div>

    <teleport to="body">
      <div v-if="activeResource" class="fixed inset-0 z-[100] flex items-center justify-center bg-slate-950/40 p-4 backdrop-blur-sm">
        <section class="flex max-h-[90vh] w-full max-w-xl flex-col rounded-2xl border border-slate-100 bg-white p-5 shadow-2xl">
          <header class="flex items-start justify-between gap-4 border-b border-slate-100 pb-4">
            <div class="flex min-w-0 items-center gap-3">
              <span
                class="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl"
                :class="resourceToneClass(activeResource.tone)"
              >
                <el-icon :size="22"><component :is="resourceIcon(activeResource.type)" /></el-icon>
              </span>
              <div class="min-w-0">
                <h4 class="truncate text-sm font-extrabold text-[#071947]">{{ activeResource.name }}</h4>
                <p class="mt-1 truncate text-[11px] text-slate-400">{{ activeResource.countStr }}</p>
              </div>
            </div>
            <button class="rounded-lg p-2 text-slate-400 transition hover:bg-slate-100 hover:text-slate-600" @click="activeResource = null">
              <el-icon :size="16"><Close /></el-icon>
            </button>
          </header>

          <div class="min-h-0 flex-1 overflow-y-auto py-5 text-xs leading-relaxed text-slate-600">
            <p class="mb-3 font-semibold text-[#071947]">资源说明</p>
            <p>{{ activeResource.desc }}</p>
            <div class="mt-4 rounded-xl border border-blue-100 bg-blue-50/60 p-3 text-blue-800">
              该资源会随课程大纲动态生成，包含可预览内容、离线包与学习任务依赖说明。
            </div>
          </div>

          <footer class="flex justify-end gap-2 border-t border-slate-100 pt-4">
            <button class="rounded-xl border border-slate-100 px-4 py-2 text-xs font-bold text-slate-500 transition hover:bg-slate-50" @click="activeResource = null">
              关闭预览
            </button>
            <span class="rounded-xl bg-slate-100 px-4 py-2 text-xs font-bold text-slate-500">下载功能尚未开放</span>
          </footer>
        </section>
      </div>
    </teleport>
  </GenerationPanel>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import {
  Briefcase,
  Close,
  Collection,
  Connection,
  Document,
  Files,
  Notebook,
  Tickets,
} from '@element-plus/icons-vue'
import type { ResourceItem, ResourceTone } from '@/stores/courseGeneration'
import GenerationPanel from './GenerationPanel.vue'

defineProps<{
  resources: ResourceItem[]
}>()

const activeResource = ref<ResourceItem | null>(null)

function resourceIcon(type: ResourceItem['type']) {
  const iconMap = {
    pdf: Document,
    book: Notebook,
    exercise: Tickets,
    code: Collection,
    project: Briefcase,
    graph: Connection,
  }
  return iconMap[type]
}

function resourceToneClass(tone: ResourceTone) {
  const classMap = {
    blue: 'bg-blue-50 text-blue-600',
    green: 'bg-emerald-50 text-emerald-600',
    orange: 'bg-orange-50 text-orange-500',
    purple: 'bg-purple-50 text-purple-600',
    teal: 'bg-teal-50 text-teal-600',
    indigo: 'bg-indigo-50 text-indigo-600',
  }
  return classMap[tone]
}
</script>

