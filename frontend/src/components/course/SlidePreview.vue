<template>
  <ContentCard class="slide-preview-card">
    <template #header>
      <div class="slide-preview-header">
        <div>
          <h3 class="slide-preview-title">页内课件预览</h3>
          <p class="slide-preview-subtitle">当前为网页课件内容，不代表已生成可下载的 PPT 文件</p>
        </div>
        <StatusTag :label="`${currentIndex + 1}/${slides.length}`" type="info" size="sm" />
      </div>
    </template>

    <div class="slide-preview-stage" :class="`slide-preview-stage--${currentSlide.layout}`">
      <div class="slide-preview-badge">{{ getLayoutLabel(currentSlide.layout) }}</div>
      <div class="slide-preview-content">
        <p v-if="currentSlide.subtitle" class="slide-preview-kicker">{{ currentSlide.subtitle }}</p>
        <h4 class="slide-preview-slide-title">{{ currentSlide.title }}</h4>
        <ul class="slide-preview-points">
          <li v-for="point in currentSlide.points" :key="point">{{ point }}</li>
        </ul>
        <p v-if="currentSlide.note" class="slide-preview-note">{{ currentSlide.note }}</p>
      </div>
    </div>

    <div class="slide-preview-actions">
      <ActionButton type="ghost" size="sm" :icon="ArrowLeft" :disabled="currentIndex === 0" @click="goTo(currentIndex - 1)">
        上一页
      </ActionButton>
      <div class="slide-preview-dots" aria-hidden="true">
        <span
          v-for="(slide, index) in slides"
          :key="slide.id"
          class="slide-preview-dot"
          :class="{ 'slide-preview-dot--active': index === currentIndex }"
        />
      </div>
      <ActionButton
        type="primary"
        size="sm"
        :icon="ArrowRight"
        :disabled="currentIndex === slides.length - 1"
        @click="goTo(currentIndex + 1)"
      >
        下一页
      </ActionButton>
    </div>
  </ContentCard>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { ArrowLeft, ArrowRight } from '@element-plus/icons-vue'
import { ActionButton, ContentCard, StatusTag } from '@/components/common'
import type { CourseSlideView, SlideLayoutView } from '@/api/course'

const props = defineProps<{
  slides: CourseSlideView[]
  currentIndex: number
}>()

const emit = defineEmits<{
  change: [index: number]
}>()

const fallbackSlide: CourseSlideView = {
  id: 'empty-slide',
  title: '暂无课件内容',
  layout: 'content',
  points: [],
}

const currentSlide = computed(() => props.slides[props.currentIndex] ?? props.slides[0] ?? fallbackSlide)

function getLayoutLabel(layout: SlideLayoutView): string {
  const labelMap: Record<SlideLayoutView, string> = {
    cover: '标题页',
    content: '内容页',
    summary: '总结页',
  }
  return labelMap[layout]
}

function goTo(index: number) {
  if (index < 0 || index >= props.slides.length) return
  emit('change', index)
}
</script>

<style scoped lang="scss">
.slide-preview-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-md);
}

.slide-preview-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  color: var(--text-primary);
}

.slide-preview-subtitle {
  margin: var(--space-xs) 0 0;
  font-size: 13px;
  color: var(--text-tertiary);
}

.slide-preview-stage {
  position: relative;
  aspect-ratio: 16 / 9;
  min-height: 300px;
  display: flex;
  align-items: center;
  overflow: hidden;
  border-radius: var(--radius-md);
  border: 1px solid rgba(194, 198, 214, 0.7);
  background: linear-gradient(135deg, #07152e, #0e2b5c 55%, #315f9d);
  color: var(--text-inverse);
}

.slide-preview-stage::before {
  content: '';
  position: absolute;
  inset: 0;
  background:
    linear-gradient(90deg, rgba(255, 255, 255, 0.08) 1px, transparent 1px),
    linear-gradient(rgba(255, 255, 255, 0.08) 1px, transparent 1px);
  background-size: 44px 44px;
  opacity: 0.35;
}

.slide-preview-stage--summary {
  background: linear-gradient(135deg, #0b3a44, var(--primary-color));
}

.slide-preview-stage--cover {
  background: linear-gradient(135deg, #06162f, var(--primary-color) 62%, var(--secondary-color));
}

.slide-preview-badge {
  position: absolute;
  top: var(--space-md);
  right: var(--space-md);
  z-index: 1;
  padding: 4px 10px;
  border-radius: var(--radius-pill);
  background: rgba(255, 255, 255, 0.16);
  color: rgba(255, 255, 255, 0.92);
  font-size: 12px;
  font-weight: 600;
}

.slide-preview-content {
  position: relative;
  z-index: 1;
  width: 100%;
  padding: var(--space-lg);
}

.slide-preview-kicker {
  margin: 0 0 var(--space-sm);
  font-size: 14px;
  font-weight: 600;
  color: #dbeafe;
}

.slide-preview-slide-title {
  max-width: 720px;
  margin: 0 0 var(--space-md);
  font-size: 30px;
  font-weight: 700;
  line-height: 1.25;
  color: var(--text-inverse);
}

.slide-preview-points {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: var(--space-base);
  padding: 0;
  margin: 0;
  list-style: none;
}

.slide-preview-points li {
  padding: var(--space-base) var(--space-sm);
  border-radius: var(--radius-base);
  background: rgba(255, 255, 255, 0.12);
  border: 1px solid rgba(255, 255, 255, 0.18);
  font-size: 14px;
  line-height: 1.5;
}

.slide-preview-note {
  margin: var(--space-md) 0 0;
  color: rgba(255, 255, 255, 0.78);
  font-size: 13px;
}

.slide-preview-actions {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: var(--space-md);
  margin-top: var(--space-md);
}

.slide-preview-dots {
  display: flex;
  align-items: center;
  gap: var(--space-xs);
}

.slide-preview-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--border-light);
}

.slide-preview-dot--active {
  width: 22px;
  border-radius: var(--radius-pill);
  background: var(--primary-color);
}

@media (max-width: 640px) {
  .slide-preview-header,
  .slide-preview-actions {
    align-items: stretch;
    flex-direction: column;
  }

  .slide-preview-stage {
    min-height: 260px;
  }

  .slide-preview-content {
    padding: var(--space-md);
  }

  .slide-preview-slide-title {
    font-size: 24px;
  }
}
</style>
