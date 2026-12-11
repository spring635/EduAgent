<template>
  <article
    class="classroom-slide"
    :class="[
      `classroom-slide--${slide.layout_hint}`,
      `classroom-slide--${slide.difficulty_marker}`,
    ]"
    data-testid="classroom-slide"
    aria-label="课堂课件幻灯片"
  >
    <header class="classroom-slide__topline">
      <div class="classroom-slide__meta">
        <span>第 {{ slide.slide_no }} 页</span>
        <span>{{ difficultyLabel }}</span>
      </div>
      <p class="classroom-slide__objective">{{ slide.teaching_objective }}</p>
    </header>

    <section class="classroom-slide__main">
      <p class="classroom-slide__subtitle">{{ slide.subtitle }}</p>
      <h1 class="classroom-slide__title">{{ slide.title }}</h1>
      <ul class="classroom-slide__points" aria-label="课堂要点">
        <li v-for="point in slide.key_points" :key="point">
          {{ point }}
        </li>
      </ul>
    </section>

    <aside v-if="slide.example" class="classroom-slide__example">
      <span>课堂例子</span>
      <p>{{ slide.example }}</p>
    </aside>

    <footer class="classroom-slide__footer">
      <div class="classroom-slide__tags" aria-label="知识标签">
        <span v-for="tag in slide.knowledge_tags" :key="tag">{{ tag }}</span>
      </div>
      <section
        v-if="slide.citations.length > 0"
        class="classroom-slide__citations"
        data-testid="courseware-citations"
        aria-label="引用"
      >
        <span v-for="citation in slide.citations" :key="citation">{{ citation }}</span>
      </section>
    </footer>
  </article>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { CoursewareSlide } from '@/api/course'

const props = withDefaults(defineProps<{
  slide: CoursewareSlide
  evidenceChainStatus?: 'not_enabled'
}>(), {
  evidenceChainStatus: 'not_enabled',
})

const DIFFICULTY_LABELS = {
  foundational: '基础',
  intermediate: '中级',
  advanced: '进阶',
} as const

const difficultyLabel = computed(() => DIFFICULTY_LABELS[props.slide.difficulty_marker])
</script>

<style scoped lang="scss">
.classroom-slide {
  --slide-ink: #13243a;
  --slide-muted: #607086;
  --slide-panel: rgba(255, 255, 255, 0.84);
  --slide-border: rgba(136, 155, 185, 0.35);
  --slide-accent: #1f6f8b;
  --slide-accent-warm: #c2872f;
  --slide-accent-soft: rgba(31, 111, 139, 0.14);

  position: relative;
  display: grid;
  grid-template-rows: auto minmax(0, 1fr) auto auto;
  gap: 10px;
  aspect-ratio: 16 / 9;
  width: 100%;
  overflow: hidden;
  padding: 32px 36px;
  border: 1px solid var(--slide-border);
  border-radius: 8px;
  color: var(--slide-ink);
  background:
    linear-gradient(135deg, rgba(255, 255, 255, 0.94), rgba(233, 242, 247, 0.9)),
    linear-gradient(90deg, rgba(31, 111, 139, 0.08) 1px, transparent 1px),
    linear-gradient(0deg, rgba(31, 111, 139, 0.08) 1px, transparent 1px);
  background-size: auto, 28px 28px, 28px 28px;
  box-shadow: 0 24px 60px rgba(33, 54, 82, 0.16);
  isolation: isolate;
}

.classroom-slide::before {
  content: '';
  position: absolute;
  inset: 14px;
  z-index: -1;
  border: 1px solid rgba(31, 111, 139, 0.16);
  border-radius: 6px;
  pointer-events: none;
}

.classroom-slide__topline,
.classroom-slide__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: clamp(10px, 1.6vw, 18px);
}

.classroom-slide__meta {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
  font-size: clamp(12px, 1.1vw, 15px);
  font-weight: 700;
  color: var(--slide-accent);
}

.classroom-slide__meta span {
  padding: 6px 10px;
  border: 1px solid rgba(31, 111, 139, 0.2);
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.7);
}

.classroom-slide__objective {
  max-width: min(74ch, 72%);
  margin: 0;
  color: var(--slide-muted);
  font-size: clamp(13px, 1.2vw, 17px);
  line-height: 1.55;
  text-align: right;
}

.classroom-slide__main {
  display: grid;
  align-content: start;
  gap: 8px;
  min-height: 0;
}

