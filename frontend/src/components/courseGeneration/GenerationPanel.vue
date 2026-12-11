<template>
  <section
    class="rounded-[14px] border border-[#dbe7f7] bg-white/95 p-4 shadow-[0_16px_34px_rgba(55,101,171,0.08)] backdrop-blur"
    :class="bodyClass"
  >
    <header v-if="title || meta || $slots.header" class="mb-4 flex items-center justify-between gap-3">
      <slot name="header">
        <div class="flex min-w-0 items-center gap-2">
          <span
            v-if="icon"
            class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-blue-600"
          >
            <el-icon :size="18"><component :is="icon" /></el-icon>
          </span>
          <h3 class="truncate text-[15px] font-extrabold tracking-normal text-[#071947]">{{ title }}</h3>
        </div>
        <slot name="action">
          <span v-if="meta" class="shrink-0 text-xs font-medium text-slate-400">{{ meta }}</span>
        </slot>
      </slot>
    </header>

    <slot />
  </section>
</template>

<script setup lang="ts">
import type { Component } from 'vue'

defineProps<{
  title?: string
  meta?: string
  icon?: Component
  bodyClass?: string
}>()
</script>
