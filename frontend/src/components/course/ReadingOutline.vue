<template>
  <nav class="reading-outline" data-testid="reading-outline">
    <header class="reading-outline__header">
      <el-icon><Document /></el-icon>
      <strong>课程大纲</strong>
    </header>

    <div class="reading-outline__list">
      <button
        v-for="(chapter, index) in chapters"
        :key="chapter.chapter_id"
        type="button"
        class="reading-outline__item"
        :class="{
          'is-active': activeChapterId === chapter.chapter_id,
          'is-level-1': true,
        }"
        :data-chapter-id="chapter.chapter_id"
        @click="handleClick(chapter.chapter_id)"
      >
        <span class="reading-outline__num">{{ String(index + 1).padStart(2, '0') }}</span>
        <span class="reading-outline__title">{{ chapter.title }}</span>
      </button>
    </div>
  </nav>
</template>

<script setup lang="ts">
import { Document } from '@element-plus/icons-vue'
import type { RagHandoutChapter } from '@/api/course'

defineProps<{
  chapters: RagHandoutChapter[]
  activeChapterId: string | null
}>()

const emit = defineEmits<{
  navigate: [chapterId: string]
}>()

function handleClick(chapterId: string) {
  emit('navigate', chapterId)
}
</script>

<style scoped lang="scss">
.reading-outline {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  border-right: 1px solid var(--ea-border-light);
  background: #fafbfc;
}

.reading-outline__header {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 16px 20px;
  border-bottom: 1px solid var(--ea-border-light);
  color: var(--ea-text-primary);
  font-size: 14px;
  font-weight: 600;
}

.reading-outline__header .el-icon {
  color: var(--ea-primary);
  font-size: 16px;
}

.reading-outline__list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 12px 8px;
  scrollbar-width: thin;
  scrollbar-color: var(--ea-border) transparent;
}

.reading-outline__list::-webkit-scrollbar {
  width: 6px;
}

.reading-outline__list::-webkit-scrollbar-track {
  background: transparent;
}

.reading-outline__list::-webkit-scrollbar-thumb {
  background: var(--ea-border);
  border-radius: 3px;
}

.reading-outline__item {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 10px 12px;
  text-align: left;
  border: none;
  border-radius: 6px;
  background: transparent;
  cursor: pointer;
  transition: background 0.15s;
  font: inherit;
}

.reading-outline__item:hover {
  background: #eef2f7;
}

.reading-outline__item.is-active {
  background: var(--ea-primary-soft-2);
  color: var(--ea-primary);
  font-weight: 600;
}

.reading-outline__num {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 600;
  color: var(--ea-text-tertiary);
  font-variant-numeric: tabular-nums;
  font-family: 'SF Mono', Monaco, 'Cascadia Code', Consolas, monospace;
}

.reading-outline__item.is-active .reading-outline__num {
  color: var(--ea-primary);
}

.reading-outline__title {
  overflow: hidden;
  font-size: 13px;
  line-height: 1.5;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}
</style>
