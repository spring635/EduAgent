<script setup lang="ts">
import type { CoursewareSlide, RagDifficulty } from '@/api/course'

defineProps<{
  slide: CoursewareSlide
}>()

const DIFFICULTY_LABELS: Record<RagDifficulty, string> = {
  foundational: '基础',
  intermediate: '中级',
  advanced: '进阶',
}

function getDifficultyLabel(marker: RagDifficulty): string {
  return DIFFICULTY_LABELS[marker] || marker
}
</script>

<template>
  <!-- Cover slide -->
  <template v-if="slide.layout_hint === 'cover'">
    <div class="rv-slide rv-slide--cover">
      <div class="rv-slide__meta">
        <span class="rv-slide__page">第 {{ slide.slide_no }} 页</span>
        <span class="rv-slide__difficulty">{{ getDifficultyLabel(slide.difficulty_marker) }}</span>
      </div>
      <p class="rv-slide__subtitle">{{ slide.subtitle }}</p>
      <h1 class="rv-slide__title">{{ slide.title }}</h1>
      <div class="rv-slide__cover-points">
        <div v-for="(point, idx) in slide.key_points" :key="idx" class="rv-slide__cover-point">
          <span class="rv-slide__cover-dot"></span>
          <span>{{ point }}</span>
        </div>
      </div>
      <aside v-if="slide.example" class="rv-slide__example">
        <span class="rv-slide__example-label">课堂例子</span>
        <p>{{ slide.example }}</p>
      </aside>
    </div>
  </template>

  <!-- Objectives slide -->
  <template v-else-if="slide.layout_hint === 'objectives'">
    <div class="rv-slide rv-slide--objectives">
      <div class="rv-slide__meta">
        <span class="rv-slide__page">第 {{ slide.slide_no }} 页</span>
        <span class="rv-slide__difficulty">{{ getDifficultyLabel(slide.difficulty_marker) }}</span>
      </div>
      <p class="rv-slide__eyebrow">{{ slide.subtitle }}</p>
      <h2 class="rv-slide__heading">{{ slide.title }}</h2>
      <ul class="rv-slide__objectives-list">
        <li v-for="(point, idx) in slide.key_points" :key="idx">
          <span class="rv-slide__objective-num">{{ idx + 1 }}</span>
          <span>{{ point }}</span>
        </li>
      </ul>
    </div>
  </template>

  <!-- Comparison slide -->
  <template v-else-if="slide.layout_hint === 'comparison'">
    <div class="rv-slide rv-slide--comparison">
      <div class="rv-slide__meta">
        <span class="rv-slide__page">第 {{ slide.slide_no }} 页</span>
        <span class="rv-slide__difficulty">{{ getDifficultyLabel(slide.difficulty_marker) }}</span>
      </div>
      <h2 class="rv-slide__heading">{{ slide.title }}</h2>
      <p class="rv-slide__subheading">{{ slide.subtitle }}</p>
      <div class="rv-slide__comparison-grid">
        <div class="rv-slide__comparison-col">
          <h3>要点</h3>
          <ul>
            <li v-for="(point, idx) in slide.key_points.slice(0, Math.ceil(slide.key_points.length / 2))" :key="idx">
              {{ point }}
            </li>
          </ul>
        </div>
        <div class="rv-slide__comparison-col rv-slide__comparison-col--alt">
          <h3>说明</h3>
          <ul>
            <li v-for="(point, idx) in slide.key_points.slice(Math.ceil(slide.key_points.length / 2))" :key="idx">
              {{ point }}
            </li>
          </ul>
        </div>
      </div>
    </div>
  </template>

  <!-- Summary slide -->
  <template v-else-if="slide.layout_hint === 'summary'">
    <div class="rv-slide rv-slide--summary">
      <div class="rv-slide__meta">
        <span class="rv-slide__page">第 {{ slide.slide_no }} 页</span>
        <span class="rv-slide__difficulty">{{ getDifficultyLabel(slide.difficulty_marker) }}</span>
      </div>
      <p class="rv-slide__eyebrow">本章总结</p>
      <h2 class="rv-slide__heading">{{ slide.title }}</h2>
      <div class="rv-slide__summary-list">
        <div v-for="(point, idx) in slide.key_points" :key="idx" class="rv-slide__summary-item">
          <span class="rv-slide__summary-num">{{ String(idx + 1).padStart(2, '0') }}</span>
          <p>{{ point }}</p>
        </div>
      </div>
    </div>
  </template>

  <!-- Practice slide -->
  <template v-else-if="slide.layout_hint === 'practice'">
    <div class="rv-slide rv-slide--practice">
      <div class="rv-slide__meta">
        <span class="rv-slide__page">第 {{ slide.slide_no }} 页</span>
        <span class="rv-slide__difficulty">{{ getDifficultyLabel(slide.difficulty_marker) }}</span>
      </div>
      <p class="rv-slide__eyebrow">动手实践</p>
      <h2 class="rv-slide__heading">{{ slide.title }}</h2>
      <p class="rv-slide__subheading">{{ slide.subtitle }}</p>
      <div class="rv-slide__practice-steps">
        <div v-for="(point, idx) in slide.key_points" :key="idx" class="rv-slide__practice-step">
          <span class="rv-slide__step-num">{{ idx + 1 }}</span>
          <span>{{ point }}</span>
        </div>
      </div>
      <aside v-if="slide.example" class="rv-slide__example">
        <span class="rv-slide__example-label">参考例子</span>
        <p>{{ slide.example }}</p>
      </aside>
    </div>
  </template>

  <!-- Scenario slide -->
  <template v-else-if="slide.layout_hint === 'scenario'">
    <div class="rv-slide rv-slide--scenario">
      <div class="rv-slide__meta">
        <span class="rv-slide__page">第 {{ slide.slide_no }} 页</span>
        <span class="rv-slide__difficulty">{{ getDifficultyLabel(slide.difficulty_marker) }}</span>
      </div>
      <p class="rv-slide__eyebrow">场景引入</p>
      <h2 class="rv-slide__heading">{{ slide.title }}</h2>
      <div class="rv-slide__scenario-content">
        <p class="rv-slide__scenario-desc">{{ slide.subtitle }}</p>
        <ul class="rv-slide__points">
          <li v-for="(point, idx) in slide.key_points" :key="idx">{{ point }}</li>
        </ul>
      </div>
      <aside v-if="slide.example" class="rv-slide__example">
        <span class="rv-slide__example-label">真实案例</span>
        <p>{{ slide.example }}</p>
      </aside>
    </div>
  </template>

  <!-- Process / Troubleshooting slide -->
  <template v-else-if="slide.layout_hint === 'process' || slide.layout_hint === 'troubleshooting'">
    <div class="rv-slide rv-slide--process">
      <div class="rv-slide__meta">
        <span class="rv-slide__page">第 {{ slide.slide_no }} 页</span>
        <span class="rv-slide__difficulty">{{ getDifficultyLabel(slide.difficulty_marker) }}</span>
      </div>
      <p class="rv-slide__eyebrow">{{ slide.layout_hint === 'troubleshooting' ? '问题排查' : '核心流程' }}</p>
      <h2 class="rv-slide__heading">{{ slide.title }}</h2>
      <div class="rv-slide__process-flow">
        <div
          v-for="(point, idx) in slide.key_points"
          :key="idx"
          class="rv-slide__process-node"
        >
          <span class="rv-slide__process-dot">{{ idx + 1 }}</span>
          <span class="rv-slide__process-text">{{ point }}</span>
          <span v-if="idx < slide.key_points.length - 1" class="rv-slide__process-arrow"></span>
        </div>
      </div>
    </div>
  </template>

  <!-- Default / Concept slide (fallback) -->
  <template v-else>
    <div class="rv-slide rv-slide--default">
      <div class="rv-slide__meta">
        <span class="rv-slide__page">第 {{ slide.slide_no }} 页</span>
        <span class="rv-slide__difficulty">{{ getDifficultyLabel(slide.difficulty_marker) }}</span>
      </div>
      <p class="rv-slide__eyebrow">{{ slide.subtitle }}</p>
      <h2 class="rv-slide__heading">{{ slide.title }}</h2>
      <ul class="rv-slide__points">
        <li v-for="(point, idx) in slide.key_points" :key="idx">
          <span class="rv-slide__point-bullet"></span>
          <span>{{ point }}</span>
        </li>
      </ul>
      <aside v-if="slide.example" class="rv-slide__example">
        <span class="rv-slide__example-label">课堂例子</span>
        <p>{{ slide.example }}</p>
      </aside>
    </div>
  </template>