.classroom-slide__subtitle {
  margin: 0;
  color: var(--slide-accent);
  font-size: clamp(15px, 1.45vw, 20px);
  font-weight: 700;
}

.classroom-slide__title {
  max-width: 18ch;
  margin: 0;
  color: var(--slide-ink);
  font-size: clamp(28px, 2.6vw, 38px);
  line-height: 1.08;
  letter-spacing: 0;
}

.classroom-slide__points {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  max-width: 90%;
  margin: 0;
  padding: 0;
  list-style: none;
}

.classroom-slide__points li {
  position: relative;
  min-width: 0;
  padding: 6px 12px;
  border: 1px solid rgba(31, 111, 139, 0.16);
  border-radius: 8px;
  background: var(--slide-panel);
  color: #24364d;
  font-size: clamp(14px, 1vw, 15px);
  line-height: 1.35;
}

.classroom-slide__points li::before {
  content: '';
  display: inline-block;
  width: 7px;
  height: 7px;
  margin-right: 9px;
  border-radius: 50%;
  background: var(--slide-accent-warm);
  vertical-align: 0.12em;
}

.classroom-slide__example {
  display: grid;
  gap: 4px;
  max-width: 80%;
  padding: 8px 14px;
  border-left: 4px solid var(--slide-accent-warm);
  background: rgba(255, 251, 241, 0.82);
}

.classroom-slide__example span {
  color: #8a5d18;
  font-size: clamp(12px, 1vw, 14px);
  font-weight: 800;
}

.classroom-slide__example p {
  margin: 0;
  color: #3e3324;
  font-size: clamp(13px, 1vw, 15px);
  line-height: 1.4;
}

.classroom-slide__tags,
.classroom-slide__citations {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}

.classroom-slide__tags span,
.classroom-slide__citations span {
  padding: 5px 9px;
  border-radius: 999px;
  background: var(--slide-accent-soft);
  color: #24546a;
  font-size: clamp(11px, 0.95vw, 13px);
  font-weight: 700;
}

.classroom-slide__citations span {
  background: rgba(194, 135, 47, 0.14);
  color: #7a551d;
}

.classroom-slide--cover .classroom-slide__title,
.classroom-slide--summary .classroom-slide__title {
  max-width: 18ch;
}

.classroom-slide--process .classroom-slide__main,
.classroom-slide--practice .classroom-slide__main {
  gap: 6px;
}

.classroom-slide--process .classroom-slide__subtitle,
.classroom-slide--practice .classroom-slide__subtitle {
  font-size: 16px;
  line-height: 1.3;
}

.classroom-slide--process .classroom-slide__title,
.classroom-slide--practice .classroom-slide__title {
  font-size: clamp(26px, 2.2vw, 32px);
}

.classroom-slide--process .classroom-slide__points,
.classroom-slide--practice .classroom-slide__points {
  gap: 6px;
  max-width: 94%;
}

.classroom-slide--process .classroom-slide__points li,
.classroom-slide--practice .classroom-slide__points li {
  padding: 4px 10px;
  font-size: 14px;
  line-height: 1.25;
}

.classroom-slide--summary {
  gap: 10px;
  padding: 32px 36px;
}

.classroom-slide--summary .classroom-slide__main {
  align-content: start;
  gap: 8px;
}

.classroom-slide--summary .classroom-slide__title {
  font-size: clamp(26px, 2.5vw, 36px);
  line-height: 1.08;
}

.classroom-slide--summary .classroom-slide__points {
  gap: 8px;
  max-width: 90%;
}

.classroom-slide--summary .classroom-slide__points li {
  padding: 8px 12px;
  font-size: 14px;
  line-height: 1.35;
}

.classroom-slide--summary .classroom-slide__example {
  gap: 4px;
  padding: 8px 14px;
}

.classroom-slide--summary .classroom-slide__example p {
  font-size: 14px;
  line-height: 1.35;
}

.classroom-slide--advanced {
  --slide-accent: #8a4b24;
  --slide-accent-soft: rgba(138, 75, 36, 0.14);
}

@media (max-width: 720px) {
  .classroom-slide {
    padding: 18px;
  }

  .classroom-slide__topline,
  .classroom-slide__footer {
    align-items: flex-start;
    flex-direction: column;
  }

  .classroom-slide__objective,
  .classroom-slide__points,
  .classroom-slide__example {
    max-width: 100%;
  }

  .classroom-slide__objective {
    text-align: left;
  }
}
</style>