</template>

<style scoped lang="scss">
.rv-slide {
  --rv-ink: #0f1a2c;
  --rv-muted: #53657f;
  --rv-accent: #2563eb;
  --rv-accent-soft: rgba(37, 99, 235, 0.1);
  --rv-accent-warm: #d97706;
  --rv-border: rgba(148, 163, 184, 0.25);
  --rv-bg-soft: #f8fafc;

  width: 100%;
  height: 100%;
  padding: 48px 56px;
  color: var(--rv-ink);
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif;
  line-height: 1.6;
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
}

.rv-slide__meta {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 24px;
  color: var(--rv-muted);
  font-size: 13px;
}

.rv-slide__page {
  padding: 4px 10px;
  border: 1px solid var(--rv-border);
  border-radius: 20px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}

.rv-slide__difficulty {
  padding: 4px 10px;
  background: var(--rv-accent-soft);
  color: var(--rv-accent);
  border-radius: 20px;
  font-weight: 600;
  font-size: 12px;
}

.rv-slide__eyebrow {
  margin: 0 0 12px;
  color: var(--rv-accent);
  font-size: 15px;
  font-weight: 600;
}

.rv-slide__heading {
  margin: 0 0 24px;
  font-size: clamp(24px, 3vw, 36px);
  font-weight: 700;
  line-height: 1.3;
  letter-spacing: -0.5px;
}

.rv-slide__subheading {
  margin: -12px 0 20px;
  color: var(--rv-muted);
  font-size: 15px;
}

.rv-slide__points {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 14px;
  flex: 1;
}

.rv-slide__points li {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  font-size: clamp(15px, 1.6vw, 19px);
  line-height: 1.6;
}

.rv-slide__point-bullet {
  flex-shrink: 0;
  width: 8px;
  height: 8px;
  margin-top: 9px;
  background: var(--rv-accent);
  border-radius: 50%;
}

.rv-slide__example {
  margin-top: auto;
  padding: 14px 18px;
  background: linear-gradient(135deg, #fef3c7 0%, #fde68a 100%);
  border-left: 4px solid var(--rv-accent-warm);
  border-radius: 8px;
}

.rv-slide__example-label {
  display: inline-block;
  margin-bottom: 4px;
  color: #92400e;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.5px;
  text-transform: uppercase;
}

.rv-slide__example p {
  margin: 0;
  color: #78350f;
  font-size: 15px;
  line-height: 1.6;
}

/* ===== Cover slide ===== */
.rv-slide--cover {
  justify-content: center;
  text-align: center;
  background: linear-gradient(135deg, #eff6ff 0%, #f0fdfa 50%, #fef3c7 100%);
}

.rv-slide--cover .rv-slide__meta {
  justify-content: center;
  margin-bottom: 32px;
}

.rv-slide--cover .rv-slide__subtitle {
  margin: 0 0 16px;
  color: var(--rv-accent);
  font-size: 18px;
  font-weight: 600;
}

.rv-slide--cover .rv-slide__title {
  margin: 0 0 36px;
  font-size: clamp(32px, 5vw, 56px);
  font-weight: 800;
  line-height: 1.15;
  letter-spacing: -1px;
  background: linear-gradient(135deg, #1e3a5f 0%, #2563eb 100%);
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
  background-clip: text;
}

.rv-slide__cover-points {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
  max-width: 700px;
  margin: 0 auto;
}

.rv-slide__cover-point {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 16px;
  background: rgba(255, 255, 255, 0.7);
  backdrop-filter: blur(4px);
  border-radius: 10px;
  text-align: left;
  font-size: 15px;
  line-height: 1.5;
}

.rv-slide__cover-dot {
  flex-shrink: 0;
  width: 8px;
  height: 8px;
  margin-top: 7px;
  background: var(--rv-accent);
  border-radius: 50%;
}

.rv-slide--cover .rv-slide__example {
  max-width: 600px;
  margin: 32px auto 0;
}

/* ===== Objectives ===== */
.rv-slide--objectives .rv-slide__objectives-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 16px;
  flex: 1;
}

.rv-slide__objective-num {
  flex-shrink: 0;
  width: 32px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--rv-accent);
  color: #fff;
  border-radius: 50%;
  font-weight: 700;
  font-size: 14px;
}

.rv-slide--objectives .rv-slide__objectives-list li {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 14px 18px;
  background: var(--rv-bg-soft);
  border-radius: 10px;
  font-size: clamp(15px, 1.6vw, 19px);
}

/* ===== Comparison ===== */
.rv-slide__comparison-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 24px;
  flex: 1;
}

.rv-slide__comparison-col {
  padding: 20px;
  background: var(--rv-bg-soft);
  border-radius: 12px;
}

.rv-slide__comparison-col h3 {
  margin: 0 0 14px;
  font-size: 17px;
  color: var(--rv-accent);
}

.rv-slide__comparison-col ul {
  margin: 0;
  padding-left: 20px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  font-size: 15px;
  line-height: 1.6;
}

/* ===== Summary ===== */
.rv-slide--summary .rv-slide__summary-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
  flex: 1;
}

.rv-slide__summary-item {
  display: flex;
  align-items: flex-start;
  gap: 16px;
  padding: 14px 18px;
  background: var(--rv-accent-soft);
  border-radius: 10px;
}

.rv-slide__summary-num {
  flex-shrink: 0;
  font-size: 22px;
  font-weight: 800;
  color: var(--rv-accent);
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
}

.rv-slide__summary-item p {
  margin: 0;
  font-size: clamp(14px, 1.5vw, 17px);
  line-height: 1.6;
}

/* ===== Practice ===== */
.rv-slide--practice .rv-slide__practice-steps {
  display: flex;
  flex-direction: column;
  gap: 12px;
  flex: 1;
}

.rv-slide__practice-step {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 12px 16px;
  background: var(--rv-bg-soft);
  border-radius: 8px;
  font-size: clamp(14px, 1.5vw, 17px);
}

.rv-slide__step-num {
  flex-shrink: 0;
  width: 28px;
  height: 28px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--rv-accent-warm);
  color: #fff;
  border-radius: 6px;
  font-weight: 700;
  font-size: 13px;
}

/* ===== Scenario ===== */
.rv-slide--scenario .rv-slide__scenario-content {
  flex: 1;
}

.rv-slide__scenario-desc {
  margin: 0 0 18px;
  padding: 16px 20px;
  background: var(--rv-accent-soft);
  border-left: 4px solid var(--rv-accent);
  border-radius: 6px;
  font-size: 16px;
  line-height: 1.7;
}

/* ===== Process ===== */
.rv-slide__process-flow {
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex: 1;
  justify-content: center;
}

.rv-slide__process-node {
  display: flex;
  align-items: center;
  gap: 16px;
  position: relative;
}

.rv-slide__process-dot {
  flex-shrink: 0;
  width: 36px;
  height: 36px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--rv-accent);
  color: #fff;
  border-radius: 50%;
  font-weight: 700;
  font-size: 15px;
}

.rv-slide__process-text {
  flex: 1;
  padding: 12px 16px;
  background: var(--rv-bg-soft);
  border-radius: 8px;
  font-size: clamp(14px, 1.5vw, 17px);
}
</style>
